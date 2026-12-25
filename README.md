<p align="center">
  <img src="assets/helminth_logo.png" alt="Helminth Logo" width="128" />
</p>

# Helminth — Multi-Provider Terminal Coding Agent

> **AI-Built Project:** This codebase (including the source code, tests, security hardening, and logo) was written with AI assistance. Review it carefully before using it on important projects, and treat it as an experimental personal tool rather than audited production software.

Helminth is a terminal coding agent built with Python, `rich`, `prompt_toolkit`, and `questionary`. It connects to LLM providers (OpenRouter, Anthropic, OpenAI, and other OpenAI-compatible endpoints) and gives the model sandboxed file read/write/list/remove and shell tools with confirmation prompts.

---

## Status & What Has Been Done So Far

- **Security hardening:**
  - Fixed path traversal bypasses in `Tools._resolve()` using `Path.is_relative_to()` (blocks sibling-prefix escapes, junctions, drive-relative paths, Windows Alternate Data Streams, trailing dots/spaces, and reserved device names).
  - Replaced `getattr` tool dispatch with an explicit allowlist and enforced workflow `tools` restrictions at execution time.
  - Blocked direct writes/removals inside `.git/` and `.helminth/workflows/`, and added a default-deny confirmation prompt before `read_file()` reads sensitive files (`.env*`, SSH keys, `*.pem`, `*.key`, `credentials.json`, `.netrc`).
  - Fixed `run_shell()` timeout (background stdout reader + Windows process-tree termination), capped stdout buffer size, and stripped LLM provider and common cloud/VCS secret env vars from shell child processes.
  - Validated `custom_url` (HTTPS required for remote hosts, HTTP allowed only for loopback, blocks CRLF/whitespace, embedded credentials, link-local/IPv6-mapped IPs, and cloud metadata hosts), disabled cross-origin HTTP redirects (`allow_redirects=False`), and cleared `custom_url` when switching to built-in providers.
  - Prevented untrusted project-local workflows from shadowing global/bundled workflows (collisions are namespaced as `project:<name>`), ignoring their `permission_mode` and arbitrary non-tier `model_tier` overrides, clamping `max_iterations` (`1..50`), and rejecting oversized (`>100 KB`) or YAML-alias workflows.
  - Added secret redaction for logs/errors, bounded `debug.log` (`5 MB`), stripped query strings from model cache URLs, and applied restrictive Windows NTFS ACLs (`icacls`, current user only) / POSIX `0600`/`0700` to config, credentials, projects, sessions, history, model cache, and debug logs.
- **Runtime & installer fixes:**
  - Added missing `PyYAML>=6.0` dependency to `pyproject.toml` (clean venv installs work now).
  - Added missing `import os` in `helminth/cli.py`, escaped untrusted text in Rich markup, and guarded malformed tool calls / non-dict JSON config files / `NaN`/`inf` pricing.
  - Fixed `/model` and `/project` switches to keep `backup_model` in sync, prevented free OpenRouter models from routing to paid models during `effort_tier: high`, stopped overwriting `model` with temporary/failed fallback models, and fixed HTTP `402` error messages to name the actual provider instead of hardcoding OpenRouter.
  - Fixed `installer.iss` to remove `uninsdeletevalue` from `HKCU\Environment\Path`, remove only exact case-insensitive `;`-delimited entries on uninstall, preserve `REG_EXPAND_SZ`, and guard `USERPROFILE <> ''` before uninstall cleanup.
  - Added a warning when launching inside `C:\Windows` (e.g., `System32` from an Administrator shell).
- **Packaging & branding:**
  - Generated custom logo assets (`assets/helminth_logo.png` and 7-size `assets/helminth.ico`).
  - Rebuilt standalone `dist\helminth.exe` (`~16.4 MB`) from a clean venv and compiled `dist\installer\HelminthSetup.exe` (`~18.2 MB`) with Inno Setup `6.7.3`.

---

## What Was Tested vs. Not Tested

### Tested
- **Automated unit & security tests (`23/23` passing)** via `pytest` (`test_security.py`, `test_tier_routing.py`): path/junction/Windows edge cases, protected writes, `.env` decline, dispatch allowlist & workflow enforcement, child env stripping, shell timeout, `permission_mode`, URL/IP/redirect validation, secret redaction, YAML alias/size limits, malformed inputs, `installer.iss` `PATH` checks, free-model routing safeguard, and provider-specific 402 panel.
- **Clean virtual environment install:** `pip install -e .` and `helminth --version`.
- **Mocked functional checks:** `smoke_test.py`, OpenAI-compat & Anthropic SSE streaming parsers, `Tools` lifecycle (`write`/`read`/`list`/`remove`/`rewind`/`run_shell`), config/workflow lifecycle, and core slash commands.
- **Standalone EXE (`dist\helminth.exe`):** `--version`, `--help`, invalid `--provider`, invalid `--dir` (missing and file), bundled workflow extraction in an isolated temp `USERPROFILE`, owner-only ACL on history file, and embedded PE icon.
- **Installer build:** `installer.iss` compiled cleanly with Inno Setup `6.7.3` (no errors) and embedded icon verified.

