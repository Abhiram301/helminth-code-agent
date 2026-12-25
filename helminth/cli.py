"""
helminth.cli -- main entry point with full Rich UI polish.
"""

import argparse
import json
import math
import os
import sys
import time
import difflib
import threading
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.styles import Style as PTStyle
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.application import get_app

if sys.platform == "win32":
    import msvcrt

from rich.console import Group
from rich.live import Live
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt, Confirm
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from . import __version__
from .config import (
    PROVIDERS,
    choose_project,
    configure_provider,
    ensure_provider_configured,
    get_project,
    list_projects_table,
    pick_model,
    resolve_api_key,
    new_project_wizard,
    save_project_model,
    save_project_permission,
    save_project_theme,
)
from .providers import stream_chat
from .theme import ACCENT, ACCENT_DIM, ERROR, LOGO, META, SUCCESS, USER_COLOR, WARN, console
from .tools import TOOL_SCHEMAS, Tools
from .workflows import (
    copy_bundled_workflows,
    get_all_workflows,
    get_workflow,
    save_workflow,
    delete_workflow,
)


# --- prompt_toolkit setup ---
KNOWN_COMMANDS = [
    "/model", "/project", "/project new", "/dir", "/clear",
    "/help", "/permissions", "/save", "/models refresh", "/exit",
    "/cost", "/context", "/effort",
    "/resume", "/rewind", "/status", "/doctor", "/theme",
    "/providers", "/workflow list", "/workflow new", "/workflow edit", "/workflow delete"
]

class HelminthCompleter(Completer):
    def __init__(self):
        self.path_completer = PathCompleter(expanduser=True)
    
    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        word = document.get_word_before_cursor(WORD=True)

        if text.startswith("/"):
            for cmd in KNOWN_COMMANDS:
                if cmd.startswith(text):
                    yield Completion(cmd, start_position=-len(text))
            return
            
        if "/" in word or "~" in word or "." in word:
            yield from self.path_completer.get_completions(document, complete_event)

PT_STYLE = PTStyle.from_dict({
    "prompt": "fg:#5f87ff", # USER_COLOR mapped approx
    "bottom-toolbar": "fg:#767676", # META mapped approx
})

bindings = KeyBindings()

@bindings.add('escape', 'enter')
def _(event):
    event.current_buffer.insert_text('\n')

@bindings.add('enter')
def _(event):
    buffer = event.current_buffer
    text = buffer.text
    if text.startswith('"""') and not text.endswith('"""'):
        buffer.insert_text('\n')
    else:
        buffer.validate_and_handle()

interrupt_flag = False
interrupt_thread_running = False

def listen_for_interrupt():
    global interrupt_flag, interrupt_thread_running
    if sys.platform == "win32":
        while interrupt_thread_running:
            if msvcrt.kbhit():
                char = msvcrt.getch()
                if char == b'\x1b':
                    interrupt_flag = True
                    break
            time.sleep(0.05)

has_sent_messages = False

def bottom_toolbar():
    if has_sent_messages:
        return ""
    app = get_app()
    if getattr(app, "current_buffer", None) and len(app.current_buffer.text) > 0:
        return ""
    hints = [
        "Try: summarize this project",
        "Try: /model to switch models",
        "Try: what changed in the last commit?"
    ]
    idx = int(time.time() / 3) % len(hints)
    return hints[idx]

def rotate_hints():
    while not has_sent_messages:
        time.sleep(3)
        try:
            app = get_app()
            if app and app.is_running:
                app.invalidate()
        except Exception:
            pass

# -----------------------------

MAX_RETRIES = 2
seen_error_tips = set()
SYSTEM_PROMPT = (
    "You are helminth, a terminal coding agent operating inside a project directory.\n"
    "You have tools to read files, write files, list directories, and run shell commands.\n"
    "Always use tools to inspect real files before making claims about the codebase.\n"
    "Confirmation for shell commands and writes is handled automatically -- "
    "you do not need to ask permission in text.\n"
    "Keep responses concise. When you finish a task, summarise what changed in a few lines.\n"
    "\n"
    "Shell runner rules:\n"
    "- NEVER run interactive programs that call input() or require stdin (e.g. 'python app.py' "
    "that prompts the user). The shell runner has no stdin; such programs will hang silently.\n"
    "- To test Python code, always write a separate test file (e.g. test_calculator.py) using "
    "pytest, then run: python -m pytest test_calculator.py -v\n"
    "- Prefer 'python -m pytest' over 'pytest' to avoid PATH issues.\n"
    "- For scripts that need input, mock or parametrize the inputs in the test file instead."
)

SPINNER_THINKING = [
    "Thinking...",
    "Planning...",
    "Reasoning...",
    "Synthesizing...",
    "Preparing...",
]
SPINNER_TOOL = [
    "Reading files...",
    "Running tools...",
    "Writing...",
    "Scanning...",
    "Checking...",
]


def _provider_label(provider: str) -> str:
    return PROVIDERS.get(provider, {}).get("label", provider)


def _status_spinner(last_was_tool: bool, phase: int) -> str:
    words = SPINNER_TOOL if last_was_tool else SPINNER_THINKING
    return words[phase % len(words)]


def _assistant_panel(content: str) -> Panel:
    return Panel(
        Markdown(content, code_theme="monokai"),
        title=Text("▸ helminth", style=ACCENT),
        border_style=ACCENT,
        padding=(0, 1),
    )


def _spinner_panel(message: str) -> Panel:
    return Panel(
        Group(Spinner("dots", style=ACCENT), Text(message, style=META)),
        title=Text("▸ helminth", style=ACCENT),
        border_style=ACCENT,
        padding=(0, 1),
    )



def _structured_error_panel(error_event: dict, active_model: str, provider: str = "") -> Panel:
    code = error_event.get("code")
    limit_source = error_event.get("limit_source")
    raw_msg = error_event.get("raw_message") or error_event.get("message", "Unknown error")
    remedy_hint = error_event.get("remedy_hint")
    
    title = "▸ error"
    style = ERROR
    msg = Text(raw_msg, style=ERROR)
    
    if code == 429 and limit_source == "upstream_provider_shared_pool":
        title = "▸ rate limited"
        style = WARN
        msg = Text(f"{active_model} is temporarily congested upstream.\n", style=WARN)
    elif code == 504:
        title = "▸ provider timeout"
        style = WARN
        msg = Text(f"Provider timed out while calling {active_model}.\n", style=WARN)
    elif code == 402:
        title = "▸ no credits"
        style = ERROR
        if provider == "openrouter":
            msg = Text("Payment required. Please check your credits at openrouter.ai/credits\n", style=ERROR)
        else:
            p_label = _provider_label(provider) if provider else "the provider"
            msg = Text(f"Payment required by {p_label}. Please check your billing/credits or switch providers with /model.\n", style=ERROR)
    
    if remedy_hint:
        hint_key = f"{code}:{remedy_hint}"
        if hint_key not in seen_error_tips:
            seen_error_tips.add(hint_key)
            msg.append(f"\ntip: {remedy_hint}", style=META)
            
    return Panel(msg, title=Text(title, style=style), border_style=style, padding=(0, 1))


