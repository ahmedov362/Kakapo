[English](README.md) · [Русский](README.ru.md)

# Kakapo — AI Agent for the Linux Terminal

![Kakapo banner](docs/kakapo-banner.jpg)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.14+](https://img.shields.io/badge/Python-3.14%2B-blue.svg)](https://www.python.org/)
[![Linux](https://img.shields.io/badge/OS-Linux-lightgrey.svg)](https://www.kernel.org/)

Kakapo is an open-source AI agent for the Linux terminal. Chat with local models through Ollama or LM Studio, or connect Groq, OpenRouter, or another OpenAI-compatible endpoint. Use Kakapo to read project files, run approved commands, and generate YouTube Analytics reports from the command line.

## In honour of the kākāpō

This project is named in honour of the **kākāpō**, a nocturnal, flightless parrot found only in New Zealand. It is the world's heaviest parrot species and is critically endangered.

- **325 birds** in the official count published on **1 September 2026**; source checked on 25 December 2026.
- The recovery programme began in **1995 with just 51 birds**. In 2026, **90 chicks** joined the official population.
- Predators, disease and low hatching success still threaten the species. Protected habitats and conservation work are essential to its survival.

[Population update — Department of Conservation](https://www.doc.govt.nz/news/media-releases/2026-media-releases/kakapo-population-reaches-new-milestone/) · [About the bird](https://www.doc.govt.nz/kakapo/) · [Kākāpō Recovery](https://www.doc.govt.nz/our-work/kakapo-recovery/)

## Screenshots

### Terminal interface

![Kakapo terminal interface](docs/kakapo-cli.png)

### YouTube Analytics

![YouTube charts in the terminal](docs/youtube-analytics.png)

### Period comparison

![Period comparison report](docs/period-comparison.png)

Use `./install.sh --no-run` to install without opening the chat. Running the installer again preserves the saved provider and key. `uv sync --locked` can download Python 3.14. Use `kakapo --version` to check the version. Alt+Enter inserts a newline. Reports with the same name replace the previous CSV and PNG. Run `python sessions_update.py status` to view local session status.

Ollama responses use a 600-second timeout by default. Set `KAKAPO_OLLAMA_TIMEOUT` in seconds for slower local models.

Each launch starts a new chat. Open saved conversations explicitly with `/chat <number>` or `/chats`. Remote API URLs require HTTPS; HTTP is supported only for localhost and loopback IPs.

Title searches consume YouTube Data API quota. A video link or ID skips the search request. Transient API failures are retried up to twice with backoff.

Set `KAKAPO_MAX_TOKENS` to configure the maximum response length for OpenAI-compatible providers, including Groq. The default is 4096 tokens.

When video search returns several matches, reply with a number to resume the original report. The two most recently selected videos are stored per chat in `out/.sessions/videos/` for follow-up questions.

## Features

- **Model providers:** Ollama, LM Studio, Groq, OpenRouter, and other OpenAI-compatible endpoints.
- **Terminal chat:** saved chats and slash commands: `/help`, `/new`, `/chats`, `/chat <n>`, and `/del <n>`.
- **Agent tools:** read files, write files only inside `out/`, run shell commands, and request YouTube Analytics. Commands outside the safe allowlist require confirmation; some dangerous commands are blocked.
- **YouTube Analytics:** retrieve channel statistics, top videos, and traffic sources through YouTube Data API v3 and YouTube Analytics API v2. Generate CSV reports and a traffic-source chart.
- **Terminal images:** display PNG, JPG, SVG, WEBP, and other supported formats in terminals detected as supporting native graphics. Otherwise Kakapo reports the file path.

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

Install `uv` first using your package manager or a verified distribution. The installer checks or installs ImageMagick, asks you to choose Ollama or Groq, syncs the locked dependencies, creates `~/.local/bin/kakapo`, and starts Kakapo. It does not download and execute installer scripts.

### Ollama

Install Ollama separately first. The installer enables its `systemd` service and downloads `qwen3:8b`. This requires `systemd`, an internet connection, and enough disk space for the model.

### Groq

On the first launch, Kakapo prompts for a Groq API key using hidden input. It stores the key in `${XDG_CONFIG_HOME:-~/.config}/kakapo/env` with restrictive file permissions. Never share the key or commit it to Git.

After setup, launch with:

```bash
~/.local/bin/kakapo
```

If `~/.local/bin` is in your `PATH`, you can run `kakapo` directly.

### Manual launch

With ImageMagick and `uv` available, run `uv sync --locked` followed by `uv run --locked python main.py` from the project directory. On a fresh configuration, Kakapo opens the provider setup menu. For Ollama without systemd, start `ollama serve` and run `ollama pull qwen3:8b` separately before launching Kakapo.

## Providers and current model defaults

| Provider | Model used by the installer/default configuration |
| --- | --- |
| Ollama | `qwen3:8b` (downloaded by the installer) |
| Groq | `qwen/qwen3.8-27b` |

OpenAI-compatible endpoints are supported through the `lmstudio`, `ollama-openai`, `groq`, and `openrouter` presets, or the generic `openai` backend. For LM Studio, set `KAKAPO_BACKEND=lmstudio` and `KAKAPO_MODEL` to the loaded model name. Ollama's compatible endpoint uses `KAKAPO_BACKEND=ollama-openai` and typically `KAKAPO_MODEL=qwen3:8b`. OpenRouter uses `KAKAPO_BACKEND=openrouter`, `KAKAPO_MODEL` set to a model identifier, and `KAKAPO_API_KEY` (prompted on first launch if absent). Groq remains compatible with the legacy `GROQ_API_KEY` variable.

For another OpenAI-compatible service, configure `KAKAPO_BACKEND=openai`, `KAKAPO_BASE_URL=https://.../v1`, `KAKAPO_MODEL=...`, and, if required, `KAKAPO_API_KEY=...`. Local endpoints that do not require authentication can omit the key. These settings must be available to the process; keys entered interactively are stored in the restricted-permission config file.

## Chat commands

| Command | Action |
| --- | --- |
| `/` or `/help` | Show the command list |
| `/setup` | Change provider, model, base URL and key without restarting |
| `/doctor` | Check provider, model, YouTube authorization and terminal graphics |
| `/report [days] [compare]` | Run YouTube Analytics directly. Add `compare` for the previous period. |
| `/report all` | Report for the full channel history through yesterday |
| `/new` | Create a chat |
| `/chats` | Open the saved-chat picker |
| `/chat <n>` | Switch to chat number `n` |
| `/del <n>` | Delete chat number `n` |
| `/exit` or `Ctrl+C` | Exit |

Chat files are stored in `out/.chats/`. Prompt-toolkit input history is stored in `.kakapo_history` in the current working directory.

## YouTube Analytics setup

With a model that supports tool calling, ask Kakapo for channel totals, top videos, traffic sources, daily views and watch time, or a comparison with the preceding period. You can give exact dates or ask for the daily trend of a video using its YouTube link, ID, or title. Two videos can be compared over the same number of first days after publication. Ambiguous title searches display the original YouTube titles and links for you to choose from. Use `/report` to authorize Google OAuth interactively.

Kakapo uses the YouTube Data API v3 and YouTube Analytics API v2.

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Create an OAuth 2.0 Client ID for a **Desktop app** and download `client_secret.json`.
4. Put it at `out/client_secret.json` in the project directory.
5. On the first report request, authorize Kakapo in the browser. The OAuth token is saved as `out/token.json`.

Do not publish or commit `client_secret.json` or `token.json`.

Use `/report all` for the full channel history. Try `/report 28` or `/report 28 compare` in chat with any backend. Reports cover completed calendar days through yesterday. A comparison uses the preceding period of the same length and saves `out/traffic_comparison.csv` and `out/traffic_comparison.png` when both periods have data.

Run a report from the project directory:

```bash
uv run --locked python yt_analytics.py 28
```

The period can be any positive number of days (28 by default). Use `--all-time` for the full channel history, or `--from-date` and `--to-date` for a custom range. Reports are written to `out/`:

- `top_videos.csv` and `top_videos.png` — top videos for the selected period;
- `traffic_sources.csv` and `traffic_sources.png` — traffic sources;
- `daily_analytics.csv` and `daily_analytics.png` — daily views and watch time;
- `traffic_comparison.csv` and `traffic_comparison.png` — traffic sources in two adjacent periods;
- `video_comparison.csv` and `video_comparison.png` — two videos over equal first days after publication.

For a video report, ask Kakapo to analyse its link since publication. The tool returns the verified title, publication timestamp, period totals and daily data. Current channel counters are lifetime values. Report metrics cover the requested dates through yesterday, subject to API availability. CTR, retention and audience demographics are not collected by the current tool.

Direct CLI examples:

```bash
uv run --locked python yt_analytics.py --all-time
uv run --locked python yt_analytics.py --section daily --video VIDEO_ID --all-time
uv run --locked python yt_analytics.py 7 --section video-compare --video VIDEO_A --video-b VIDEO_B
uv run --locked python yt_analytics.py --section daily --from-date 2026-11-01 --to-date 2026-11-30
```

Video comparisons require both videos to have completed the requested number of days. Use day counts for comparisons and either dates or `--all-time` for other reports.

## Safety and local data

- Create an optional `profile.txt` beside `main.py` to personalize responses. Kakapo includes it automatically for local providers. Remote providers receive it only with an explicit `KAKAPO_SHARE_PROFILE=1` opt-in.
- Kakapo keeps up to six recent text messages per chat in `out/.chats/`, including the final response. The latest request is also saved in `out/.sessions/current.json`.
- The `write_file` tool only writes inside `out/`.
- The `read_file` tool blocks filenames containing terms such as `secret`, `token`, `password`, `.env`, or `.gitignore`.
- Only a small set of shell commands runs without confirmation. For other commands, the confirmation prompt shows the executable, arguments, and working directory. Use the arrow keys to select **Run once**, then press Enter. **Cancel** is selected by default, and Esc closes the menu. Some commands and flags are blocked. Shell pipelines and redirection are not supported.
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

Sensitive credential files and directories are blocked for model tools. Other hidden paths,
configuration files and unfamiliar file types require approval in an interactive terminal;
a piped `y` cannot approve a read. Chats, sessions, OAuth data and reports reject symlinks.
Existing output files are tightened to mode `0600` when written.

`profile.txt` is included automatically only for local providers. To explicitly share it
with a remote provider, set `KAKAPO_SHARE_PROFILE=1`. Changing provider settings with `/setup`
disables remote profile sharing again. Saved provider settings are parsed as data, never executed as shell code;
the settings directory and file must have permissions `0700` and `0600` respectively.
