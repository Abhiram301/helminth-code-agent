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