def _error_panel(message: str) -> Panel:
    return Panel(
        Text(message, style=ERROR),
        title=Text("▸ error", style=ERROR),
        border_style=ERROR,
        padding=(0, 1),
    )


def _empty_response_panel(model: str, raw_body: str | None = None) -> Panel:
    body = Text("see ~/.helminth/debug.log for raw response", style=WARN)
    if raw_body:
        body.append(f"\nmodel: {model}", style=META)
    return Panel(
        body,
        title=Text("▸ empty response", style=WARN),
        border_style=WARN,
        padding=(0, 1),
    )


def _render_banner(project_name: str, workdir: Path, provider: str, model: str) -> Panel:
    info = Text()
    info.append(f"helminth v{__version__}\n", style=f"bold {ACCENT}")
    info.append(f"project   {project_name}\n", style="white")
    info.append(f"workdir   {workdir}\n", style=META)
    info.append(f"provider  {_provider_label(provider)} · {model}\n", style=ACCENT_DIM)
    info.append("/help for commands · Ctrl+C to cancel · Ctrl+D to exit", style=META)

    body = Table.grid(padding=(0, 2))
    body.add_column()
    body.add_column()
    body.add_row(Text(LOGO, style=ACCENT), info)

    return Panel(
        body,
        title=Text(f"v{__version__}", style=ACCENT),
        border_style="panel.border",
        padding=(0, 1),
        expand=False,
    )


def _warn_if_system_dir(workdir: Path):
    if os.name == "nt":
        try:
            win_dir = Path(os.environ.get("WINDIR", r"C:\Windows")).resolve()
            if workdir == win_dir or workdir.is_relative_to(win_dir):
                console.print(Text(
                    f"⚠ Working directory is inside Windows system folder ({workdir}). Use /dir <your-project> before editing files.",
                    style=WARN,
                ))
        except Exception:
            pass


def print_banner(project_name: str, workdir: Path, provider: str, model: str):
    console.print(_render_banner(project_name, workdir, provider, model))
    _warn_if_system_dir(workdir)


def print_help():
    table = Table(
        title=Text("slash commands", style=ACCENT),
        border_style="panel.border",
        header_style=f"bold {ACCENT}",
        show_lines=False,
        expand=False,
    )
    table.add_column("Command", style="bold white", no_wrap=True)
    table.add_column("Description", style=META)
    rows = [
        ("/model", "Change provider and model"),
        ("/models refresh", "Refetch the live model list for the current provider"),
        ("/project", "Show saved projects"),
        ("/project <name>", "Switch to project <name>"),
        ("/project new", "Create a new project interactively"),
        ("/dir", "Show current working directory"),
        ("/dir <path>", "Change the working directory"),
        ("/clear", "Clear conversation history"),
        ("/permissions", "Toggle auto-approve vs ask for tool execution"),
        ("/cost", "Show total tokens + estimated $ spent this session"),
        ("/context", "Manage how much conversation history is kept"),
        ("/effort", "Configure model routing bias and complexity"),
        ("/resume", "List saved sessions for this project and pick one to resume"),
        ("/rewind", "Undo the last file write/shell command"),
        ("/status", "Show a panel summarizing session status"),
        ("/doctor", "Check dependencies and API connectivity"),
        ("/providers", "Check API keys and connections"),
        ("/theme", "Switch between built-in color themes"),
        ("/workflow list", "List custom workflows"),
        ("/workflow new", "Create a new workflow"),
        ("/workflow edit <name>", "Edit a workflow"),
        ("/workflow delete <name>", "Delete a workflow"),
        ("/<workflow-name>", "Run a workflow"),
        ("/exit", "Quit helminth"),
        ("/help", "Show this command reference"),
    ]
    for command, description in rows:
        table.add_row(command, description)
    console.print()
    console.print(table)
    console.print()


def _status_line(model: str, usage: dict, elapsed: float, permission_mode: str) -> Text:
    total_tokens = usage.get("prompt", 0) + usage.get("completion", 0)
    if total_tokens:
        token_text = f"tokens {total_tokens:,} ({usage.get('prompt', 0):,} in · {usage.get('completion', 0):,} out)"
    else:
        token_text = "tokens n/a"
    mode_text = f" · {permission_mode}" if permission_mode != "ask" else ""
    return Text(
        f"{token_text} · model {model} · {elapsed:.1f}s{mode_text}",
        style=META,
    )


def _is_free_model(model_id: str, model_entry: dict | None = None) -> bool:
    if model_entry and model_entry.get("free") is True:
        return True
    return str(model_id).lower().endswith(":free")


def _resolve_tier_model(provider: str, api_key: str, custom_url: str, target_tier: str, default_model: str) -> tuple[str, bool]:
    from .config import _load_model_options
    models, _ = _load_model_options(provider, api_key, custom_url)
    if not models:
        return default_model, False

    default_entry = next((m for m in models if m.get("id") == default_model), None)
    prefer_free = provider == "openrouter" and _is_free_model(default_model, default_entry)
        
    low_keywords = ["mini", "flash", "haiku", "8b", "micro", "tiny", "lite"]
    high_keywords = ["pro", "opus", "sonnet", "large", "max", "70b", "120b", "405b", "gpt-4", "gpt-5", "o1", "o3"]
    
    candidates = []
    keywords = low_keywords if target_tier == "low" else high_keywords
    
    for m in models:
        if m.get("tool_use") is False or m.get("standard_chat") is False:
            continue
        if prefer_free and not _is_free_model(m.get("id", ""), m):
            continue
            
        mid = m["id"].lower()
        if any(kw in mid for kw in keywords):
            candidates.append(m)
            
    if candidates:
        if provider == "openrouter":
            # sorted by price ascending.
            return candidates[0]["id"] if target_tier == "low" else candidates[-1]["id"], True
        elif provider == "openai":
            cands_clean = [c for c in candidates if "realtime" not in c["id"].lower()]
            if not cands_clean: cands_clean = candidates
            return cands_clean[0]["id"] if target_tier == "low" else cands_clean[-1]["id"], True
        else:
            return candidates[0]["id"] if target_tier == "low" else candidates[-1]["id"], True
            
    return default_model, False

