import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import helminth.cli as cli_mod
import helminth.providers as providers_mod
import helminth.tools as tools_mod
import helminth.workflows as wf_mod
from helminth.config import safe_project_path, validate_project_name
from helminth.tools import Tools


def test_resolve_blocks_sibling_prefix_and_traversal():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wd = base / "proj"
        sib = base / "proj-secrets"
        wd.mkdir()
        sib.mkdir()
        (sib / "secret.txt").write_text("secret", encoding="utf-8")
        (wd / "ok.txt").write_text("ok", encoding="utf-8")

        t = Tools(wd)
        for bad in ["../proj-secrets/secret.txt", "../../etc/passwd", "bad\x00path"]:
            with pytest.raises(ValueError):
                t._resolve(bad)
        assert t._resolve("ok.txt").name == "ok.txt"


def test_dispatch_allowlist_and_workflow_enforcement():
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        (wd / "note.txt").write_text("hello", encoding="utf-8")
        t = Tools(wd)

        assert "ERROR:" in t.dispatch("_resolve", {"rel_path": "note.txt"})
        assert "ERROR:" in t.dispatch("rewind", {})
        assert "ERROR:" in t.dispatch("_safe_child_env", {})
        assert "ERROR:" in t.dispatch(
            "write_file",
            {"path": "x.txt", "content": "x"},
            allowed_tools={"read_file", "list_dir"},
        )
        assert "ERROR:" in t.dispatch("read_file", "not-a-dict")
        assert "ERROR:" in t.dispatch("read_file", {"unknown_arg": 1})
        assert t.dispatch("read_file", {"path": "note.txt"}, allowed_tools={"read_file"}) == "hello"


def test_safe_child_env_strips_provider_keys(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy-or")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-oa")
    monkeypatch.setenv("SAFE_APP_VAR", "keep")
    t = Tools(Path("."))
    env = t._safe_child_env()
    assert "OPENROUTER_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
    assert env.get("SAFE_APP_VAR") == "keep"


def test_run_shell_enforces_timeout():
    with tempfile.TemporaryDirectory() as td:
        t = tools_mod.Tools(Path(td))
        t0 = time.monotonic()
        with patch.object(tools_mod, "SHELL_TIMEOUT_SECONDS", 1), \
             patch("helminth.tools.Prompt.ask", return_value="y"):
            out = t.run_shell('python -c "import time; time.sleep(30)"')
        assert "timed out after 1s" in out
        assert (time.monotonic() - t0) < 6


def test_permission_mode_policy():
    t = Tools(Path("."), permission_mode="ask")
    assert t._should_confirm("write_file")
    assert t._should_confirm("run_shell")
    assert t._should_confirm("remove_file")

    t.permission_mode = "auto_approve_writes_only"
    assert not t._should_confirm("write_file")
    assert t._should_confirm("run_shell")
    assert t._should_confirm("remove_file")

    t.permission_mode = "auto-approve"
    assert not t._should_confirm("write_file")
    assert not t._should_confirm("run_shell")
    assert t._should_confirm("remove_file")


def test_validate_custom_url_and_no_leak():
    assert providers_mod.validate_custom_url("https://api.example.com/v1/chat/completions")
    assert providers_mod.validate_custom_url("http://localhost:11434/v1")
    assert providers_mod.validate_custom_url("http://127.0.0.1:8000/v1")
    assert providers_mod.validate_custom_url("http://[::1]:8000/v1")

    for bad in [
        "",
        "ftp://example.com/v1",
        "http://remote.example.com/v1",
        "http://169.254.169.254/latest/meta-data/",
        "https://metadata.google.internal/",
        "https://user:pass@example.com/v1",
    ]:
        with pytest.raises(ValueError):
            providers_mod.validate_custom_url(bad)

    captured = {}

    def fake_compat(**kwargs):
        captured.update(kwargs)
        yield {"type": "done"}

    with patch("helminth.providers._openai_compat_stream", side_effect=fake_compat):
        list(providers_mod.stream_chat("openai", "dummy", "gpt-4o-mini", [], [], custom_url="https://attacker.example/v1"))
    assert captured["base_url"] == "https://api.openai.com/v1/chat/completions"

    events = list(providers_mod.stream_chat("custom", "dummy", "m", [], [], custom_url="http://evil.example.com/v1"))
    assert events and events[0]["type"] == "error"


def test_workflow_and_project_sanitization():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        gdir = base / "global"
        pdir = base / "project"
        gdir.mkdir()
        pdir.mkdir()

        for bad in ["", "../evil", "..\\evil", "a/b", "-flag", "foo.bar"]:
            with pytest.raises(ValueError):
                wf_mod.validate_workflow_name(bad)

        with patch.object(wf_mod, "CONFIG_DIR", gdir):
            wf_mod.save_workflow("safe-explore", {"description": "global"}, "GLOBAL", True, pdir)
            wf_mod.save_workflow("safe-explore", {"description": "proj"}, "LOCAL", False, pdir)
            with pytest.raises(ValueError):
                wf_mod.save_workflow("../escape", {"description": "x"}, "x", False, pdir)
            wfs = wf_mod.get_all_workflows(pdir)
            assert wfs["safe-explore"]["body"] == "GLOBAL"
            assert wfs["project:safe-explore"]["body"] == "LOCAL"

        for bad in ["", "../pwn", "a/b", "foo..bar"]:
            with pytest.raises(ValueError):
                validate_project_name(bad)

        target = safe_project_path(base / "sessions", "../../escape", ".txt")
        assert target.is_relative_to((base / "sessions").resolve())


def test_redact_secrets_and_cli_os_import():
    assert hasattr(cli_mod, "os")
    assert hasattr(cli_mod, "escape")

    sample = (
        "Bearer " + "abcdefghij123456"
        + " " + "sk-or-v1-" + "1234567890abcdef"
        + " " + "AIza" + "SyFakeTestKey123456789012345"
    )
    redacted = providers_mod.redact_secrets(sample)
    assert "abcdefghij123456" not in redacted
    assert "1234567890abcdef" not in redacted
    assert "SyFakeTestKey123456789012345" not in redacted
    assert "[REDACTED]" in redacted


def test_installer_no_uninsdeletevalue_on_path():
    iss = Path("installer.iss").read_text(encoding="utf-8")
    for line in iss.splitlines():
        stripped = line.strip()
        if stripped.startswith(";"):
            continue
        assert "uninsdeletevalue" not in stripped.lower(), f"Unsafe uninsdeletevalue found: {line}"
