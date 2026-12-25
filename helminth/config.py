"""
helminth.config -- persistent credential + project profile storage.

Storage layout (~/.helminth/):
  credentials.json   { "openrouter": "sk-or-...", "anthropic": "sk-...", ... }
  projects.json      { "default": { "dir": ".", "model": "...", "provider": "openrouter" }, ... }
"""

import json
import os
import re
from contextlib import suppress
from pathlib import Path

import questionary
from rich.console import Group
from rich.live import Live
from rich.spinner import Spinner
from prompt_toolkit.styles import Style
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from datetime import datetime, timezone

from .theme import console, ACCENT, META, SUCCESS, ERROR
from .providers import get_live_model_catalog, _is_cache_fresh, _load_model_cache

CONFIG_DIR   = Path.home() / ".helminth"
CRED_FILE    = CONFIG_DIR / "credentials.json"
PROJ_FILE    = CONFIG_DIR / "projects.json"

_SAFE_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_project_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not _SAFE_PROJECT_NAME_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(
            "Invalid project name. Use 1-64 characters: letters, digits, '.', '-', or '_' "
            "(no path separators or '..')."
        )
    return cleaned


def safe_project_path(base_dir: Path, project_name: str, suffix: str = "") -> Path:
    """Resolve a path for project_name guaranteed to stay inside base_dir."""
    resolved_base = base_dir.resolve()
    safe_key = re.sub(r"[^A-Za-z0-9._-]", "_", (project_name or "default").strip()).replace("..", "_")
    if not safe_key:
        safe_key = "default"
    target = (resolved_base / f"{safe_key}{suffix}").resolve()
    if not target.is_relative_to(resolved_base):
        raise ValueError("Project path escapes storage directory.")
    return target

def get_questionary_style() -> Style:
    from .theme import get_theme_color
    return Style.from_dict({
        "qmark": get_theme_color("PT_QMARK"),
        "question": "fg:#f8fafc bold",
        "answer": get_theme_color("PT_ANSWER"),
        "pointer": get_theme_color("PT_POINTER"),
        "highlighted": get_theme_color("PT_HIGHLIGHTED"),
        "selected": get_theme_color("PT_SELECTED"),
        "instruction": "fg:#6b7280 italic",
        "text": "fg:#f8fafc",
        "disabled": "fg:#6b7280",
    })

# --- Providers ---------------------------------------------------------------