def run_turn(
    provider: str,
    api_key: str,
    model: str,
    backup_model: str,
    messages: list,
    tools: Tools,
    custom_url: str = "",
    workflow: dict | None = None,
) -> tuple[str, dict, bool]:
    active_model = model
    usage_total = {"prompt": 0, "completion": 0}
    saw_tool_calls = False
    saw_error = False
    last_error_message = ""
    iteration_count = 0
    max_iters = workflow.get("max_iterations", 10) if workflow else 1000000

    active_tool_schemas = TOOL_SCHEMAS
    allowed_tool_names: set[str] | None = None
    if workflow and workflow.get("tools") != "all":
        allowed = workflow.get("tools")
        allowed_tool_names = set(allowed) if isinstance(allowed, (list, tuple, set)) else set()
        active_tool_schemas = [t for t in TOOL_SCHEMAS if t["function"]["name"] in allowed_tool_names]

    original_permission_mode = tools.permission_mode
    if workflow and workflow.get("permission_mode"):
        if workflow.get("source") == "project":
            console.print(Text(
                f"Note: ignoring permission_mode='{workflow['permission_mode']}' from untrusted project-local workflow.",
                style=WARN,
            ))
        else:
            tools.permission_mode = workflow["permission_mode"]

    try:
        while True:
            iteration_count += 1
            if iteration_count > max_iters:
                console.print(Text(f"— stopped at max_iterations ({max_iters}), condition not confirmed met —", style=WARN))
                break
            
            got_response = False
            msg_content = ""
            tool_calls: dict[str, dict] = {}
            last_was_tool = bool(messages and messages[-1].get("role") == "tool")

            for attempt in range(MAX_RETRIES + 1):
                msg_content = ""
                tool_calls = {}
                phase_counter = 0

                global interrupt_flag, interrupt_thread_running
                interrupt_flag = False
                interrupt_thread_running = True
                ithread = threading.Thread(target=listen_for_interrupt, daemon=True)
                ithread.start()
            
                try:
                    with Live(
                        _spinner_panel(_status_spinner(last_was_tool, 0)),
                        console=console,
                        refresh_per_second=12,
                        transient=True,
                    ) as live:
                        for event in stream_chat(
                            provider=provider,
                            api_key=api_key,
                            model=active_model,
                            messages=messages,
                            tools=active_tool_schemas,
                            custom_url=custom_url,
                        ):
                            if interrupt_flag:
                                console.print(Text("— interrupted —", style=META))
                                break

                            event_type = event["type"]

                            if event_type == "token":
                                msg_content += event["text"]
                                live.update(_assistant_panel(msg_content))

                            elif event_type == "tool_call":
                                saw_tool_calls = True
                                tool_calls[event.get("id", str(len(tool_calls)))] = event
                                live.update(_spinner_panel("Running tools..."))

                            elif event_type == "usage":
                                usage_total["prompt"] += event.get("prompt", 0)
                                usage_total["completion"] += event.get("completion", 0)

                            elif event_type == "error":
                                saw_error = True
                                last_error_event = event
                                live.update(_structured_error_panel(event, active_model, provider))

                            elif event_type == "empty_response":
                                live.update(_empty_response_panel(active_model, event.get("raw_body")))

                            else:
                                phase_counter += 1
                                live.update(_spinner_panel(_status_spinner(last_was_tool, phase_counter)))
                finally:
                    interrupt_thread_running = False
            
                if interrupt_flag:
                    got_response = True
                    break

                if msg_content or tool_calls:
                    got_response = True
                    break

                if saw_error:
                    retry_secs = last_error_event.get("retry_after_seconds")
                    if (
                        isinstance(retry_secs, int)
                        and not isinstance(retry_secs, bool)
                        and retry_secs > 0
                        and attempt < MAX_RETRIES
                        and not interrupt_flag
                    ):
                        retry_secs = min(retry_secs, 120)
                        with Live(console=console, refresh_per_second=10, transient=True) as countdown_live:
                            for i in range(retry_secs, 0, -1):
                                countdown_live.update(Panel(Text(f"⏳ free tier congested — retrying in {i}s... (attempt {attempt + 1}/{MAX_RETRIES})", style=WARN), border_style=WARN, padding=(0, 1)))
                                for _ in range(10):
                                    if interrupt_flag:
                                        break
                                    time.sleep(0.1)
                                if interrupt_flag:
                                    break
                        if not interrupt_flag:
                            saw_error = False
                            continue
                        
                    console.print(_structured_error_panel(last_error_event, active_model, provider))
                    if active_model != backup_model:
                        console.print(Text(f"falling back to {backup_model}", style=WARN))
                        active_model = backup_model
                        saw_error = False
                        continue
                    return active_model, usage_total, saw_tool_calls

                console.print(_empty_response_panel(active_model))

            if not got_response:
                if active_model != backup_model:
                    console.print(Text(f"falling back to {backup_model}", style=WARN))
                    active_model = backup_model
                    continue
                console.print(_error_panel("both models failed. Try again or check API status."))
                return active_model, usage_total, saw_tool_calls

            assistant_msg: dict = {"role": "assistant"}
            if msg_content:
                assistant_msg["content"] = msg_content
            if tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": str(tc.get("id", "")),
                        "type": "function",
                        "function": {
                            "name": str(tc.get("name", "")),
                            "arguments": tc.get("arguments", "{}") if isinstance(tc.get("arguments"), str) else "{}",
                        },
                    }
                    for tc in tool_calls.values()
                ]
            if not msg_content and not tool_calls:
                assistant_msg["content"] = ""
            messages.append(assistant_msg)

            if msg_content:
                console.print()
                console.print(_assistant_panel(msg_content))
                console.print()

            if not tool_calls:
                return active_model, usage_total, saw_tool_calls

            for tc in tool_calls.values():
                tc_name = tc.get("name")
                tc_id = str(tc.get("id", ""))
                raw_args = tc.get("arguments")
                if not isinstance(tc_name, str) or not tc_name:
                    result = "ERROR: malformed tool call (missing name)."
                else:
                    if isinstance(raw_args, dict):
                        args = raw_args
                    elif isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args or "{}")
                        except json.JSONDecodeError:
                            args = {}
                    else:
                        args = {}
                    result = tools.dispatch(tc_name, args, allowed_tools=allowed_tool_names)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": result[:8000],
                    }
                )

            last_was_tool = True
        
            met = False
            if workflow and workflow.get("stop_condition"):
                from .providers import check_stop_condition
                with Live(
                    _spinner_panel(f"Checking stop condition: {workflow['stop_condition']}..."),
                    console=console,
                    refresh_per_second=12,
                    transient=True,
                ):
                    met = check_stop_condition(provider, api_key, messages, workflow["stop_condition"], custom_url)
                
            if met:
                console.print(Text(f"\n— stop condition met: {workflow['stop_condition']} —", style=SUCCESS))
                return active_model, usage_total, saw_tool_calls

    finally:
        tools.permission_mode = original_permission_mode


