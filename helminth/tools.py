"""
helminth.tools -- sandboxed file and shell tools with rich UI rendering.

Tool output rendered per type:
    read_file  -> compact one-liner summary
    list_dir   -> compact one-liner summary
    write_file -> unified diff panel (green +, red -)
    run_shell  -> styled command panel + live stdout/stderr
"""

import difflib
import os
import subprocess
from pathlib import Path

from rich.live import Live
from rich.panel import Panel
from rich.prompt import Prompt
from rich.syntax import Syntax
from rich.text import Text

from .theme import console, SUCCESS, ERROR, META


# OpenAI function-calling schema
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the full contents of a file relative to the working directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write (create or overwrite) a file relative to the working directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders in a directory relative to the working directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command in the working directory. Requires user confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_file",
            "description": "Remove (delete) a file relative to the working directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
]


# --- Helpers -----------------------------------------------------------------

def _tool_line(style: str, label: str, message: str) -> Text:
    line = Text("▸", style=style)
    line.append(f" {label} ", style=f"bold {style}")
    line.append(message, style=META)
    return line


def _build_diff_renderable(path: str, old_content: str, new_content: str):
    """Return a Rich Text showing a colored unified diff."""
    old_lines = old_content.splitlines(keepends=True) if old_content else []
    new_lines = new_content.splitlines(keepends=True)

    if not old_lines:
        diff_text = Text()
        diff_text.append(f"new file: {path}\n", style="bold color(214)")
        for line in new_lines[:120]:
            diff_text.append(f"+ {line}", style="color(76)")
        if len(new_lines) > 120:
            diff_text.append(f"\n... {len(new_lines) - 120} more lines ...", style="color(240)")
        return diff_text

    diff = list(difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="",
    ))

    if not diff:
        return Text("(no changes)", style="color(240)")

    diff_text = Text()
    for line in diff[:200]:
        if line.startswith("+++") or line.startswith("---"):
            diff_text.append(line + "\n", style="bold white")
        elif line.startswith("@@"):
            diff_text.append(line + "\n", style="color(75)")
        elif line.startswith("+"):
            diff_text.append(line + "\n", style="color(76)")
        elif line.startswith("-"):
            diff_text.append(line + "\n", style="color(196)")
        else:
            diff_text.append(line + "\n", style="color(245)")
    if len(diff) > 200:
        diff_text.append(f"\n... {len(diff) - 200} more diff lines ...", style="color(240)")
    return diff_text


# --- Tools class -------------------------------------------------------------

