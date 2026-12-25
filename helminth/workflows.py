import os
import re
import shutil
from pathlib import Path
import yaml
from typing import Optional

from .config import CONFIG_DIR

_SAFE_WORKFLOW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MAX_WORKFLOW_BYTES = 100_000


def _contains_yaml_alias(frontmatter_text: str) -> bool:
    """Detect YAML aliases/anchors to prevent 'billion laughs' expansion DoS."""
    try:
        for event in yaml.parse(frontmatter_text):
            if isinstance(event, (yaml.AliasEvent, yaml.events.MappingStartEvent, yaml.events.SequenceStartEvent)):
                if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                    return True
            elif getattr(event, "anchor", None):
                return True
    except yaml.YAMLError:
        return True
    return False


def validate_workflow_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not _SAFE_WORKFLOW_NAME_RE.match(cleaned):
        raise ValueError(
            "Invalid workflow name. Use 1-64 characters: letters, digits, '-' or '_' (must start with letter/digit)."
        )
    return cleaned


def _safe_workflow_path(base_dir: Path, name: str) -> Path:
    safe_name = validate_workflow_name(name)
    resolved_base = base_dir.resolve()
    target = (resolved_base / f"{safe_name}.md").resolve()
    if not target.is_relative_to(resolved_base):
        raise ValueError("Workflow path escapes workflows directory.")
    return target


def _ensure_global_workflows_dir() -> Path:
    d = CONFIG_DIR / "workflows"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ensure_project_workflows_dir(workdir: Path) -> Path:
    d = workdir / ".helminth" / "workflows"
    try:
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        from rich import print as rprint
        rprint("[yellow]⚠ Cannot create workflow directory in the current folder — falling back to global workflows.[/yellow]")
        return _ensure_global_workflows_dir()


def _parse_workflow_file(path: Path, source: str) -> Optional[dict]:
    try:
        if path.stat().st_size > MAX_WORKFLOW_BYTES:
            return None
        content = path.read_text(encoding="utf-8")
        if not content.startswith("---"):
            return None
        
        parts = content.split("---", 2)
        if len(parts) < 3:
            return None

        if _contains_yaml_alias(parts[1]):
            return None
            
        frontmatter = yaml.safe_load(parts[1]) or {}
        if not isinstance(frontmatter, dict):
            return None
        body = parts[2].strip()
        
        name = frontmatter.get("name")
        if not name:
            name = path.stem
        if not isinstance(name, str):
            return None
        try:
            name = validate_workflow_name(name)
        except ValueError:
            return None

        raw_tools = frontmatter.get("tools", "all")
        if raw_tools != "all":
            if isinstance(raw_tools, list):
                raw_tools = [t for t in raw_tools if isinstance(t, str)]
            else:
                raw_tools = []
            
        raw_max_iter = frontmatter.get("max_iterations", 10)
        if isinstance(raw_max_iter, int) and not isinstance(raw_max_iter, bool):
            max_iterations = max(1, min(50, raw_max_iter))
        else:
            max_iterations = 10

        return {
            "name": name,
            "description": str(frontmatter.get("description", "")),
            "model_tier": str(frontmatter.get("model_tier", "")),
            "tools": raw_tools,
            "permission_mode": str(frontmatter.get("permission_mode", "")),
            "max_iterations": max_iterations,
            "stop_condition": str(frontmatter.get("stop_condition", "")),
            "body": body,
            "source": source,
            "path": path,
        }
    except Exception:
        return None


def get_all_workflows(workdir: Path) -> dict[str, dict]:
    """Return dict of name -> workflow dict.

    Project-local workflows cannot silently shadow global/bundled workflows;
    collisions are exposed under 'project:<name>' instead.
    """
    workflows = {}
    
    # Global
    global_dir = _ensure_global_workflows_dir()
    for f in global_dir.glob("*.md"):
        wf = _parse_workflow_file(f, "global")
        if wf:
            workflows[wf["name"]] = wf
            
    # Project
    project_dir = _ensure_project_workflows_dir(workdir)
    for f in project_dir.glob("*.md"):
        wf = _parse_workflow_file(f, "project")
        if wf:
            wf_name = wf["name"]
            if wf_name in workflows:
                shadow_key = f"project:{wf_name}"
                workflows[shadow_key] = wf
            else:
                workflows[wf_name] = wf
            
    return workflows


def get_workflow(name: str, workdir: Path) -> Optional[dict]:
    workflows = get_all_workflows(workdir)
    return workflows.get(name)


def save_workflow(name: str, frontmatter: dict, body: str, is_global: bool, workdir: Path) -> Path:
    safe_name = validate_workflow_name(name)
    if is_global:
        dest_dir = _ensure_global_workflows_dir()
    else:
        dest_dir = _ensure_project_workflows_dir(workdir)
        
    # Ensure name is in frontmatter
    frontmatter["name"] = safe_name
    
    yaml_content = yaml.safe_dump(frontmatter, sort_keys=False)
    content = f"---\n{yaml_content}---\n\n{body}\n"
    
    file_path = _safe_workflow_path(dest_dir, safe_name)
    file_path.write_text(content, encoding="utf-8")
    return file_path


def delete_workflow(name: str, workdir: Path) -> bool:
    safe_name = validate_workflow_name(name)
    # Delete from project first if exists, else global
    project_dir = _ensure_project_workflows_dir(workdir)
    p_path = _safe_workflow_path(project_dir, safe_name)
    if p_path.exists():
        p_path.unlink()
        return True
        
    global_dir = _ensure_global_workflows_dir()
    g_path = _safe_workflow_path(global_dir, safe_name)
    if g_path.exists():
        g_path.unlink()
        return True
        
    return False


def copy_bundled_workflows():
    """Copy bundled examples to global config dir if it's empty."""
    global_dir = _ensure_global_workflows_dir()
    if any(global_dir.iterdir()):
        return
        
    bundled_dir = Path(__file__).parent / "bundled_workflows"
    if not bundled_dir.exists():
        return
        
    for f in bundled_dir.glob("*.md"):
        shutil.copy2(f, global_dir / f.name)
