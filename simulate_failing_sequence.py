from helminth.cli import run_turn
from helminth.tools import Tools
from helminth.theme import console
from pathlib import Path
import unittest.mock

def failing_stream(*args, **kwargs):
    model = kwargs.get("model")
    if "o1-pro" in model:
        yield {"type": "error", "message": "No endpoints found that support tool use", "code": 400, "raw_message": "No endpoints found that support tool use"}
    elif "deep-research" in model:
        yield {"type": "error", "message": "This model only supports Interactions API", "code": 400, "raw_message": "This model only supports Interactions API"}
    else:
        yield {"type": "token", "text": f"Success from {model}!"}
        yield {"type": "done"}

with unittest.mock.patch("helminth.cli.stream_chat", failing_stream):
    tools = Tools(Path("."))
    
    console.print("\n[bold cyan]--- ATTEMPT 1: o1-pro (OpenRouter) ---[/bold cyan]")
    msgs1 = [{"role": "user", "content": "edit doc"}]
    run_turn("openrouter", "key", "openai/o1-pro", "user-selected-model", msgs1, tools)
    
    console.print("\n[bold cyan]--- ATTEMPT 2: deep-research (Gemini) ---[/bold cyan]")
    msgs2 = [{"role": "user", "content": "edit doc"}]
    run_turn("gemini", "key", "deep-research-pro-preview-12-2025", "user-selected-model", msgs2, tools)

    console.print("\n[bold green]Simulation complete! No crashes occurred.[/bold green]")
