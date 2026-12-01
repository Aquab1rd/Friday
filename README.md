# Friday

**A local-first Windows AI assistant with voice, a desktop control centre, and optional PC automation.**

Friday is a personal assistant project built on the Silky local voice-assistant codebase. This repository is a clean starter/base version: it contains the application source and setup scripts, not model weights, private runtime data, or API/service credentials.

> **Status:** personal project / experimental. Expect setup work and hardware-dependent performance. The desktop app is a control centre; the inference engine and models run separately through [llama-swap-kit](https://github.com/chaoticrs/llama-swap-kit).

## What is included

- Windows desktop app (`desktop_app.py`) with a neural-network visual, chat, monitoring, tasks, logs, and configuration-file access.
- Voice assistant backend (`agentd/`) with wake phrase, speech recognition/synthesis integration, streaming replies, and tool execution.
- Small always-on-top voice/status overlay.
- Optional file search, reminders, local memory, screen awareness, custom tasks, and remote interface.
- PowerShell setup and build scripts.
- Friday application icon (`friday.ico`).

## What is intentionally not included

- Model weights, inference binaries, and downloaded engine assets.
- Your personal `config.toml`, memories, reminders, task definitions, indexes, Spotify tokens, or remote-access token.
- Python virtual environments, caches, build outputs, or the previous machine's Git history.

This keeps the GitHub repository small and prevents personal data or credentials from being published. Runtime files are created locally.

## Requirements

- Windows 10/11, PowerShell 5.1 or later.
- Python environment managed with `uv` (the llama-swap-kit setup can provide `uv`).
- A microphone and speakers/headphones for voice use.
- [llama-swap-kit](https://github.com/chaoticrs/llama-swap-kit) installed beside the Friday folder, plus compatible LLM, STT, and TTS models configured in the kit.
- Optional NVIDIA GPU. CPU-only operation may be slower; model choice must fit available RAM/VRAM.

## Setup

### 1. Clone the inference kit

Open PowerShell in the folder where you want both projects:

```powershell
git clone https://github.com/chaoticrs/llama-swap-kit
```

Set up the kit using its own current instructions. Model names and role configuration are managed by the kit, not bundled here.

### 2. Clone Friday

```powershell
git clone https://github.com/Aquab1rd/Friday.git
cd Friday
```

This is the public Friday repository.

### 3. Create local configuration and Python environment

```powershell
Copy-Item .\config.example.toml .\config.toml
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Review `config.toml` before starting. In particular, check `[kit] folder` and `[kit] url` so they point to your llama-swap-kit instance. The example defaults to `../llama-swap-kit` and `http://127.0.0.1:8080`.

Optional additional models/features:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup-kit.ps1
```

### 4. Run the assistant

```powershell
.
un.ps1 --doctor
.
un.ps1
```

The wake phrase is configurable in `config.toml` under `[wake]`. The backend can also be run in text mode for testing:

```powershell
.
un.ps1 --text "what time is it" --mute
```

### 5. Build the Friday desktop app

After `setup.ps1` has created `.venv` and `config.toml` exists:

```powershell
.\build_friday.ps1
```

The script installs the desktop dependencies, builds `dist\Friday.exe`, and creates a Start Menu shortcut with the Friday icon. Search for **Friday** in the Start menu; right-click it to pin it to the taskbar.

The EXE is a front-end, not a self-contained AI bundle. Keep the Friday project folder, `.venv`, `config.toml`, and llama-swap-kit installation in place because the app launches the local backend and reads files from that folder.

## Configuration and privacy

- `config.example.toml` is a template. Copy it to `config.toml`; local config is ignored by Git.
- Remote access is disabled by default in the starter config. Enable it only after reviewing `agentd/remote.py` and the `[remote]` settings. Expose it only through a private network such as Tailscale; do not port-forward it to the public internet.
- The assistant can operate files, applications, and PowerShell. Keep `tools.policy = "confirm"` unless you understand the consequences of changing it.
- Never commit `data/`, model files, tokens, credentials, or personal documents.

## Project layout

```text
Friday/
├── agentd/              # assistant backend, voice, tools, overlay
├── data/                # local runtime data (empty starter files only)
├── docs/                # project documentation/assets
├── desktop_app.py       # PySide6 desktop control centre
├── desktop_run.ps1      # desktop launcher
├── build_friday.ps1     # Windows EXE + Start Menu shortcut
├── config.example.toml  # safe starter configuration
├── setup.ps1            # Python environment + basic speech models
├── setup-kit.ps1        # optional kit model setup
├── run.ps1              # command-line/backend launcher
└── friday.ico           # application icon
```

## Development

Run the backend contract tests:

```powershell
.venv\Scripts\python.exe -m tests.test_contracts
```

Please do not include local runtime state or downloaded model assets in pull requests.

## Credits and licensing

Friday's backend is derived from the **Silky** project. The upstream project and its MIT license attribution are retained in this repository. See [LICENSE](LICENSE) and the upstream [Silky repository](https://github.com/chaoticrs/silky). Friday also relies on separately licensed projects and model assets; consult their respective licenses before redistributing them. Model weights are not included here.
