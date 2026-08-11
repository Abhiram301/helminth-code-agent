"""
smoke_test.py -- exercises every major UI component without a real API call.
Mocks stream_chat to return a fixed sequence of events.
"""
import sys, json, time
from pathlib import Path
from unittest.mock import patch

# Ensure UTF-8 on Windows
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ── Fake event streams ───────────────────────────────────────────────────────

def fake_text_stream(*args, **kwargs):
    tokens = ["Hello from ", "**helminth**!\n\n", "Here is a ", "code block:\n\n",
              "```python\nprint('hello')\n```\n"]
    for t in tokens:
        yield {"type": "token", "text": t}
    yield {"type": "usage", "prompt": 128, "completion": 42}
    yield {"type": "done"}


def fake_tool_stream(*args, **kwargs):
    yield {"type": "tool_call", "id": "tc_001", "name": "read_file",
           "arguments": json.dumps({"path": "README.md"})}
    yield {"type": "usage", "prompt": 64, "completion": 8}
    yield {"type": "done"}


def fake_write_stream(*args, **kwargs):
    yield {"type": "tool_call", "id": "tc_002", "name": "write_file",
           "arguments": json.dumps({"path": "smoke_out.txt",
                                    "content": "line 1\nline 2\nline 3\n"})}
    yield {"type": "usage", "prompt": 80, "completion": 10}
    yield {"type": "done"}


# ── Tests ────────────────────────────────────────────────────────────────────

from helminth.theme import console, LOGO
from helminth.cli import print_banner, print_help, run_turn
from helminth.tools import Tools

WORKDIR = Path("c:/Users/abhir/Projects/helminth")
tools = Tools(WORKDIR)
messages_base = [{"role": "system", "content": "You are helminth."}]

console.rule("[accent]smoke test[/accent]")

# 1. Banner
console.print("\n[meta]1. BANNER[/meta]")
print_banner("smoke", WORKDIR, "openrouter", "anthropic/claude-haiku-4.5")

# 2. Help table
console.print("\n[meta]2. HELP TABLE[/meta]")
print_help()

# 3. Streaming text response
console.print("\n[meta]3. STREAMING TEXT TURN[/meta]")
msgs = messages_base.copy()
msgs.append({"role": "user", "content": "Say hello"})
with patch("helminth.cli.stream_chat", fake_text_stream):
    model, usage, saw_tools = run_turn("openrouter", "fake-key", "fake-model", "fake-model", msgs, tools)
console.print(f"[meta]  -> model={model} usage={usage}[/meta]")

# 4. Tool call: read_file (compact summary)
console.print("\n[meta]4. READ_FILE TOOL CALL[/meta]")
msgs2 = messages_base.copy()
msgs2.append({"role": "user", "content": "Read README.md"})

def fake_read_then_text(*args, **kwargs):
    call_count = getattr(fake_read_then_text, "_count", 0)
    fake_read_then_text._count = call_count + 1
    if call_count == 0:
        yield from fake_tool_stream()
    else:
        yield {"type": "token", "text": "README.md read successfully."}
        yield {"type": "done"}

with patch("helminth.cli.stream_chat", fake_read_then_text):
    try:
        model, usage, saw_tools = run_turn("openrouter", "fake-key", "fake-model", "fake-model", msgs2, tools)
    except Exception as e:
        console.print(f"[meta]  (read turn: {e})[/meta]")

# 5. Tool call: write_file (diff panel + confirm)
console.print("\n[meta]5. WRITE_FILE DIFF PANEL (auto-confirm)[/meta]")
write_count = 0
def fake_write_then_text(*args, **kwargs):
    global write_count
    write_count += 1
    if write_count == 1:
        yield from fake_write_stream()
    else:
        yield {"type": "token", "text": "File written."}
        yield {"type": "done"}

msgs3 = messages_base.copy()
msgs3.append({"role": "user", "content": "Write smoke_out.txt"})
from unittest.mock import patch as _patch
with _patch("helminth.cli.stream_chat", fake_write_then_text), \
     _patch("helminth.tools.Prompt.ask", return_value="y"):
    try:
        model, usage, saw_tools = run_turn("openrouter", "fake-key", "fake-model", "fake-model", msgs3, tools)
    except Exception as e:
        console.print(f"[meta]  (write turn: {e})[/meta]")

# Cleanup
import os
smoke_out = WORKDIR / "smoke_out.txt"
if smoke_out.exists():
    smoke_out.unlink()

console.rule("[success]smoke test complete[/success]")