class Tools:
    """Agent tools scoped to a single working directory."""

    def __init__(self, workdir: Path, permission_mode: str = "ask"):
        self.workdir = workdir.resolve()
        self.permission_mode = permission_mode
        self.undo_stack = []

    def _resolve(self, rel_path: str) -> Path:
        p = (self.workdir / rel_path).resolve()
        if not str(p).startswith(str(self.workdir.resolve())):
            raise ValueError("Path escapes working directory -- refused.")
        return p

    # read_file ----------------------------------------------------------

    def read_file(self, path: str) -> str:
        try:
            p = self._resolve(path)
            if not p.exists():
                console.print(_tool_line("tool.read", "read", f"{path} not found"))
                return f"ERROR: {path} does not exist."
            content = p.read_text(errors="replace")
            lines = content.splitlines()
            size_kb = p.stat().st_size / 1024
            console.print(_tool_line("tool.read", "read", f"{path} ({len(lines)} lines, {size_kb:.1f} KB)"))
            return content[:20000]
        except Exception as e:
            return f"ERROR: {e}"

    # write_file ---------------------------------------------------------

    def write_file(self, path: str, content: str) -> str:
        try:
            p = self._resolve(path)
            old_content = p.read_text(errors="replace") if p.exists() else ""

            diff_renderable = _build_diff_renderable(path, old_content, content)

            console.print()
            console.print(Panel(
                diff_renderable,
                title=_tool_line("tool.write", "write", path),
                border_style="tool.write",
                padding=(0, 1),
            ))

            if Prompt.ask("[tool.write]Apply this write?[/tool.write]", choices=["y", "n"], default="y") != "y":
                return "USER DECLINED the write."

            self.undo_stack.append({
                "type": "write_file",
                "path": path,
                "old_content": old_content,
                "exists_before": p.exists()
            })

            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
            lines = len(content.splitlines())
            console.print(_tool_line("success", "write", f"saved {lines} lines -> {path}"))
            return f"OK: wrote {len(content)} chars to {path}"
        except Exception as e:
            return f"ERROR: {e}"

    # remove_file --------------------------------------------------------

    def remove_file(self, path: str) -> str:
        try:
            p = self._resolve(path)
            if not p.exists():
                return f"ERROR: {path} does not exist."

            old_content = p.read_text(errors="replace")
            
            console.print()
            console.print(Panel(
                Text(f"Target: {path}", style="bold red"),
                title=_tool_line("tool.write", "remove", path),
                border_style="tool.write",
                padding=(0, 1),
            ))

            if Prompt.ask("[tool.write]Apply this removal?[/tool.write]", choices=["y", "n"], default="n") != "y":
                return "USER DECLINED the removal."

            self.undo_stack.append({
                "type": "remove_file",
                "path": path,
                "old_content": old_content,
            })

            p.unlink()
            console.print(_tool_line("success", "remove", f"deleted -> {path}"))
            return f"OK: deleted {path}"
        except Exception as e:
            return f"ERROR: {e}"

    # list_dir -----------------------------------------------------------

    def list_dir(self, path: str = ".") -> str:
        try:
            p = self._resolve(path)
            if not p.exists():
                return f"ERROR: {path} does not exist."
            entries = sorted(os.listdir(p))
            dirs  = [e for e in entries if (p / e).is_dir()]
            files = [e for e in entries if not (p / e).is_dir()]
            console.print(_tool_line("tool.list", "list", f"{path} ({len(dirs)} dirs, {len(files)} files)"))
            return "\n".join(entries) if entries else "(empty)"
        except Exception as e:
            return f"ERROR: {e}"

    # run_shell ----------------------------------------------------------

    def run_shell(self, command: str) -> str:
        console.print()
        console.print(Panel(
            Syntax(command, "bash", theme="monokai", word_wrap=True),
            title=_tool_line("tool.shell", "shell", "command"),
            border_style="tool.shell",
            padding=(0, 1),
        ))
        if Prompt.ask("[tool.shell]Run this command?[/tool.shell]", choices=["y", "n"], default="n") != "y":
            return "USER DECLINED running the command."

        self.undo_stack.append({
            "type": "run_shell",
            "command": command
        })

        try:
            proc = subprocess.Popen(
                command,
                shell=True,
                cwd=self.workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,  # prevent interactive programs from hanging silently
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            output_lines: list[str] = []

            def _output_panel(note: str = "") -> Panel:
                lines = "\n".join(output_lines[-200:]) if output_lines else "(running...)"
                body = Text((note + "\n" + lines) if note else lines, style=META)
                return Panel(
                    body,
                    title=_tool_line("tool.shell", "shell", "stdout/stderr"),
                    border_style="tool.shell",
                    padding=(0, 1),
                )

            with Live(_output_panel(), console=console, refresh_per_second=12, transient=False) as live:
                for line in proc.stdout:  # type: ignore[union-attr]
                    output_lines.append(line.rstrip("\n"))
                    live.update(_output_panel())

                try:
                    rc = proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    output_lines.append("[process timed out after 120s]")
                    rc = proc.wait(timeout=5)

                # Detect likely stdin-hang: non-zero exit, no output at all
                stdin_hint = ""
                if rc != 0 and not output_lines:
                    stdin_hint = (
                        "[hint: no output produced — program may have called input() and got EOFError "
                        "because stdin is closed. Write a pytest test file instead of running interactively.]"
                    )

                status_style = SUCCESS if rc == 0 else ERROR
                final_text = ("\n".join(output_lines[-200:]) if output_lines else "(no output)")
                if stdin_hint:
                    final_text = stdin_hint + "\n" + final_text
                live.update(Panel(
                    Text(final_text, style=META),
                    title=_tool_line("success" if rc == 0 else "error", "shell", f"exit {rc}"),
                    border_style=status_style,
                    padding=(0, 1),
                ))

            out = "\n".join(output_lines)
            result = out[:8000] if out else f"(exit code {rc}, no output)"
            if stdin_hint:
                result = stdin_hint + "\n" + result
            return result
        except Exception as e:
            return f"ERROR: {e}"

    def rewind(self) -> str:
        if not self.undo_stack:
            return "Nothing to rewind."
        
        last = self.undo_stack.pop()
        
        if last["type"] == "write_file":
            path = last["path"]
            old_content = last["old_content"]
            exists_before = last["exists_before"]
            p = self._resolve(path)
            
            if not exists_before:
                p.unlink(missing_ok=True)
                console.print(Text(f"Rewound: deleted new file {path}", style=SUCCESS))
                return f"Rewound: deleted new file {path}"
            else:
                p.write_text(old_content)
                console.print(Text(f"Rewound: restored original content of {path}", style=SUCCESS))
                return f"Rewound: restored original content of {path}"
                
        elif last["type"] == "run_shell":
            command = last["command"]
            console.print(Text(f"Cannot cleanly undo shell command: {command}", style=ERROR))
            return f"Cannot cleanly undo shell command: {command}"
            
        elif last["type"] == "remove_file":
            path = last["path"]
            old_content = last["old_content"]
            p = self._resolve(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(old_content)
            console.print(Text(f"Rewound: restored deleted file {path}", style=SUCCESS))
            return f"Rewound: restored deleted file {path}"
            
        return "Unknown action type in undo stack."

    # dispatcher ---------------------------------------------------------

    def dispatch(self, name: str, args: dict) -> str:
        fn = getattr(self, name, None)
        if fn is None:
            return f"ERROR: unknown tool '{name}'"
        return fn(**args)
