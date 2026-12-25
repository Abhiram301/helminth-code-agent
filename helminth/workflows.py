import os
import shutil
from pathlib import Path
import yaml
from typing import Optional

from .config import CONFIG_DIR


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
        content = path.read_text(encoding="utf-8")
        if not content.startswith("---"):
            return None
        
        parts = content.split("---", 2)
        if len(parts) < 3:
            return None
            
        frontmatter = yaml.safe_load(parts[1]) or {}
        body = parts[2].strip()
        
        name = frontmatter.get("name")
        if not name:
            name = path.stem
            
        return {
            "name": name,
            "description": frontmatter.get("description", ""),
            "model_tier": frontmatter.get("model_tier", ""),
            "tools": frontmatter.get("tools", "all"),
            "permission_mode": frontmatter.get("permission_mode", ""),
            "max_iterations": frontmatter.get("max_iterations", 10),
            "stop_condition": frontmatter.get("stop_condition", ""),
            "body": body,
            "source": source,
            "path": path,
        }
    except Exception:
        return None


def get_all_workflows(workdir: Path) -> dict[str, dict]:
    """Return dict of name -> workflow dict, with project overriding global."""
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
            workflows[wf["name"]] = wf
            
    return workflows


def get_workflow(name: str, workdir: Path) -> Optional[dict]:
    workflows = get_all_workflows(workdir)
    return workflows.get(name)


def save_workflow(name: str, frontmatter: dict, body: str, is_global: bool, workdir: Path) -> Path:
    if is_global:
        dest_dir = _ensure_global_workflows_dir()
    else:
        dest_dir = _ensure_project_workflows_dir(workdir)
        
    # Ensure name is in frontmatter
    frontmatter["name"] = name
    
    yaml_content = yaml.safe_dump(frontmatter, sort_keys=False)
    content = f"---\n{yaml_content}---\n\n{body}\n"
    
    file_path = dest_dir / f"{name}.md"
    file_path.write_text(content, encoding="utf-8")
    return file_path


def delete_workflow(name: str, workdir: Path) -> bool:
    # Delete from project first if exists, else global
    project_dir = _ensure_project_workflows_dir(workdir)
    p_path = project_dir / f"{name}.md"
    if p_path.exists():
        p_path.unlink()
        return True
        
    global_dir = _ensure_global_workflows_dir()
    g_path = global_dir / f"{name}.md"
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