### Not Tested (and why)
- **Most LLM providers live:** Provider configs exist in `helminth/config.py`, but Gemini, xAI, Groq, DeepSeek, Together, Fireworks, Cerebras, Perplexity, Cohere, DeepInfra, Moonshot, and Custom endpoints have **not** been tested live with real API keys. Only mocked tests were run for most flows; quick live checks on Mistral and OpenRouter returned HTTP `402` (credits/routing).
- **Full `HelminthSetup.exe` install/uninstall run:** The installer was compiled cleanly, but not executed end-to-end on this dev machine to avoid modifying its real Start Menu shortcuts and `HKCU\Environment\Path`.
- **Linux and macOS:** Built and tested on **Windows 11 only**. POSIX permissions and non-Windows terminal behavior have not been verified.
- **Windows OS symlinks:** Skipped in tests because creating symlinks requires Developer Mode or Administrator privileges (Windows directory junctions *were* tested and blocked).
- **Interactive PTY UI flows:** Arrow-key sliders (`/effort`, `/context`), `/model` picker, and `/resume` were not driven inside an automated PTY; piping stdin non-interactively on Windows raises `NoConsoleScreenBufferError` from `prompt_toolkit`.
- **Live funded chat after the latest routing fix:** Unit tests and CLI checks passed, but a live paid/free chat turn was not re-run after rebuilding the exe.
- **Code signing & SmartScreen/AV:** Binaries are unsigned (`codesign_identity=None`), so Windows SmartScreen or antivirus software may warn when launching them.

---

## Known Limitations

- API keys (`~/.helminth/credentials.json`), command history, and session logs are stored in **plaintext** (restricted via Windows NTFS ACLs / POSIX `0600`, not encrypted with OS keyring or Windows DPAPI yet).
- Dependencies in `requirements.txt` and `pyproject.toml` use lower-bound versions (`>=`) rather than a hash-pinned lockfile.
- GitHub Releases have not been published yet; `dist\` is gitignored and built locally.

---

## Providers Configured

Keys are configured on first run (saved to `~/.helminth/credentials.json`) or via environment variables:

- OpenRouter (`OPENROUTER_API_KEY`)
- Anthropic (`ANTHROPIC_API_KEY`)
- OpenAI (`OPENAI_API_KEY`)
- Google Gemini (`GEMINI_API_KEY`)
- xAI / Grok (`XAI_API_KEY`)
- Mistral AI (`MISTRAL_API_KEY`)
- Groq (`GROQ_API_KEY`)
- DeepSeek (`DEEPSEEK_API_KEY`)
- Together AI (`TOGETHER_API_KEY`)
- Fireworks AI (`FIREWORKS_API_KEY`)
- Cerebras (`CEREBRAS_API_KEY`)
- Perplexity (`PERPLEXITY_API_KEY`)
- Cohere (`COHERE_API_KEY`)
- DeepInfra (`DEEPINFRA_API_KEY`)
- Moonshot AI (`MOONSHOT_API_KEY`)
- Custom OpenAI-compatible endpoint (`CUSTOM_API_KEY`, HTTPS required for remote hosts; HTTP allowed for `localhost`/`127.0.0.1`/`::1`)

---

## Main Slash Commands

| Command | Description |
|---|---|
| `/model` | Switch provider and model |
| `/models refresh` | Refetch the live model list |
| `/project`, `/project <name>`, `/project new` | Manage saved projects |
| `/dir`, `/dir <path>` | Show or change the working directory |
| `/permissions` | Toggle `ask` vs `auto-approve` (file removal always prompts) |
| `/effort` | Configure effort/routing tier (`medium` keeps your exact selected model) |
| `/context` | Compact conversation history (replaces deprecated `/compact`) |
| `/cost` | Show session token usage and estimated cost |
| `/resume` | Resume a saved session for the current project |
| `/rewind` | Undo the last file write/remove and drop the last turn |
| `/status`, `/doctor`, `/providers` | Inspect session status, dependencies, and provider keys |
| `/theme` | Switch built-in color theme |
| `/workflow list \| new \| edit \| delete` | Manage custom workflows |
| `/<workflow-name>` | Run a workflow (`safe-explore`, `quick-fix`, `loop-until-tests-pass`, or custom) |
| `/clear`, `/help`, `/exit` | Clear history, show commands, or quit |

---

## Running & Building from Source

```bash
git clone https://github.com/Abhiram301/helminth-code-agent
cd helminth-code-agent
pip install -e .
helminth
```

Run tests:

```bash
python -m pytest test_tier_routing.py test_security.py -v
```

Build the Windows executable & installer (Windows only, requires Python 3.11+ and [Inno Setup 6](https://jrsoftware.org/isdl.php)):

- Recommended for a smaller exe: run `python -m PyInstaller helminth.spec --clean --noconfirm` inside a clean venv (only project deps + `pyinstaller` + `Pillow`), then compile the installer with `ISCC.exe installer.iss`.
- Or run `.\build.ps1` directly (note: if run from a global Python with extra dev packages installed, `dist\helminth.exe` will be larger).

On uninstall, the Windows installer asks whether to remove `%USERPROFILE%\.helminth\` (defaults to **No** so reinstalls keep your settings).
