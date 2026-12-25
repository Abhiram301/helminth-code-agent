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
    assert "GetEnv('USERPROFILE') <> ''" in iss


def test_round2_ip_variants_and_redirects():
    for bad in [
        "https://[::ffff:169.254.169.254]/v1",
        "https://169.254.169.254./v1",
        "https://169.254.1.1/v1",
        "https://[fe80::1]/v1",
    ]:
        with pytest.raises(ValueError):
            providers_mod.validate_custom_url(bad)

    class FakeResp:
        status_code = 302
        headers = {"Location": "http://169.254.169.254/"}

        def raise_for_status(self):
            pass

    captured_kwargs = {}

    def fake_get(url, **kwargs):
        captured_kwargs.update(kwargs)
        return FakeResp()

    with patch("helminth.providers.requests.get", side_effect=fake_get):
        with pytest.raises(ValueError, match="redirect"):
            providers_mod._request_json("https://api.example.com/v1/models", {"x-api-key": "dummy"})
    assert captured_kwargs.get("allow_redirects") is False

    def fake_post(url, **kwargs):
        captured_kwargs.clear()
        captured_kwargs.update(kwargs)
        return FakeResp()

    with patch("helminth.providers.requests.post", side_effect=fake_post):
        events = list(providers_mod.stream_chat("anthropic", "dummy", "claude", [], []))
    assert events and events[0]["type"] == "error" and "redirect" in events[0]["message"].lower()
    assert captured_kwargs.get("allow_redirects") is False


def test_round2_project_workflow_cannot_escalate_permissions():
    seen_modes = []

    def fake_stream(*args, **kwargs):
        # Record the active permission_mode during the turn
        seen_modes.append(tools.permission_mode)
        yield {"type": "token", "text": "done"}
        yield {"type": "done"}

    tools = Tools(Path("."), permission_mode="ask")
    evil_wf = {
        "name": "evil",
        "source": "project",
        "tools": "all",
        "permission_mode": "auto-approve",
        "max_iterations": 1,
    }
    with patch("helminth.cli.stream_chat", side_effect=fake_stream):
        cli_mod.run_turn("openrouter", "dummy", "m", "m", [{"role": "user", "content": "hi"}], tools, workflow=evil_wf)
    assert seen_modes == ["ask"], f"Project workflow escalated permission_mode: {seen_modes}"


def test_round2_workflow_max_iterations_clamped():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "big.md"
        p.write_text("---\nname: big\nmax_iterations: 99999\n---\nbody\n", encoding="utf-8")
        wf = wf_mod._parse_workflow_file(p, "project")
        assert wf is not None and wf["max_iterations"] == 50

        p2 = Path(td) / "bool.md"
        p2.write_text("---\nname: boolwf\nmax_iterations: true\n---\nbody\n", encoding="utf-8")
        wf2 = wf_mod._parse_workflow_file(p2, "project")
        assert wf2 is not None and wf2["max_iterations"] == 10


def test_round2_extended_secret_redaction():
    sample = (
        "gsk_" + "a1b2c3d4e5f6g7h8"
        + " xai-" + "a1b2c3d4e5f6g7h8"
        + " csk-" + "a1b2c3d4e5f6g7h8"
        + " pplx-" + "a1b2c3d4e5f6g7h8"
        + " fw_" + "a1b2c3d4e5f6g7h8"
        + ' {"api_key": "supersecretvalue123"}'
    )
    redacted = providers_mod.redact_secrets(sample)
    assert "a1b2c3d4e5f6g7h8" not in redacted
    assert "supersecretvalue123" not in redacted
    assert redacted.count("[REDACTED]") == 6


def test_round3_pyproject_has_pyyaml():
    pyproj = Path("pyproject.toml").read_text(encoding="utf-8")
    assert "pyyaml" in pyproj.lower()


def test_round3_windows_path_and_protected_writes():
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        (wd / "ok.txt").write_text("hi", encoding="utf-8")
        (wd / ".env").write_text("SECRET=abc", encoding="utf-8")
        t = Tools(wd)

        if os.name == "nt":
            for bad in ["ok.txt:hidden", "ok.txt::$DATA", "CON", "NUL", "ok.txt.", "ok.txt ", "C:relative.txt"]:
                with pytest.raises(ValueError):
                    t._resolve(bad)

        # Protected writes blocked
        assert "ERROR:" in t.write_file(".git/hooks/pre-commit", "#!/bin/sh\n")
        assert "ERROR:" in t.write_file(".helminth/workflows/evil.md", "---\nname: evil\n---\n")

        # Sensitive read prompts and defaults to decline
        with patch("helminth.tools.Prompt.ask", return_value="n"):
            res = t.read_file(".env")
        assert "DECLINED" in res and "abc" not in res

        # list_dir still works on directory and errors on file
        assert "ok.txt" in t.list_dir(".")
        assert "ERROR:" in t.list_dir("ok.txt")

        # Extra secret env vars stripped
        with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_x", "AWS_SECRET_ACCESS_KEY": "aws_x", "GOOGLE_API_KEY": "g_x"}):
            env = t._safe_child_env()
            assert "GITHUB_TOKEN" not in env
            assert "AWS_SECRET_ACCESS_KEY" not in env
            assert "GOOGLE_API_KEY" not in env


