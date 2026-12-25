import pytest
from pathlib import Path
from unittest.mock import patch
from helminth.cli import _resolve_tier_model, run_turn
from helminth.tools import Tools

# Mock models that mimic openrouter and gemini payloads
mock_or_models = [
    {"id": "anthropic/claude-haiku", "tool_use": True, "standard_chat": True},
    {"id": "openai/o1-pro", "tool_use": False, "standard_chat": True},
    {"id": "anthropic/claude-sonnet", "tool_use": True, "standard_chat": True},
]

mock_gemini_models = [
    {"id": "gemini-2.0-flash", "tool_use": True, "standard_chat": True},
    {"id": "deep-research-pro-preview-12-2025", "tool_use": True, "standard_chat": False},
    {"id": "gemini-2.5-pro", "tool_use": True, "standard_chat": True},
]

@patch("helminth.config._load_model_options")
def test_resolve_tier_model_filters_capabilities(mock_load):
    # Test openrouter filters out o1-pro
    mock_load.return_value = (mock_or_models, "mock")
    model, success = _resolve_tier_model("openrouter", "key", "", "high", "default")
    assert success is True
    # o1-pro should be skipped, so it should pick sonnet (the last valid one since OR sorts by price usually, but our mock order is linear)
    assert model == "anthropic/claude-sonnet"

    # Test gemini filters out deep-research
    mock_load.return_value = (mock_gemini_models, "mock")
    model, success = _resolve_tier_model("gemini", "key", "", "high", "default")
    assert success is True
    assert model == "gemini-2.5-pro"

@patch("helminth.cli.stream_chat")
@patch("helminth.cli.console.print")
def test_run_turn_fallback_on_error(mock_print, mock_stream):
    # Simulate a provider error on the active model, then success on fallback
    
    def stream_generator(*args, **kwargs):
        model = kwargs.get("model")
        if model == "failing-model":
            yield {"type": "error", "message": "Simulated error", "raw_message": "Error"}
        else:
            yield {"type": "token", "text": "Success on backup!"}
            
    mock_stream.side_effect = stream_generator
    
    messages = []
    tools = Tools(Path("."))
    
    active, usage, saw_tools = run_turn(
        provider="openrouter",
        api_key="key",
        model="failing-model",
        backup_model="backup-model",
        messages=messages,
        tools=tools
    )
    
    # Active model should be reassigned to backup model and finish successfully
    assert active == "backup-model"
    assert len(messages) == 1
    assert messages[0]["role"] == "assistant"
    assert messages[0]["content"] == "Success on backup!"


@patch("helminth.config._load_model_options")
def test_free_openrouter_model_never_routes_to_paid(mock_load):
    mock_load.return_value = ([
        {"id": "google/gemma-4-26b-a4b-it:free", "free": True, "tool_use": True, "standard_chat": True},
        {"id": "nvidia/nemotron-3-super-120b-a12b:free", "free": True, "tool_use": True, "standard_chat": True},
        {"id": "openai/gpt-5.4-pro", "free": False, "tool_use": True, "standard_chat": True},
    ], "mock")

    model, ok = _resolve_tier_model("openrouter", "key", "", "high", "google/gemma-4-26b-a4b-it:free")
    assert ok is True
    assert model == "nvidia/nemotron-3-super-120b-a12b:free"
    assert "gpt-5.4-pro" not in model


def test_402_error_panel_uses_actual_provider():
    from helminth.cli import _structured_error_panel

    mistral_panel = _structured_error_panel({"code": 402, "message": "Payment required"}, "codestral-2508", provider="mistral")
    assert "Mistral AI" in mistral_panel.renderable.plain
    assert "openrouter.ai" not in mistral_panel.renderable.plain

    or_panel = _structured_error_panel({"code": 402, "message": "Payment required"}, "m", provider="openrouter")
    assert "openrouter.ai/credits" in or_panel.renderable.plain


def test_no_model_overwrite_and_backup_model_reset():
    from pathlib import Path
    src = Path("helminth/cli.py").read_text(encoding="utf-8")
    assert "model = active_model" not in src
    assert "backup_model = new_model" in src
    assert "backup_model = cfg.get(\"backup_model\", model)" in src