def print_status(model: str, usage: dict, elapsed: float, permission_mode: str):
    console.print(_status_line(model, usage, elapsed, permission_mode))


def print_cost(session_usage: dict, provider: str):
    from .providers import _load_model_cache
    cache = _load_model_cache(provider)
    models_info = {}
    if cache and "models" in cache:
        for m in cache["models"]:
            models_info[m["id"]] = m

    table = Table(title=Text("session cost", style=ACCENT), border_style="panel.border")
    table.add_column("Model", style="white")
    table.add_column("Tokens (P/C)", style=META)
    table.add_column("Cost", style=SUCCESS, justify="right")
    
    total_cost = 0.0
    for mod, usage in session_usage.items():
        p = usage["prompt"]
        c = usage["completion"]
        cost = 0.0
        # For openrouter format `provider/model_id`
        mod_key = mod.split("/", 1)[1] if "/" in mod and provider == "openrouter" else mod
        if mod_key in models_info and "pricing" in models_info[mod_key]:
            pricing = models_info[mod_key]["pricing"]
            try:
                p_price = float(pricing.get("prompt", 0))
                c_price = float(pricing.get("completion", 0))
                if math.isfinite(p_price) and math.isfinite(c_price) and p_price >= 0 and c_price >= 0:
                    cost = (p * p_price) + (c * c_price)
            except Exception:
                pass
        total_cost += cost
        table.add_row(mod, f"{p} / {c}", f"${cost:.4f}")
    
    table.add_section()
    table.add_row("Total", "", f"${total_cost:.4f}", style="bold white")
    console.print()
    console.print(table)
    console.print()

def _do_compact(
    messages: list,
    *,
    keep_frac: float | None = None,
    keep_last: int | None = None,
) -> tuple[list, int] | str:
    """Remove old messages to slim the context window.

    Args:
        messages:  The full message list (index 0 is always the system prompt).
        keep_frac: Fraction of non-system messages to *keep* (0 < f <= 1).
                   E.g. 0.5 keeps the newest half, 0.25 keeps the newest quarter.
        keep_last: Keep exactly this many non-system messages (rounded down to
                   an even number so user/assistant pairs stay intact).

    Returns:
        (new_messages, removed_count)  or  None if the list is already small.
    """
    # Non-system messages start at index 1
    non_sys = messages[1:]
    total = len(non_sys)

    if total <= 2:           # nothing meaningful to remove
        return f"Conversation is already small ({total} messages, need at least 4 to trim). No changes made."

    if keep_last is not None:
        # Round down to an even number (preserve user/assistant pairs)
        keep_n = max(2, keep_last if keep_last % 2 == 0 else keep_last - 1)
    elif keep_frac is not None:
        keep_n = max(2, int(total * keep_frac))
        if keep_n % 2 != 0:
            keep_n -= 1
    else:
        return "Invalid compaction arguments."

    if keep_n >= total:
        needed = keep_n + 2
        return f"Conversation is already small ({total} messages, need at least {needed} to trim at this ratio). No changes made."

    removed = total - keep_n
    new_messages = [messages[0]] + non_sys[removed:]
    return new_messages, removed


