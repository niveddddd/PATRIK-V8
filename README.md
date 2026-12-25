## Windows and Flutter update

See [UPGRADE.md](UPGRADE.md) for the current startup, pairing, Google sign-in and security instructions and [development results](DEVELOPMENT_PROGRESS.md) for limitations. The notes below describe the earlier desktop release.

# PATRIK v8 Control Room

Windows 11 laptop assistant, diagnostics dashboard, and local AI.

See [START-HERE.md](START-HERE.md) for desktop launch, upgrade instructions, and the new features.

## Architecture Highlights
- **Hybrid AI Brain** (`core/coordinator.py`, `engines/`): Local offline Ollama (`llama3.2:3b`) + OpenRouter online AI (API key stored in Windows Credential Manager via `keyring`) + automatic offline fallback + 9 specialized agents.
- **4-Level Permission & UAC Admin Helper** (`core/permissions.py`, `modules/admin_helper.py`, `modules/elevated_worker.py`): Strictly validated allowlisted operations (`SFC`, `DISM`, `CHKDSK`, service restarts, restore points, Defender scan). Never exposes unrestricted elevated shell execution.
- **System Doctor** (`modules/system_doctor.py`): Real Windows Event Log, service, PnP driver, disk, battery report, and temp diagnostics with 12-step repair lifecycle and post-repair verification.
- **Voice & Wake Word** (`modules/voice.py`, `modules/wake_word.py`): Faster-Whisper offline STT (English & Malayalam), Windows SAPI TTS with echo prevention, push-to-talk, browser audio upload, and local Whisper keyword activation fallback + custom ONNX OpenWakeWord training support.
- **Wi-Fi Sense & Security Center** (`modules/wifi_sense.py`, `modules/security.py`): Live Wi-Fi signal/channel/band, gateway/internet latency, DNS checks, Defender/Firewall status, USB devices, active connections.
- **Local-only dashboard** (`remote/`, `frontend/`): Authenticated loopback dashboard with password recovery, CSRF checks, and local WebSocket telemetry. Remote access is disabled.
- **Global Emergency Stop**: Accessible on every page, tray menu, and AI command (`"stop all running agent tasks"`).

See `docs/` for the full Architecture Guide, User Manual, Troubleshooting Guide, and Feature Completion Report.