PROVIDERS = {
    "openrouter": {
        "label":   "OpenRouter",
        "env_key": "OPENROUTER_API_KEY",
        "url":     "https://openrouter.ai/api/v1/chat/completions",
        "models_url": "https://openrouter.ai/api/v1/models",
        "get_key_url": "https://openrouter.ai/keys",
        "default_model": "anthropic/claude-haiku-4.5",
    },
    "anthropic": {
        "label":   "Anthropic",
        "env_key": "ANTHROPIC_API_KEY",
        "url":     "https://api.anthropic.com/v1/messages",
        "models_url": "https://api.anthropic.com/v1/models",
        "get_key_url": "https://console.anthropic.com/settings/keys",
        "default_model": "claude-3-5-haiku-20241022",
    },
    "openai": {
        "label":   "OpenAI",
        "env_key": "OPENAI_API_KEY",
        "url":     "https://api.openai.com/v1/chat/completions",
        "models_url": "https://api.openai.com/v1/models",
        "get_key_url": "https://platform.openai.com/api-keys",
        "default_model": "gpt-4o-mini",
    },
    "gemini": {
        "label":   "Google Gemini",
        "env_key": "GEMINI_API_KEY",
        "url":     "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "models_url": "https://generativelanguage.googleapis.com/v1beta/models",
        "get_key_url": "https://aistudio.google.com/app/apikey",
        "default_model": "gemini-2.0-flash-exp",
    },
    "xai": {
        "label":   "xAI (Grok)",
        "env_key": "XAI_API_KEY",
        "url":     "https://api.x.ai/v1/chat/completions",
        "models_url": "https://api.x.ai/v1/models",
        "get_key_url": "https://console.x.ai",
        "default_model": "grok-2-latest",
    },
    "mistral": {
        "label":   "Mistral AI",
        "env_key": "MISTRAL_API_KEY",
        "url":     "https://api.mistral.ai/v1/chat/completions",
        "models_url": "https://api.mistral.ai/v1/models",
        "get_key_url": "https://console.mistral.ai/api-keys/",
        "default_model": "mistral-large-latest",
    },
    "groq": {
        "label":   "Groq",
        "env_key": "GROQ_API_KEY",
        "url":     "https://api.groq.com/openai/v1/chat/completions",
        "models_url": "https://api.groq.com/openai/v1/models",
        "get_key_url": "https://console.groq.com/keys",
        "default_model": "llama3-8b-8192",
    },
    "deepseek": {
        "label":   "DeepSeek",
        "env_key": "DEEPSEEK_API_KEY",
        "url":     "https://api.deepseek.com/v1/chat/completions",
        "models_url": "https://api.deepseek.com/v1/models",
        "get_key_url": "https://platform.deepseek.com/api_keys",
        "default_model": "deepseek-chat",
    },
    "together": {
        "label":   "Together AI",
        "env_key": "TOGETHER_API_KEY",
        "url":     "https://api.together.xyz/v1/chat/completions",
        "models_url": "https://api.together.xyz/v1/models",
        "get_key_url": "https://api.together.xyz/settings/api-keys",
        "default_model": "meta-llama/Llama-3-8b-chat-hf",
    },
    "fireworks": {
        "label":   "Fireworks AI",
        "env_key": "FIREWORKS_API_KEY",
        "url":     "https://api.fireworks.ai/inference/v1/chat/completions",
        "models_url": "https://api.fireworks.ai/inference/v1/models",
        "get_key_url": "https://fireworks.ai/account/api-keys",
        "default_model": "accounts/fireworks/models/llama-v3-8b-instruct",
    },
    "cerebras": {
        "label":   "Cerebras",
        "env_key": "CEREBRAS_API_KEY",
        "url":     "https://api.cerebras.ai/v1/chat/completions",
        "models_url": "https://api.cerebras.ai/v1/models",
        "get_key_url": "https://cloud.cerebras.ai/platform/",
        "default_model": "llama3.1-8b",
    },
    "perplexity": {
        "label":   "Perplexity",
        "env_key": "PERPLEXITY_API_KEY",
        "url":     "https://api.perplexity.ai/chat/completions",
        "models_url": "https://api.perplexity.ai/models",
        "get_key_url": "https://www.perplexity.ai/settings/api",
        "default_model": "llama-3-sonar-large-32k-online",
    },
    "cohere": {
        "label":   "Cohere",
        "env_key": "COHERE_API_KEY",
        "url":     "https://api.cohere.ai/compatibility/v1/chat/completions",
        "models_url": "https://api.cohere.ai/compatibility/v1/models",
        "get_key_url": "https://dashboard.cohere.com/api-keys",
        "default_model": "command-r-plus",
    },
    "deepinfra": {
        "label":   "DeepInfra",
        "env_key": "DEEPINFRA_API_KEY",
        "url":     "https://api.deepinfra.com/v1/openai/chat/completions",
        "models_url": "https://api.deepinfra.com/v1/openai/models",
        "get_key_url": "https://deepinfra.com/dash/api_keys",
        "default_model": "meta-llama/Meta-Llama-3-8B-Instruct",
    },
    "moonshot": {
        "label":   "Moonshot AI (Kimi)",
        "env_key": "MOONSHOT_API_KEY",
        "url":     "https://api.moonshot.ai/v1/chat/completions",
        "models_url": "https://api.moonshot.ai/v1/models",
        "get_key_url": "https://platform.moonshot.ai/console/api-keys",
        "default_model": "moonshot-v1-8k",
    },
    "custom": {
        "label":   "Custom endpoint",
        "env_key": "CUSTOM_API_KEY",
        "url":     "",
        "models_url": "",
        "get_key_url": "",
        "default_model": "",
    },
}

DEFAULT_MODELS_OPENROUTER = [
    "anthropic/claude-haiku-4.5",
    "anthropic/claude-sonnet-4.6",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
    "openai/gpt-oss-20b:free",
    "google/gemini-2.5-flash",
]

