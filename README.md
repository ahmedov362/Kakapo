
https://github.com/user-attachments/assets/e026e3bc-3f37-40ae-9d30-db7f3f38234c
[English](README.md) · [Русский](README.ru.md)

# Kakapo — AI Agent for the Linux Terminal

![Kakapo banner](docs/kakapo-banner.jpg)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.14+](https://img.shields.io/badge/Python-3.14%2B-blue.svg)](https://www.python.org/)
[![Linux](https://img.shields.io/badge/OS-Linux-lightgrey.svg)](https://www.kernel.org/)

A Python CLI AI agent for working with project files, running approved tools, querying YouTube Analytics, and displaying charts and images in a supported terminal. Choose local **Ollama** or the cloud **Groq API**.

## Screenshots

### Terminal interface

![Kakapo terminal interface](docs/kakapo-cli.png)

### YouTube Analytics example

![YouTube Analytics report in Kakapo](docs/youtube-analytics.png)

## Demo

https://github.com/user-attachments/assets/67167172-ce65-4b2a-8f9a-3b398cc82913


## Features

- **Ollama or Groq:** use a local Ollama model or the Groq cloud API.
- **Terminal chat:** saved chats and slash commands: `/help`, `/new`, `/chats`, `/chat <n>`, and `/del <n>`.
- **Agent tools:** read files, write files only inside `out/`, run shell commands, and request YouTube Analytics. Commands outside the safe allowlist require confirmation; some dangerous commands are blocked.
- **YouTube Analytics:** retrieve channel statistics, top videos, and traffic sources through YouTube Data API v3 and YouTube Analytics API v2. Generate CSV reports and a traffic-source chart.
- **Terminal images:** display PNG, JPG, SVG, WEBP, and other supported formats in compatible terminals such as Kitty or WezTerm.

## Requirements

- Linux and an internet connection for setup and model/API access.
- Python 3.14 or newer; the installer uses `uv` to sync the project environment.
- ImageMagick for image handling. The installer checks for it and attempts to install it with the system package manager if missing.
- `systemd` when installing and starting Ollama through the installer.
- A terminal that supports inline images to display images in the terminal.
- YouTube Analytics requires Google OAuth setup. Depending on your network, access to Google APIs may require a VPN.

## Install and run

```bash
git clone https://github.com/kakapo-agent/Kakapo.git
cd Kakapo
bash install.sh
```

The installer checks or installs ImageMagick and `uv`, asks you to choose Ollama or Groq, syncs dependencies, creates `~/.local/bin/kakapo`, and starts Kakapo.

### Ollama

The installer installs Ollama, enables its `systemd` service, and downloads `qwen3:8b`. This requires `systemd`, an internet connection, and enough disk space for the model.

### Groq

On the first launch, Kakapo prompts for a Groq API key using hidden input. It stores the key in `${XDG_CONFIG_HOME:-~/.config}/kakapo/env` with restrictive file permissions. Never share the key or commit it to Git.

After setup, launch with:

```bash
~/.local/bin/kakapo
```

If `~/.local/bin` is in your `PATH`, you can run `kakapo` directly.

## Providers and current model defaults

| Provider | Model used by the installer/default configuration |
| --- | --- |
| Ollama | `qwen3:8b` (downloaded by the installer) |
| Groq | `qwen/qwen3.8-27b` |

There is no interactive model picker in the current release. `KAKAPO_BACKEND` selects `ollama` or `groq`; `KAKAPO_MODEL` can override the model, and `GROQ_API_KEY` supplies the Groq key when set in the environment.

## Chat commands

| Command | Action |
| --- | --- |
| `/help` | Show help |
| `/new` | Create a chat |
| `/chats` | List saved chats |
| `/chat <n>` | Switch to chat number `n` |
| `/del <n>` | Delete chat number `n` |
| `/exit` or `Ctrl+C` | Exit |

Chat files are stored in `out/.chats/`. Prompt-toolkit input history is stored in `.kakapo_history` in the current working directory.

## YouTube Analytics setup

Kakapo uses the YouTube Data API v3 and YouTube Analytics API v2.

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Create an OAuth 2.0 Client ID for a **Desktop app** and download `client_secret.json`.
4. Put it at `out/client_secret.json` in the project directory.
5. On the first report request, authorize Kakapo in the browser. The OAuth token is saved as `out/token.json`.

Do not publish or commit `client_secret.json` or `token.json`.

Run a report from the project directory:

```bash
uv run python yt_analytics.py 28
```

The period is 1–90 days (28 by default). When data is available, reports are written to `out/`:

- `top_videos.csv` — top videos for the selected period;
- `traffic_sources.csv` — traffic-source data;
- `traffic_sources.png` — chart of traffic sources.

## Safety and local data

- The `write_file` tool only writes inside `out/`.
- The `read_file` tool blocks filenames containing terms such as `secret`, `token`, `password`, `.env`, or `.gitignore`.
- Only a small set of shell commands runs without confirmation. Other commands require confirmation; dangerous commands are blocked. Shell pipelines and redirection are not supported.
- Chat data, reports, and OAuth files are stored locally. Review `.gitignore` and never commit credentials or API keys.

## Troubleshooting

| Issue | Check |
| --- | --- |
| `kakapo: command not found` | Run `~/.local/bin/kakapo` or add `~/.local/bin` to `PATH`. |
| Ollama does not respond | Check that its service is running and `qwen3:8b` is downloaded. |
| Groq returns `401` | Check that the key is valid and has no extra characters. Do not post it publicly. |
| OAuth file is missing | Check for `out/client_secret.json`. |
| YouTube API is unavailable | Check that both APIs are enabled, OAuth is configured, and Google APIs are reachable from your network. |
| Images do not appear | Check ImageMagick and terminal image support. |

## License

Kakapo is licensed under the [GNU Affero General Public License v3.0](LICENSE). The software is provided “as is”, without warranty.