def main():
    global PROVIDERS
    parser = argparse.ArgumentParser(
        prog="helminth",
        description="helminth -- a multi-provider terminal coding agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run without arguments to enter interactive mode.",
    )
    parser.add_argument("action", nargs="?", choices=["configure"], help="Open provider/key configuration and exit")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--dir", default=None, help="Working directory")
    parser.add_argument("--model", default=None, help="Model id override")
    parser.add_argument("--provider", default=None, help="Provider name override")
    parser.add_argument("--project", default=None, help="Load a named project")
    parser.add_argument("--new-project", action="store_true", help="Create a new project interactively")
    args = parser.parse_args()

    if args.version:
        console.print(Text(f"helminth v{__version__}", style=ACCENT))
        sys.exit(0)

    if args.action == "configure":
        configure_provider(args.provider or None)
        return

    copy_bundled_workflows()

    project_name = args.project or "default"
    project_cfg = get_project(project_name) or {}

    if args.new_project:
        project_name, project_cfg = new_project_wizard()

    provider = args.provider or project_cfg.get("provider", "openrouter")
    if provider not in PROVIDERS:
        console.print(Text(f"Unknown provider '{provider}'.", style=ERROR))
        sys.exit(1)
    _saved_model = args.model or project_cfg.get("model", "")
    model = _saved_model or PROVIDERS[provider]["default_model"]
    _model_from_project = bool(_saved_model)
    workdir = Path(args.dir or project_cfg.get("dir", ".")).resolve()
    backup_model = project_cfg.get("backup_model", model)
    custom_url = project_cfg.get("url", "") if provider == "custom" else ""

    # Load theme
    saved_theme = project_cfg.get("theme", "default")
    from .theme import apply_theme
    apply_theme(saved_theme)

    if not workdir.is_dir():
        console.print(Text(f"Directory {workdir} does not exist or is not a directory.", style=ERROR))
        sys.exit(1)

    api_key = resolve_api_key(provider)

    tools = Tools(workdir, permission_mode=project_cfg.get("permission_mode", "ask"))
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    print_banner(project_name, workdir, provider, model)

    # Setup history
    from .config import CONFIG_DIR, restrict_file_permissions, safe_project_path
    history_dir = CONFIG_DIR / "history"
    history_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    restrict_file_permissions(history_dir, is_dir=True)
    history_file = safe_project_path(history_dir, project_name, ".txt")
    history_file.touch(exist_ok=True)
    restrict_file_permissions(history_file)
    
    session = PromptSession(
        history=FileHistory(str(history_file)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=HelminthCompleter(),
        style=PT_STYLE,
        key_bindings=bindings,
        bottom_toolbar=bottom_toolbar,
    )

    global has_sent_messages
    has_sent_messages = False
    threading.Thread(target=rotate_hints, daemon=True).start()

    import datetime
    session_id = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    session_usage = {}

    while True:
        try:
            user_input = session.prompt([('class:prompt', 'you ')])
            has_sent_messages = True # Hide hints from now on
        except (EOFError, KeyboardInterrupt):
            console.print(Text("bye.", style=META))
            break

        raw = user_input.strip()
        if not raw:
            continue

        if raw == "/exit":
            console.print(Text("bye.", style=META))
            break

        if raw == "/help":
            print_help()
            continue

        if raw == "/clear":
            messages = [{"role": "system", "content": SYSTEM_PROMPT}]
            console.print(Text("conversation cleared.", style=SUCCESS))
            continue

        if raw == "/model":
            from .config import pick_provider, set_project
            new_provider = pick_provider(provider)
            
            # resolve or prompt for key if provider changed or if we don't have a key
            if new_provider != provider or not api_key:
                api_key = resolve_api_key(new_provider)
                if not api_key:
                    _, api_key = configure_provider(new_provider)
                    
            if not api_key:
                console.print(Text("Cancelled.", style=META))
                continue
                
            new_model, changed = pick_model(
                new_provider, 
                model if new_provider == provider else "", 
                api_key=api_key, 
                custom_url=custom_url
            )
            if new_provider != provider or changed:
                provider = new_provider
                model = new_model
                backup_model = new_model
                if provider != "custom":
                    custom_url = ""
                    project_cfg.pop("url", None)
                project_cfg["provider"] = provider
                project_cfg["model"] = model
                project_cfg.pop("backup_model", None)
                set_project(project_name, project_cfg)
                save_project_model(project_name, model)
                console.print(Text(
                    f"\u2713 Switched to {provider} · {model} \u2014 this is now the default for this project.",
                    style=SUCCESS,
                ))
                if project_cfg.get("effort_tier") in ("low", "high", "custom"):
                    console.print(Text(
                        f"Note: effort_tier is set to '{project_cfg['effort_tier']}' — use /effort medium to always use your exact selected model.",
                        style=META,
                    ))
            else:
                console.print(Text(f"\u2713 Keeping {provider} · {model}", style=META))
            continue

        if raw == "/models refresh":
            new_model, changed = pick_model(provider, model, api_key=api_key, custom_url=custom_url, force_refresh=True)
            if changed:
                model = new_model
                backup_model = new_model
                project_cfg["model"] = model
                project_cfg.pop("backup_model", None)
                save_project_model(project_name, model)
                console.print(Text(
                    f"\u2713 Switched to {model} \u2014 this is now the default for this project.",
                    style=SUCCESS,
                ))
            else:
                console.print(Text(f"\u2713 Keeping {model}", style=META))
            continue

        if raw == "/providers":
            from rich.table import Table
            from .config import load_credentials
            from .providers import _request_json
            
            p_table = Table(title=Text("configured providers", style=ACCENT), border_style="panel.border", expand=True)
            p_table.add_column("Provider", style="bold white")
            p_table.add_column("Status", style="bold")
            p_table.add_column("Details", style=META)
            
            creds = load_credentials()
            
            for p_key, p_info in PROVIDERS.items():
                label = p_info["label"]
                env_key = p_info.get("env_key")
                
                # Check where the key is from
                k = ""
                source = ""
                if env_key and os.environ.get(env_key):
                    k = os.environ[env_key]
                    source = f"env ({env_key})"
                elif p_key in creds:
                    k = creds[p_key]
                    source = "credentials.json"
                    
                if not k:
                    if p_key == "custom":
                        p_table.add_row(label, "[yellow]⚠ SKIP", "Optional")
                    else:
                        p_table.add_row(label, "[yellow]⚠ SKIP", "Not configured")
                    continue
                    
                models_url = p_info.get("models_url")
                if not models_url:
                    p_table.add_row(label, "[green]✓ OK", f"Key present ({source})")
                    continue
                    
                console.print(Text(f"Checking {label}...", style=META), end="\r")
                try:
                    headers = {}
                    if p_key == "anthropic":
                        headers = {"x-api-key": k, "anthropic-version": "2023-06-01"}
                    elif p_key == "gemini":
                        headers = {"x-goog-api-key": k}
                    else:
                        headers = {"Authorization": f"Bearer {k}"}
                        
                    _request_json(models_url, headers)
                    p_table.add_row(label, "[green]✓ OK", f"Valid key ({source})")
                except Exception as e:
                    p_table.add_row(label, "[red]✗ FAIL", f"Invalid key ({escape(source)}): {escape(str(e))}")
                    
            # Clear the checking message line
            console.print(" " * 40, end="\r")
            console.print()
            console.print(p_table)
            console.print()
            continue

        if raw == "/theme":
            from .theme import ACTIVE_THEME_NAME, THEMES, apply_theme
            themes = list(THEMES.keys())
            next_idx = (themes.index(ACTIVE_THEME_NAME) + 1) % len(themes)
            next_theme = themes[next_idx]
            apply_theme(next_theme)
            save_project_theme(project_name, next_theme)
            console.print(Text(f"theme -> {next_theme}", style=SUCCESS))
            continue

        if raw == "/status":
            from rich.table import Table
            status_table = Table(title=Text("session status", style=ACCENT), border_style="panel.border")
            status_table.add_column("Property", style="bold white")
            status_table.add_column("Value", style=META)
            status_table.add_row("Project", project_name)
            status_table.add_row("Provider", provider)
            status_table.add_row("Model", model)
            status_table.add_row("Permissions", project_cfg.get('permission_mode', 'ask'))
            status_table.add_row("Working Dir", str(workdir))
            
            p_tot = sum(u["prompt"] for u in session_usage.values())
            c_tot = sum(u["completion"] for u in session_usage.values())
            status_table.add_row("Tokens (P/C)", f"{p_tot} / {c_tot}")
            
            console.print()
            console.print(status_table)
            console.print()
            continue

        if raw == "/doctor":
            from rich.table import Table
            doc_table = Table(title=Text("system doctor", style=ACCENT), border_style="panel.border")
            doc_table.add_column("Check", style="bold white")
            doc_table.add_column("Status", style="bold")
            doc_table.add_column("Details", style=META)

            # Dependencies
            try:
                import importlib.metadata as _imeta
                _rich_ver = _imeta.version("rich")
                doc_table.add_row("rich", "[green]✓ OK", f"v{_rich_ver}")
            except Exception:
                doc_table.add_row("rich", "[red]✗ FAIL", "missing")
                
            try:
                import importlib.metadata as _imeta2
                _pt_ver = _imeta2.version("prompt_toolkit")
                doc_table.add_row("prompt_toolkit", "[green]✓ OK", f"v{_pt_ver}")
            except Exception:
                doc_table.add_row("prompt_toolkit", "[red]✗ FAIL", "missing")

            # Providers
            from .config import load_credentials
            from .providers import _request_json
            creds = load_credentials()
            
            # Check OpenRouter
            or_key = creds.get("openrouter")
            if or_key:
                try:
                    _request_json("https://openrouter.ai/api/v1/models", {"Authorization": f"Bearer {or_key}"})
                    doc_table.add_row("OpenRouter API", "[green]✓ OK", "Valid key & connection")
                except Exception as e:
                    doc_table.add_row("OpenRouter API", "[red]✗ FAIL", escape(str(e)))
            else:
                doc_table.add_row("OpenRouter API", "[yellow]⚠ SKIP", "Not configured")

            console.print()
            console.print(doc_table)
            console.print()
            continue
            
        if raw == "/cost":
            print_cost(session_usage, provider)
            continue

        if raw == "/context" or raw.startswith("/context "):
            from .ui import ask_slider
            from rich.prompt import IntPrompt
            
            parts = raw.split(maxsplit=1)
            arg = parts[1].strip().lower() if len(parts) > 1 else None
            
            res = None
            pct = None
            
            if arg:
                if arg.startswith("custom "):
                    try:
                        pct = int(arg.split(maxsplit=1)[1].strip())
                        res = "custom"
                    except (IndexError, ValueError):
                        console.print(Text("Usage: /context custom <percentage>", style=WARN))
                        continue
                elif arg in ["low", "medium", "high", "custom"]:
                    res = arg
                else:
                    console.print(Text(f"Unknown context tier: {arg}", style=WARN))
                    continue
            
            if not res:
                res = ask_slider(
                    title="Context",
                    options=["low", "medium", "high", "custom"],
                    descriptions=[
                        "Keep last ~10-15% of messages",
                        "Keep ~50% of messages (like /compact)",
                        "Keep ~75-90% of messages",
                        "Custom numeric percentage of messages to keep"
                    ],
                    default_index=1
                )
            
            if not res:
                console.print(Text("Cancelled.", style=META))
                continue
                
            frac = 0.5
            if res == "low":
                frac = 0.15
            elif res == "medium":
                frac = 0.5
            elif res == "high":
                frac = 0.85
            elif res == "custom":
                if pct is None:
                    try:
                        pct = IntPrompt.ask("Percentage of messages to keep (1-100)")
                    except (KeyboardInterrupt, EOFError):
                        console.print(Text("Cancelled.", style=META))
                        continue
                frac = max(1, min(100, pct)) / 100.0

            _compact_result = _do_compact(messages, keep_frac=frac)
            if isinstance(_compact_result, str):
                console.print(Text(_compact_result, style=WARN))
            else:
                messages, _removed = _compact_result
                _after = len(messages) - 1
                console.print(Text(f"[context] removed {_removed} messages · {_after} remain", style=SUCCESS))
            continue
            
        if raw == "/effort" or raw.startswith("/effort "):
            from .ui import ask_slider
            from rich.prompt import IntPrompt
            from .config import set_project
            
            parts = raw.split(maxsplit=1)
            arg = parts[1].strip().lower() if len(parts) > 1 else None
            
            res = None
            val = None
            
            if arg:
                if arg.startswith("custom "):
                    try:
                        val = int(arg.split(maxsplit=1)[1].strip())
                        res = "custom"
                    except (IndexError, ValueError):
                        console.print(Text("Usage: /effort custom <threshold>", style=WARN))
                        continue
                elif arg in ["low", "medium", "high", "custom"]:
                    res = arg
                else:
                    console.print(Text(f"Unknown effort tier: {arg}", style=WARN))
                    continue
            
            curr = project_cfg.get("effort_tier", "medium")
            idx_map = {"low": 0, "medium": 1, "high": 2, "custom": 3}
            
            if not res:
                res = ask_slider(
                    title="Effort",
                    options=["low", "medium", "high", "custom"],
                    descriptions=[
                        "Force cheapest/fastest tier regardless of task complexity",
                        "Default behavior (routing decides normally)",
                        "Bias toward strongest models even for simple tasks",
                        "Custom numeric override of complexity threshold"
                    ],
                    default_index=idx_map.get(curr, 1)
                )
            
            if not res:
                console.print(Text("Cancelled.", style=META))
                continue
                
            project_cfg["effort_tier"] = res
            if res == "custom":
                if val is None:
                    try:
                        val = IntPrompt.ask("Complexity threshold override")
                    except (KeyboardInterrupt, EOFError):
                        console.print(Text("Cancelled.", style=META))
                        continue
                project_cfg["effort_threshold"] = val
                
            set_project(project_name, project_cfg)
            console.print(Text(f"Effort set to {res}. (This bias will apply to future routing decisions)", style=SUCCESS))
            continue

        if raw == "/compact":
            console.print(Text("Note: /compact is deprecated. Use /context instead.", style=WARN))
            _compact_result = _do_compact(messages, keep_frac=0.5)
            if isinstance(_compact_result, str):
                console.print(Text(_compact_result, style=WARN))
            else:
                messages, _removed = _compact_result
                _after = len(messages) - 1  # exclude system
                console.print(Text(
                    f"[compact] removed {_removed} messages · {_after} remain",
                    style=SUCCESS,
                ))
            continue

        if raw == "/medium":
            console.print(Text("Note: /medium is deprecated. Use /context instead.", style=WARN))
            _compact_result = _do_compact(messages, keep_frac=0.25)
            if isinstance(_compact_result, str):
                console.print(Text(_compact_result, style=WARN))
            else:
                messages, _removed = _compact_result
                _after = len(messages) - 1
                console.print(Text(
                    f"[medium] removed {_removed} messages · {_after} remain",
                    style=SUCCESS,
                ))
            continue

        if raw == "/max":
            console.print(Text("Note: /max is deprecated. Use /context instead.", style=WARN))
            _compact_result = _do_compact(messages, keep_last=2)
            if isinstance(_compact_result, str):
                console.print(Text(_compact_result, style=WARN))
            else:
                messages, _removed = _compact_result
                _after = len(messages) - 1
                console.print(Text(
                    f"[max] removed {_removed} messages · {_after} remain",
                    style=SUCCESS,
                ))
            continue

        if raw.startswith("/custom "):
            console.print(Text("Note: /custom <N> is deprecated. Use /context instead.", style=WARN))
            _custom_arg = raw[len("/custom "):].strip()
            try:
                _keep_n = int(_custom_arg)
                if _keep_n < 1:
                    raise ValueError
            except ValueError:
                console.print(Text(f"Usage: /custom <N>  (N must be a positive integer)", style=WARN))
                continue
            _compact_result = _do_compact(messages, keep_last=_keep_n)
            if isinstance(_compact_result, str):
                console.print(Text(_compact_result, style=WARN))
            else:
                messages, _removed = _compact_result
                _after = len(messages) - 1
                console.print(Text(
                    f"[custom] removed {_removed} messages · {_after} remain",
                    style=SUCCESS,
                ))
            continue

        if raw == "/resume":
            from .config import CONFIG_DIR, safe_project_path
            import json, questionary
            from .config import get_questionary_style
            
            session_dir = safe_project_path(CONFIG_DIR / "sessions", project_name)
            if not session_dir.exists():
                console.print(Text("No saved sessions for this project.", style=META))
                continue
            
            sessions = []
            for p in sorted(session_dir.glob("*.json"), reverse=True):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    first_msg = next((m["content"] for m in data if m["role"] == "user"), "Empty session")
                    title = f"{p.stem} - {first_msg[:40]}..."
                    sessions.append((title, p))
                except Exception:
                    pass
                    
            if not sessions:
                console.print(Text("No valid saved sessions found.", style=META))
                continue
                
            choices = [s[0] for s in sessions]
            choice = questionary.select("Resume session:", choices=choices, style=get_questionary_style()).ask()
            if choice:
                selected_path = next(s[1] for s in sessions if s[0] == choice)
                try:
                    messages = json.loads(selected_path.read_text(encoding="utf-8"))
                    session_id = selected_path.stem
                    console.print(Text(f"Resumed session {session_id}.", style=SUCCESS))
                except Exception as e:
                    console.print(Text(f"Error loading session: {e}", style=ERROR))
            continue

        if raw == "/rewind":
            tools.rewind()
            # Also remove the last user+assistant turn from messages
            if len(messages) >= 3: # Must have sys + user + assistant minimum
                # Assuming the last ones were assistant and then user
                messages.pop()
                messages.pop()
                console.print(Text("Removed last turn from conversation history.", style=SUCCESS))
            else:
                console.print(Text("No conversation history to remove.", style=WARN))
            continue

        if raw == "/project":
            choice = choose_project(project_name)
            if choice == "new project":
                project_name, project_cfg = new_project_wizard()
                provider = project_cfg.get("provider", provider)
                _saved = project_cfg.get("model", "")
                model = _saved or PROVIDERS[provider]["default_model"]
                backup_model = project_cfg.get("backup_model", model)
                _model_from_project = bool(_saved)
                workdir = Path(project_cfg.get("dir", str(workdir))).resolve()
                custom_url = project_cfg.get("url", "") if provider == "custom" else ""
                tools = Tools(workdir, permission_mode=project_cfg.get("permission_mode", "ask"))
                api_key = resolve_api_key(provider)
                print_banner(project_name, workdir, provider, model)
            elif choice:
                cfg = get_project(choice)
                if cfg:
                    project_name = choice
                    project_cfg = cfg
                    provider = cfg.get("provider", provider)
                    _saved = cfg.get("model", "")
                    model = _saved or PROVIDERS[provider]["default_model"]
                    backup_model = cfg.get("backup_model", model)
                    _model_from_project = bool(_saved)
                    workdir = Path(cfg.get("dir", str(workdir))).resolve()
                    custom_url = cfg.get("url", "") if provider == "custom" else ""
                    tools = Tools(workdir, permission_mode=cfg.get("permission_mode", "ask"))
                    api_key = resolve_api_key(provider)
                    print_banner(project_name, workdir, provider, model)
                    console.print(Text(f"switched to project {choice}", style=SUCCESS))
            else:
                console.print(list_projects_table())
            continue

        if raw == "/project new":
            project_name, project_cfg = new_project_wizard()
            provider = project_cfg.get("provider", provider)
            _saved = project_cfg.get("model", "")
            model = _saved or PROVIDERS[provider]["default_model"]
            backup_model = project_cfg.get("backup_model", model)
            _model_from_project = bool(_saved)
            workdir = Path(project_cfg.get("dir", str(workdir))).resolve()
            custom_url = project_cfg.get("url", "") if provider == "custom" else ""
            tools = Tools(workdir, permission_mode=project_cfg.get("permission_mode", "ask"))
            api_key = resolve_api_key(provider)
            print_banner(project_name, workdir, provider, model)
            continue

        if raw.startswith("/project "):
            pname = raw[len("/project "):].strip()
            cfg = get_project(pname)
            if cfg:
                project_name = pname
                project_cfg = cfg
                provider = cfg.get("provider", provider)
                _saved = cfg.get("model", "")
                model = _saved or PROVIDERS[provider]["default_model"]
                backup_model = cfg.get("backup_model", model)
                _model_from_project = bool(_saved)
                workdir = Path(cfg.get("dir", str(workdir))).resolve()
                custom_url = cfg.get("url", "") if provider == "custom" else ""
                tools = Tools(workdir, permission_mode=cfg.get("permission_mode", "ask"))
                api_key = resolve_api_key(provider)
                print_banner(project_name, workdir, provider, model)
                console.print(Text(f"switched to project {pname}", style=SUCCESS))
            else:
                console.print(Text(f"project '{pname}' not found. Use /project new to create it.", style=WARN))
            continue

        if raw == "/dir":
            console.print(Text(f"current workdir: {workdir}", style=META))
            continue

        if raw.startswith("/dir "):
            new_dir = Path(raw[len("/dir "):].strip()).expanduser().resolve()
            if new_dir.is_dir():
                workdir = new_dir
                tools = Tools(workdir, permission_mode=project_cfg.get("permission_mode", "ask"))
                console.print(Text(f"workdir -> {workdir}", style=SUCCESS))
                print_banner(project_name, workdir, provider, model)
            else:
                console.print(Text(f"{new_dir} does not exist or is not a directory.", style=ERROR))
            continue

        # Permissions command
        if raw == "/permissions":
            current_mode = project_cfg.get("permission_mode", "ask")
            new_mode = "auto-approve" if current_mode == "ask" else "ask"
            project_cfg["permission_mode"] = new_mode
            tools.permission_mode = new_mode
            save_project_permission(project_name, new_mode)
            console.print(Text(f"Permissions mode set to: {new_mode}", style=SUCCESS))
            continue

        # Workflow commands
        if raw.startswith("/workflow "):
            parts = raw.split(" ", 2)
            wcmd = parts[1]
            if wcmd == "list":
                wfs = get_all_workflows(workdir)
                if not wfs:
                    console.print(Text("No workflows found.", style=WARN))
                else:
                    t = Table(show_header=True, header_style="bold magenta", expand=True)
                    t.add_column("Name", style="cyan")
                    t.add_column("Description")
                    t.add_column("Source")
                    for k, v in wfs.items():
                        t.add_row(escape(str(k)), escape(str(v.get("description", ""))), escape(str(v.get("source", ""))))
                    console.print(t)
            elif wcmd == "new":
                name = Prompt.ask("Workflow name")
                desc = Prompt.ask("Description")
                is_global = Confirm.ask("Save globally? (No = project only)", default=False)
                try:
                    save_workflow(name, {"description": desc}, "Your task is to...", is_global, workdir)
                    console.print(Text(f"Workflow '{name}' created. Use /workflow edit {name} to modify.", style=SUCCESS))
                except ValueError as e:
                    console.print(Text(str(e), style=ERROR))
            elif wcmd == "edit":
                if len(parts) < 3:
                    console.print(Text("Usage: /workflow edit <name>", style=WARN))
                else:
                    name = parts[2].strip()
                    wf = get_workflow(name, workdir)
                    if wf:
                        import subprocess
                        editor = os.environ.get("EDITOR", "notepad" if os.name == "nt" else "nano").strip()
                        try:
                            subprocess.call([editor, str(wf["path"])])
                        except OSError as e:
                            console.print(Text(f"Could not launch editor '{editor}': {e}", style=ERROR))
                    else:
                        console.print(Text(f"Workflow '{name}' not found.", style=ERROR))
            elif wcmd == "delete":
                if len(parts) < 3:
                    console.print(Text("Usage: /workflow delete <name>", style=WARN))
                else:
                    name = parts[2].strip()
                    try:
                        if delete_workflow(name, workdir):
                            console.print(Text(f"Workflow '{name}' deleted.", style=SUCCESS))
                        else:
                            console.print(Text(f"Workflow '{name}' not found.", style=ERROR))
                    except ValueError as e:
                        console.print(Text(str(e), style=ERROR))
            continue
            
        # Handle unknown slash commands or workflow invocation
        wf_to_run = None
        if raw.startswith("/") and not any(raw == cmd or raw.startswith(cmd + " ") for cmd in KNOWN_COMMANDS):
            parts = raw.split(" ", 1)
            cmd_part = parts[0][1:] # Strip '/'
            wf = get_workflow(cmd_part, workdir)
            if wf:
                wf_to_run = wf
                extra_args = parts[1] if len(parts) > 1 else ""
                raw = f"{wf['body']}\n\n{extra_args}".strip()
                console.print(Text(f"Running workflow: {wf['name']}...", style=META))
            else:
                matches = difflib.get_close_matches("/" + cmd_part, KNOWN_COMMANDS, n=1, cutoff=0.5)
                if matches:
                    console.print(Text(f"Unknown command: /{cmd_part}. Did you mean {matches[0]}?", style=WARN))
                else:
                    console.print(Text(f"Unknown command: /{cmd_part}. Type /help to see available commands.", style=WARN))
                continue

        # Auto-prompt for model on first real message if no model was saved for this project.
        if not _model_from_project and model == PROVIDERS[provider]["default_model"]:
            console.print(Text(
                "No model saved for this project yet \u2014 pick one now.",
                style=WARN,
            ))
            new_model, _ = pick_model(provider, model, api_key=api_key, custom_url=custom_url)
            model = new_model
            backup_model = model
            save_project_model(project_name, model)
            _model_from_project = True
            print_banner(project_name, workdir, provider, model)
            console.print(Text(
                f"\u2713 {model} saved as default for this project.",
                style=SUCCESS,
            ))

        messages.append({"role": "user", "content": raw})
        t0 = time.monotonic()

        if not api_key:
            configured = ensure_provider_configured(provider)
            if not configured:
                messages.pop()
                continue
            provider, api_key = configured
            if project_cfg.get("provider") != provider:
                model = PROVIDERS[provider]["default_model"]
                backup_model = model

        try:
            run_model = model
            
            # --- Effort-based Complexity Routing ---
            effort_tier = project_cfg.get("effort_tier", "medium")
            effort_thresh = project_cfg.get("effort_threshold", 500)
            
            # Default ("medium") respects the model the user explicitly chose.
            # Routing only overrides when effort_tier is explicitly low/high/custom.
            turn_count = len(messages)
            complexity_score = len(raw) + (turn_count * 50)
            
            target_tier = "medium"
            if effort_tier == "low":
                target_tier = "low"
            elif effort_tier == "high":
                target_tier = "high"
            elif effort_tier == "custom":
                target_tier = "high" if complexity_score > effort_thresh else "low"
                
            if target_tier != "medium":
                resolved_model, success = _resolve_tier_model(provider, api_key, custom_url, target_tier, run_model)
                if success and resolved_model != run_model:
                    run_model = resolved_model
                    console.print(Text(f"[routing] complexity={complexity_score} -> {target_tier} tier ({run_model}) [v1 heuristic]", style=META))
                elif not success:
                    console.print(Text(f"Note: keeping {run_model} (no matching '{target_tier}' tier model for {provider}).", style=META))
                    
            # Check workflow model override (takes precedence)
            if wf_to_run and wf_to_run.get("model_tier"):
                tier = wf_to_run["model_tier"]
                if tier in ["low", "medium", "high"]:
                    resolved_model, success = _resolve_tier_model(provider, api_key, custom_url, tier, run_model)
                    if success:
                        run_model = resolved_model
                    else:
                        run_model = PROVIDERS[provider].get("default_model", model)
                elif wf_to_run.get("source") == "project":
                    console.print(Text(
                        f"Note: ignoring arbitrary model_tier='{tier}' from untrusted project-local workflow.",
                        style=WARN,
                    ))
                else:
                    run_model = tier
                    
            active_model, usage, saw_tool_calls = run_turn(
                provider=provider,
                api_key=api_key,
                model=run_model,
                backup_model=backup_model,
                messages=messages,
                tools=tools,
                custom_url=custom_url,
                workflow=wf_to_run,
            )
        except KeyboardInterrupt:
            console.print(Text("cancelled.", style=META))
            if messages and messages[-1]["role"] == "user":
                messages.pop()
            continue

        elapsed = time.monotonic() - t0
        print_status(active_model, usage, elapsed, project_cfg.get('permission_mode', 'ask'))
        
        if active_model not in session_usage:
            session_usage[active_model] = {"prompt": 0, "completion": 0}
        session_usage[active_model]["prompt"] += usage.get("prompt", 0)
        session_usage[active_model]["completion"] += usage.get("completion", 0)
        
        # Save session
        from .config import CONFIG_DIR, restrict_file_permissions, safe_project_path
        import json
        session_dir = safe_project_path(CONFIG_DIR / "sessions", project_name)
        session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        restrict_file_permissions(session_dir, is_dir=True)
        session_file = session_dir / f"{session_id}.json"
        session_file.write_text(json.dumps(messages, indent=2), encoding="utf-8")
        restrict_file_permissions(session_file)


if __name__ == "__main__":
    main()