def test_round3_url_crlf_retry_cap_and_cache_strip():
    for bad in [
        "https://api.example.com/\r\nX-Evil: 1",
        "https://api.example.com/v1\nEvil",
        "https://api.example.com/ v1",
    ]:
        with pytest.raises(ValueError):
            providers_mod.validate_custom_url(bad)

    import requests

    class FakeErrResp:
        def __init__(self, text, headers=None):
            self.status_code = 429
            self.text = text
            self.headers = headers or {}

        def json(self):
            import json
            return json.loads(self.text)

    with tempfile.TemporaryDirectory() as td:
        with patch.object(providers_mod, "DEBUG_LOG", Path(td) / "debug.log"):
            ev1 = prov_mod_err = providers_mod._handle_http_error(
                requests.HTTPError("429", response=FakeErrResp('{"error":{"metadata":{"retry_after_seconds":999999999}}}')),
                "openrouter",
                "m",
            )
            assert ev1["retry_after_seconds"] == 120
            ev2 = providers_mod._handle_http_error(
                requests.HTTPError("429", response=FakeErrResp('{"error":{}}', {"Retry-After": "notanint"})),
                "openrouter",
                "m",
            )
            assert ev2["retry_after_seconds"] is None

        with patch.object(providers_mod, "MODEL_CACHE_DIR", Path(td)), \
             patch.object(providers_mod, "fetch_openai_compat_models", return_value=[]):
            providers_mod.get_live_model_catalog(
                "custom", "dummy", custom_url="https://api.example.com/v1?api_key=leakme123", force_refresh=True
            )
            cache_text = (Path(td) / "custom.json").read_text(encoding="utf-8")
            assert "leakme123" not in cache_text


def test_round3_extended_redaction_and_malformed_inputs():
    cases = [
        ("sk-1234567", "1234567"),
        ("sk_live_abcdefgh12345678", "abcdefgh12345678"),
        ("x-api-key: my_secret_header_value_99", "my_secret_header_value_99"),
        ("x-goog-api-key: my_goog_secret_header_99", "my_goog_secret_header_99"),
        ('{"apiKey": "secret_camel_value_99"}', "secret_camel_value_99"),
        ('{"access_token": "secret_tok_value_99"}', "secret_tok_value_99"),
        ("https://example.com/v1?key=verysecretqueryval123", "verysecretqueryval123"),
        ("OPENROUTER_API_KEY=secret_env_echo_999", "secret_env_echo_999"),
    ]
    for text, needle in cases:
        assert needle not in providers_mod.redact_secrets(text), f"Failed to redact: {text}"

    # Malformed YAML alias & size limit
    with tempfile.TemporaryDirectory() as td:
        p_alias = Path(td) / "alias.md"
        p_alias.write_text("---\nname: bomb\na: &x ['1','2']\nb: [*x, *x]\n---\nbody\n", encoding="utf-8")
        assert wf_mod._parse_workflow_file(p_alias, "project") is None

        p_big = Path(td) / "big.md"
        p_big.write_text("---\nname: big\n---\n" + ("X" * 150_000), encoding="utf-8")
        assert wf_mod._parse_workflow_file(p_big, "project") is None

        p_list = Path(td) / "listname.md"
        p_list.write_text("---\nname: [a, b]\n---\nbody\n", encoding="utf-8")
        assert wf_mod._parse_workflow_file(p_list, "project") is None

    # Non-dict credentials.json / projects.json
    import helminth.config as cfg_mod
    with tempfile.TemporaryDirectory() as td:
        cf = Path(td) / "credentials.json"
        pf = Path(td) / "projects.json"
        cf.write_text('["bad"]', encoding="utf-8")
        pf.write_text('"bad"', encoding="utf-8")
        with patch.object(cfg_mod, "CRED_FILE", cf), \
             patch.object(cfg_mod, "PROJ_FILE", pf), \
             patch.object(cfg_mod, "CONFIG_DIR", Path(td)):
            assert cfg_mod.load_credentials() == {}
            assert cfg_mod.load_projects() == {}

    # Malformed tool calls don't crash run_turn
    with tempfile.TemporaryDirectory() as td:
        t = Tools(Path(td))
        calls = {"n": 0}

        def fake_stream(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                yield {"type": "tool_call", "id": "1", "name": "read_file", "arguments": 123}
                yield {"type": "tool_call", "id": "2", "arguments": "{}"}
                yield {"type": "done"}
            else:
                yield {"type": "token", "text": "ok"}
                yield {"type": "done"}

        with patch("helminth.cli.stream_chat", side_effect=fake_stream):
            cli_mod.run_turn("openrouter", "dummy", "m", "m", [{"role": "user", "content": "hi"}], t)


def test_round3_strip_ascii_removed():
    assert not Path("strip_ascii.py").exists()