DEFAULT_MODEL_FALLBACKS = {
    "openrouter": DEFAULT_MODELS_OPENROUTER,
    "anthropic": [PROVIDERS["anthropic"]["default_model"]],
    "openai": [PROVIDERS["openai"]["default_model"]],
    "gemini": [PROVIDERS["gemini"]["default_model"]],
    "custom": [],
}


def _ensure_dir():
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    restrict_file_permissions(CONFIG_DIR, is_dir=True)


def restrict_file_permissions(path: Path, is_dir: bool = False) -> None:
    """Restrict file or directory access to the current user (POSIX 0600/0700 + Windows ACL)."""
    try:
        if os.name == "nt":
            import subprocess
            username = os.environ.get("USERNAME", "").strip()
            if not username:
                return
            perm = f"{username}:(OI)(CI)F" if is_dir else f"{username}:(R,W)"
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", perm],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            path.chmod(0o700 if is_dir else 0o600)
    except Exception:
        pass


# --- Credentials -------------------------------------------------------------

def load_credentials() -> dict:
    _ensure_dir()
    if CRED_FILE.exists():
        try:
            data = json.loads(CRED_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_credentials(creds: dict):
    _ensure_dir()
    CRED_FILE.touch(exist_ok=True)
    restrict_file_permissions(CRED_FILE)
    CRED_FILE.write_text(json.dumps(creds, indent=2), encoding="utf-8")
    restrict_file_permissions(CRED_FILE)


def resolve_api_key(provider: str) -> str:
    """Return API key for *provider* without prompting."""
    info = PROVIDERS.get(provider, {})
    env_key = info.get("env_key", "")

    # 1. environment variable
    key = os.environ.get(env_key, "")
    if key:
        return key

    # 2. stored credentials
    creds = load_credentials()
    if creds.get(provider):
        return creds[provider]

    # 3. prompt
    return ""


def pick_provider(current: str | None = None) -> str:
    from questionary import Choice
    provider_choices = [Choice(PROVIDERS[k]["label"], value=k) for k in PROVIDERS]
    default_provider = current if current in PROVIDERS else list(PROVIDERS.keys())[0]
    provider = questionary.select(
        "Choose an AI provider",
        choices=provider_choices,
        default=next((c for c in provider_choices if c.value == default_provider), None),
        style=get_questionary_style(),
    ).ask() or default_provider
    return provider


def configure_provider(provider_hint: str | None = None) -> tuple[str, str]:
    """Interactively configure a provider credential and return (provider, key)."""
    console.print()
    console.print(Panel(
        Text("Setup Step 1 of 2: Choose Provider", style="bold accent"),
        border_style="panel.border",
        padding=(0, 1),
    ))

    from questionary import Choice
    provider_choices = [Choice(PROVIDERS[k]["label"], value=k) for k in PROVIDERS]
    default_provider = provider_hint if provider_hint in PROVIDERS else list(PROVIDERS.keys())[0]
    provider = questionary.select(
        "Choose a provider",
        choices=provider_choices,
        default=next((c for c in provider_choices if c.value == default_provider), None),
        style=get_questionary_style(),
    ).ask() or default_provider
    label = PROVIDERS[provider]["label"]

    while True:
        console.print()
        console.print(Panel(
            Text(f"Setup Step 2 of 2: {label} API Key", style="bold accent"),
            border_style="panel.border",
            padding=(0, 1),
        ))
        get_key_url = PROVIDERS[provider].get("get_key_url")
        if get_key_url:
            console.print(Text(f"Get a key here: {get_key_url}", style=META))
            
        key = questionary.password(
            f"Paste your {label} API key",
            style=get_questionary_style(),
        ).ask() or ""
        
        if not key.strip():
            return provider, ""
            
        key = key.strip()
        
        # Validation
        from .providers import _request_json
        console.print(Text("Validating key...", style=META))
        is_valid = False
        models_url = PROVIDERS[provider].get("models_url")
        
        if not models_url:
            # Custom provider or missing models_url, skip strict validation
            is_valid = True
        else:
            try:
                headers = {}
                if provider == "anthropic":
                    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
                elif provider == "gemini":
                    headers = {"x-goog-api-key": key}
                else:
                    headers = {"Authorization": f"Bearer {key}"}
                    
                _request_json(models_url, headers)
                is_valid = True
                console.print(Text("✓ API Key Validated", style=SUCCESS))
            except Exception as e:
                console.print(Text(f"✗ Validation Failed: {e}", style=ERROR))
                if questionary.confirm("Try another key?", default=True, style=get_questionary_style()).ask():
                    continue
                else:
                    return provider, ""
                
        if is_valid:
            if questionary.confirm(
                f"Save {label} credentials to {CRED_FILE}?",
                default=True,
                style=get_questionary_style(),
            ).ask():
                creds = load_credentials()
                creds[provider] = key
                save_credentials(creds)
            return provider, key


def ensure_provider_configured(provider_hint: str) -> tuple[str, str] | None:
    """Return a usable key, offering a one-time configure prompt if needed."""
    key = resolve_api_key(provider_hint)
    if key:
        return provider_hint, key

    if not questionary.confirm(
        "No provider configured yet — add one now?",
        default=True,
        style=get_questionary_style(),
    ).ask():
        return None

    return configure_provider(provider_hint)


def _fallback_models(provider: str) -> list[dict]:
    models = DEFAULT_MODEL_FALLBACKS.get(provider, [])
    if not models:
        default_model = PROVIDERS.get(provider, {}).get("default_model", "")
        models = [default_model] if default_model else []
    return [{"id": m, "label": m, "provider": provider} for m in models]


def _picker_display_label(entry: dict) -> str:
    return entry.get("label") or f"{entry.get('provider', 'model')} · {entry.get('id', '')}"


def _load_model_options(provider: str, api_key: str, custom_url: str = "", force_refresh: bool = False) -> tuple[list[dict], str]:
    cache = _load_model_cache(provider)
    needs_fetch = force_refresh or not (cache and _is_cache_fresh(cache))

    if not needs_fetch:
        models = list(cache.get("models", []))
        if os.environ.get("HELMINTH_MODEL_CACHE_DEBUG"):
            console.print(Text(f"model cache {provider}: cache-hit ({len(models)} models)", style=META))
        return models, "cache-hit"

    spinner = Live(
        Panel(
            Group(Spinner("dots", style="accent"), Text("fetching available models…", style=META)),
            border_style="panel.border",
            padding=(0, 1),
        ),
        console=console,
        refresh_per_second=12,
        transient=True,
    )

    with spinner:
        models, source = get_live_model_catalog(provider, api_key, custom_url=custom_url, force_refresh=force_refresh)

    # DEBUG: Show what we got from the catalog
    if os.environ.get("HELMINTH_MODEL_CACHE_DEBUG"):
        console.print(Text(f"model cache {provider}: {source} ({len(models)} models)", style=META))
        if len(models) > 0:
            console.print(Text(f"  First model: {models[0]}", style=META))

    if models:
        return models, source

    if cache and cache.get("models"):
        cached_models = list(cache.get("models", []))
        if os.environ.get("HELMINTH_MODEL_CACHE_DEBUG"):
            console.print(Text(f"model cache {provider}: cache-fallback ({len(cached_models)} models)", style=META))
        return cached_models, "cache-fallback"

    fallback_models = _fallback_models(provider)
    if os.environ.get("HELMINTH_MODEL_CACHE_DEBUG"):
        console.print(Text(f"model cache {provider}: defaults ({len(fallback_models)} models)", style=META))
    return fallback_models, "defaults"


# --- Projects ----------------------------------------------------------------

def load_projects() -> dict:
    _ensure_dir()
    if PROJ_FILE.exists():
        try:
            data = json.loads(PROJ_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_projects(projects: dict):
    _ensure_dir()
    PROJ_FILE.write_text(json.dumps(projects, indent=2), encoding="utf-8")
    restrict_file_permissions(PROJ_FILE)


def save_project_theme(name: str, theme: str):
    _ensure_dir()
    cfg = get_project(name) or {}
    cfg["theme"] = theme
    projs = load_projects()
    projs[name] = cfg
    save_projects(projs)

def save_session(project_name: str, messages: list):
    import time
    session_dir = CONFIG_DIR / "sessions" / project_name
    session_dir.mkdir(parents=True, exist_ok=True)
    # Save the current session to a fixed file for the session lifetime?
    # Actually, we can just use the start time of the session as filename,
    # or just use a single active.json per project, but /resume implies multiple.
    # We will identify the session by the first user message if possible.
    # To keep it simple, we can save a new file if this session didn't have one, or overwrite.
    # Wait, the plan says: "Save the messages array to disk after each turn in ~/.helminth/sessions/<project_name>/<timestamp>.json"
    # To avoid creating a new file each turn, we should pass a session_id.
    pass # I will implement this logic in cli.py instead where we have the session_id

def get_project(name: str) -> dict | None:
    return load_projects().get(name)


def set_project(name: str, data: dict):
    projects = load_projects()
    projects[name] = data
    save_projects(projects)


def save_project_model(name: str, model: str) -> None:
    """Patch only the model field of an existing project entry on disk."""
    projects = load_projects()
    if name in projects:
        projects[name]["model"] = model
    else:
        # Project not yet saved — create a minimal entry so model is remembered.
        projects[name] = {"model": model}
    save_projects(projects)


def save_project_permission(name: str, mode: str) -> None:
    """Patch only the permission_mode field of an existing project entry on disk."""
    projects = load_projects()
    if name in projects:
        projects[name]["permission_mode"] = mode
    else:
        projects[name] = {"permission_mode": mode}
    save_projects(projects)


def list_projects_table() -> Table:
    projects = load_projects()
    t = Table(
        title="[accent]Saved Projects[/accent]",
        border_style="panel.border",
        header_style=f"bold color(214)",
        show_lines=False,
        expand=False,
    )
    t.add_column("Name",      style="bold white")
    t.add_column("Provider",  style="accent.dim")
    t.add_column("Model",     style=META)
    t.add_column("Directory", style=META)
    for name, cfg in projects.items():
        t.add_row(name, cfg.get("provider", "?"), cfg.get("model", "?"), cfg.get("dir", "."))
    return t


def choose_project(current: str | None = None) -> str | None:
    projects = load_projects()
    choices = list(projects.keys())
    if not choices:
        console.print(Text("No saved projects yet.", style=META))
        return None
    choice = questionary.select(
        "Choose a project",
        choices=choices + ["new project"],
        default=current if current in choices else choices[0],
        style=get_questionary_style(),
    ).ask()
    return choice


# Sentinel key for the "keep current" quick-option at the top of the picker.
_KEEP_CURRENT_KEY = "__keep_current__"


def pick_model(
    provider: str,
    current: str,
    api_key: str = "",
    custom_url: str = "",
    force_refresh: bool = False,
) -> tuple[str, bool]:
    """Show the interactive model picker.

    Returns:
        (model_id, changed) where *changed* is True when the returned model
        differs from *current*.
    """
    models, source = _load_model_options(provider, api_key, custom_url=custom_url, force_refresh=force_refresh)

    choice_map: dict[str, dict] = {}
    choices: list[str] = []

    for entry in models:
        raw_label = _picker_display_label(entry)
        # Prefix the currently-active model with a checkmark so it's visible.
        is_active = entry.get("id") == current
        label = ("✓ " + raw_label) if is_active else raw_label
        if label not in choice_map:
            choice_map[label] = entry
            choices.append(label)

    # Ensure the current model is represented even if it wasn't in the catalog.
    current_label_in_list = next(
        (lbl for lbl, e in choice_map.items() if e.get("id") == current), None
    )
    if current and current_label_in_list is None:
        fallback_label = f"✓ {provider} · {current}"
        choices.insert(0, fallback_label)
        choice_map[fallback_label] = {"id": current, "provider": provider, "label": fallback_label}
        current_label_in_list = fallback_label

    # Quick-option: keep current (one keypress to re-confirm).
    keep_label = f"↩  keep current: {current}" if current else None
    if keep_label:
        choices.insert(0, keep_label)
        choice_map[keep_label] = {"id": _KEEP_CURRENT_KEY}

    choices.append("custom model id")

    choice = questionary.select(
        f"Pick a model for {PROVIDERS.get(provider, {}).get('label', provider)}",
        choices=choices,
        default=keep_label if keep_label else choices[0],
        use_search_filter=True,
        use_jk_keys=False,
        style=get_questionary_style(),
    ).ask()

    if not choice:
        return current, False

    # "keep current" quick-option selected.
    if choice_map.get(choice, {}).get("id") == _KEEP_CURRENT_KEY:
        return current, False

    if choice == "custom model id":
        custom = questionary.text(
            "Model id",
            default=current,
            style=get_questionary_style(),
        ).ask()
        chosen = custom or current
        return chosen, chosen != current

    selected = choice_map.get(choice)
    if selected and selected.get("id") != _KEEP_CURRENT_KEY:
        chosen_id = selected.get("id", current)
        return chosen_id, chosen_id != current

    # Fallback: strip provider prefix if somehow present.
    if choice.startswith(f"{provider} · "):
        chosen_id = choice.split(" · ", 1)[1]
        return chosen_id, chosen_id != current

    return current, False


def new_project_wizard() -> tuple[str, dict]:
    """Interactive wizard; returns (name, cfg_dict)."""
    console.print()
    console.print(Panel(
        Text("Setup Step 1 of 4: Project Name", style="bold accent"),
        border_style="panel.border",
        padding=(0, 1),
    ))
    while True:
        raw_name = questionary.text(
            "Project name",
            default="default",
            style=get_questionary_style(),
        ).ask() or "default"
        try:
            name = validate_project_name(raw_name)
            break
        except ValueError as e:
            console.print(Text(f"Invalid name: {e}", style=ERROR))

    console.print()
    console.print(Panel(
        Text("Setup Step 2 of 4: Provider", style="bold accent"),
        border_style="panel.border",
        padding=(0, 1),
    ))
    from questionary import Choice
    provider_choices = [Choice(PROVIDERS[k]["label"], value=k) for k in PROVIDERS]
    provider = questionary.select(
        "Choose a provider",
        choices=provider_choices,
        default=next((c for c in provider_choices if c.value == "openrouter"), None),
        style=get_questionary_style(),
    ).ask() or "openrouter"

    console.print()
    console.print(Panel(
        Text("Setup Step 3 of 4: Default Model", style="bold accent"),
        border_style="panel.border",
        padding=(0, 1),
    ))
    default_model = PROVIDERS[provider]["default_model"]
    if provider == "openrouter":
        model_choice = questionary.autocomplete(
            f"Pick a model for {PROVIDERS.get(provider, {}).get('label', provider)}",
            choices=DEFAULT_MODELS_OPENROUTER + ["custom model id"],
            default="",
            validate=lambda text: text in DEFAULT_MODELS_OPENROUTER + ["custom model id"],
            style=get_questionary_style(),
        ).ask() or default_model
        if model_choice == "custom model id":
            default_model = questionary.text(
                "Model id",
                style=get_questionary_style(),
            ).ask() or default_model
        else:
            default_model = model_choice
    else:
        # For non-openrouter providers we skip the model picker here and let
        # cli.py show it on first use (so it has a live catalog available).
        default_model = ""

    if provider == "custom":
        from .providers import validate_custom_url
        while True:
            raw_url = questionary.text(
                "Base URL for this custom endpoint (https:// or http://localhost)",
                default="",
                style=get_questionary_style(),
            ).ask() or ""
            if not raw_url.strip():
                custom_url = ""
                break
            try:
                custom_url = validate_custom_url(raw_url)
                break
            except ValueError as e:
                console.print(Text(f"Invalid URL: {e}", style=ERROR))
    else:
        custom_url = ""

    console.print()
    console.print(Panel(
        Text("Setup Step 4 of 4: Working Directory", style="bold accent"),
        border_style="panel.border",
        padding=(0, 1),
    ))
    wdir = questionary.path(
        "Working directory",
        default=str(Path.cwd()),
        style=get_questionary_style(),
    ).ask() or str(Path.cwd())

    cfg = {"provider": provider, "model": default_model, "dir": wdir}
    if custom_url:
        cfg["url"] = custom_url
    set_project(name, cfg)
    console.print()
    console.print(f"[success]ok Project [bold]{name}[/bold] saved.[/success]")
    return name, cfg
