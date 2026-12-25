<p align="center">
  <img src="assets/helminth_logo.png" alt="Helminth Logo" width="128" />
</p>

# Helminth — A Multi-Provider Terminal Coding Agent

Helminth runs in your terminal and lets you code with any LLM provider
(OpenRouter, Anthropic, OpenAI, Gemini, Grok, Mistral, and more).
It gives the model file read/write and shell tools, with full permission control.

---

## Installing on Windows

> **No Python, pip, or git required for this path.**

1. Download **`HelminthSetup.exe`** from the [Releases](../../releases) page.
2. Double-click it and click through the wizard (Welcome → Install Location → Finish).
3. On the **Finish** page, check **"Launch Helminth now"** to open it immediately.
4. Open any new terminal (Command Prompt or PowerShell) and type:

```
helminth
```

That's it. `helminth` is automatically added to your PATH by the installer.

**To uninstall:** Open *Add or Remove Programs*, find **Helminth**, and click
*Uninstall*. You'll be asked whether to also delete saved data
(`~/.helminth/` — API keys, projects, history). This is **unchecked by default**
so a reinstall doesn't wipe your settings.

---

## Supported Providers

| Provider | Get a Key URL |
|---|---|
| **OpenRouter** | https://openrouter.ai/keys |
| **Anthropic** | https://console.anthropic.com/settings/keys |
| **OpenAI** | https://platform.openai.com/api-keys |
| **Google Gemini** | https://aistudio.google.com/app/apikey |
| **xAI (Grok)** | https://console.x.ai |
| **Mistral AI** | https://console.mistral.ai/api-keys/ |
| **Groq** | https://console.groq.com/keys |
| **DeepSeek** | https://platform.deepseek.com/api_keys |
| **Together AI** | https://api.together.xyz/settings/api-keys |
| **Fireworks AI** | https://fireworks.ai/account/api-keys |
| **Cerebras** | https://cloud.cerebras.ai/platform/ |
| **Perplexity** | https://www.perplexity.ai/settings/api |
| **Cohere** | https://dashboard.cohere.com/api-keys |
| **DeepInfra** | https://deepinfra.com/dash/api_keys |
| **Moonshot AI** | https://platform.moonshot.ai/console/api-keys |
| **Custom** | Enter your own base URL (OpenAI-compatible) |

On first run, Helminth will ask for your API key and offer to save it to
`~/.helminth/credentials.json` so you don't re-paste it every time.

---

## In-chat Commands

| Command | What it does |
|---|---|
| `/model` | list models, switch mid-conversation |
| `/dir <path>` | change the working directory |
| `/clear` | wipe conversation history |
| `/exit` | quit |
| `/cost` | show session token usage and estimated cost |
| `/compact` | compact conversation history to save context |
| `/resume` | show and resume recent sessions for this project |
| `/status` | show active project, model, working dir, and permissions |
| `/doctor` | check environment health, permissions, and dependencies |
| `/theme` | interactively switch UI colors (accent, success, error, etc.) |
| `/workflow list` | list available custom workflows |
| `/workflow new` | create a new custom workflow interactively |
| `/workflow edit <name>` | edit a custom workflow in your default editor |
| `/workflow delete <name>` | delete a custom workflow |
| `/<workflow-name>` | run a custom workflow |

---

## Custom Workflows

Helminth supports user-defined workflows written as markdown files with YAML
frontmatter. Three bundled workflows are included:

- `/loop-until-tests-pass`
- `/safe-explore`
- `/quick-fix`

Workflows are saved in `~/.helminth/workflows/` (global) or
`<project_dir>/.helminth/workflows/` (project-local, overrides global).

---

## Building from Source (Developers)

### Quick dev install

```bash
git clone https://github.com/Abhiram301/helminth-code-agent
cd helminth-code-agent
pip install -e .
helminth
```

### Building the Windows installer

**Prerequisites (build machine only):**
- Python 3.11+
- [Inno Setup 6](https://jrsoftware.org/isdl.php) (free, install once)

```powershell
.\build.ps1
```

This will:
1. Install `pyinstaller` + `Pillow` if not present
2. Generate `assets/helminth.ico` if missing
3. Freeze `helminth.exe` with PyInstaller (no Python needed on the end-user machine)
4. Compile `dist\installer\HelminthSetup.exe` with Inno Setup

> **Note:** Inno Setup only needs to be installed on the machine that *builds*
> the installer. End users never need it.

### Running from source

```bash
python -m helminth.cli --dir /path/to/your/project
```

### Customizing

- Add/remove models by editing provider dictionaries in `helminth/config.py`.
- Add new tools by adding a method to the `Tools` class and a matching entry
  in `TOOL_SCHEMAS` in `helminth/tools.py`.
- Use `/permissions` to toggle between `ask` and `auto-approve` modes live.
