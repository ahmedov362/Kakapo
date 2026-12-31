[English](README.md) · [Русский](README.ru.md)

# Kakapo — Terminal AI Agent

![Kakapo banner](docs/kakapo-banner.jpg)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
![OS: Linux | macOS (experimental)](https://img.shields.io/badge/OS-Linux%20%7C%20macOS%20%28experimental%29-lightgrey.svg)

Kakapo is an open-source terminal AI agent for Linux and macOS (experimental). Chat with local models through Ollama or LM Studio, or connect Groq, OpenRouter, or another OpenAI-compatible endpoint. Use Kakapo to read project files, run approved commands, and generate YouTube Analytics reports from the command line.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install and run](#install-and-run)
- [Chat commands](#chat-commands)
- [YouTube Analytics](#youtube-analytics-setup)
- [Safety and local data](#safety-and-local-data)
- [Troubleshooting](#troubleshooting)

## Demo

![Kakapo terminal demo](kakapo-demo.gif)

## Screenshots

### Terminal interface

![Kakapo terminal interface](docs/kakapo-cli.png)

The input stays at the bottom of the chat. Scroll messages with the mouse wheel or
`Page Up` and `Page Down`. Drag to select text in the chat and press `Ctrl+C` to
copy it. `F2` toggles terminal-native mouse selection.

On terminals with native graphics support, charts appear alongside the conversation
above the next input. Use the terminal's regular scrollback and selection controls
while viewing charts. Each identical PNG is shown once per response. Kakapo keeps
the original file and shows its path in the chat.

### YouTube Analytics

![YouTube charts in the terminal](docs/youtube-analytics.png)

Use `./install.sh --no-run` to install without opening the chat. Running the installer again preserves the saved provider and key. `uv sync --locked` can download a compatible Python version. Use `kakapo --version` to check the version. Alt+Enter inserts a newline. Reports with the same name replace the previous CSV and PNG. Run `python sessions_update.py status` to view local session status.

Ollama responses use a 600-second timeout by default. Set `KAKAPO_OLLAMA_TIMEOUT` in seconds for slower local models.

The interactive terminal opens the latest saved chat. Start a fresh chat with `/new` or open another conversation with `/chat <number>` or `/chats`. Remote API URLs require HTTPS; HTTP is supported only for localhost and loopback IPs.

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

- Linux or macOS (experimental), with an internet connection for setup and model/API access.
- **Windows: WSL2 only. Install and run Kakapo inside Ubuntu in WSL2.**
- Python 3.11 or newer for Kakapo. The installer uses `/usr/bin/python3` (3.9+) and `uv` to sync the locked project environment.
- ImageMagick for image handling; install it separately with your package manager.
- Ollama users must start their server and download the desired model separately.
- A terminal that supports inline images to display images in the terminal.
- YouTube Analytics requires Google OAuth setup. Depending on your network, access to Google APIs may require a VPN.

## Install and run

```bash
git clone https://github.com/kakapo-agent/Kakapo.git
cd Kakapo
bash install.sh
```

For an explicit choice, run `bash install.sh --lite` for CSV reports without pandas, matplotlib, or generated PNG charts, or `bash install.sh --full` for the full analytics stack. On first interactive installation, Enter accepts Lite on Termux or Full on desktop. Kakapo remembers the choice in `${XDG_CONFIG_HOME:-~/.config}/kakapo/install-mode`. Run the installer again with either flag to switch. Your provider settings and reports stay in place.

Use the installed `kakapo` launcher to keep the selected mode. For a manual Lite launch, use `uv run --locked --no-default-groups python main.py`.

Install `uv` first and put it on your PATH, or set `KAKAPO_UV_BIN` to its absolute path. Run the installer as your normal user, without sudo. It validates the selected uv executable, syncs locked Python dependencies and atomically creates `~/.local/bin/kakapo`. Choose your provider when Kakapo first starts. System packages, services and model downloads are managed separately.

### Ollama

Install Ollama separately, start its server with `ollama serve` or your service manager, then run `ollama pull qwen3:8b`. The installer does not enable services or download models.

### Groq

On the first launch, Kakapo prompts for a Groq API key using hidden input. It stores the key in `${XDG_CONFIG_HOME:-~/.config}/kakapo/env` with restrictive file permissions. Never share the key or commit it to Git.

After setup, launch with:

```bash
~/.local/bin/kakapo
```

If `~/.local/bin` is in your `PATH`, you can run `kakapo` directly.

### Manual launch

With ImageMagick and `uv` available, run `uv sync --locked` followed by `uv run --locked python main.py` from the project directory. On a fresh configuration, Kakapo opens the provider setup menu. For Ollama without systemd, start `ollama serve` and run `ollama pull qwen3:8b` separately before launching Kakapo.

To select Python 3.11 explicitly, run `uv run --locked --python 3.11 python main.py`.

### Android / Termux (experimental)

Termux uses the same Kakapo code as desktop. No separate Android build is needed. Setup requires Python 3.11+ and uv from a Termux repository that provides them.

```bash
pkg install python git uv openssh
git clone https://github.com/kakapo-agent/Kakapo.git
cd Kakapo
bash install.sh --lite
```

Add `~/.local/bin` to PATH. In fish, use `fish_add_path ~/.local/bin`. In Bash, add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` and open a new session. Then run `kakapo`.

**Lite** is the default on Termux. It provides terminal tables and CSV without pandas, matplotlib, NumPy, or PNG generation. **Full** adds pandas and PNG charts if the device can install the dependencies. Switch with `bash install.sh --lite` or `bash install.sh --full`.

On first launch, choose a provider and model. Groq (4) and OpenRouter (5) require an API key. If Ollama or LM Studio runs on another computer, choose an OpenAI-compatible server (6) and enter its HTTPS address, such as `https://models.example.org/v1`. Kakapo accepts plain HTTP for localhost only.

#### Russian keyboard input in Termux

- If Gboard or the original Hacker’s Keyboard shows Russian but types Latin letters, try another keyboard. [Son of Hacker’s Keyboard](https://f-droid.org/packages/lu.knaff.alain.son_of_hacker/) supports Russian.
- In [Unexpected Keyboard](https://github.com/Julow/Unexpected-Keyboard), add the Russian layout in settings. If switching layouts by swiping on the spacebar is enabled, swipe down on it. For one-off input, copy text in another app and long-press the Termux screen to paste.

You can type from a laptop over SSH. In Termux, run `passwd`, `whoami`, and `sshd -o ListenAddress=127.0.0.1`. With the phone connected by USB and debugging authorized, run `adb forward tcp:8022 tcp:8022` on the laptop, then `ssh -p 8022 USER@localhost` using the name printed by `whoami`. Use your terminal's paste shortcut, usually Ctrl+Shift+V.

#### YouTube on the phone

Copy your Desktop OAuth JSON from your computer, for example with scp over a trusted SSH connection, to `~/Kakapo/out/client_secret.json`. Run `chmod 600 ~/Kakapo/out/client_secret.json`. Keep the file out of Git and screenshots. Run `/report` and open the printed link in a browser **on the same phone** so Google can return to localhost. Kakapo creates `out/token.json` automatically. Lite reports stay in the terminal and CSV.

## Providers and current model defaults

| Provider | Model used by the installer/default configuration |
| --- | --- |
| Ollama | `qwen3:8b` (download separately) |
| Groq | `qwen/qwen3.8-27b` |

OpenAI-compatible endpoints are supported through the `lmstudio`, `ollama-openai`, `groq`, and `openrouter` presets, or the generic `openai` backend. For LM Studio, set `KAKAPO_BACKEND=lmstudio` and `KAKAPO_MODEL` to the loaded model name. Ollama's compatible endpoint uses `KAKAPO_BACKEND=ollama-openai` and typically `KAKAPO_MODEL=qwen3:8b`. OpenRouter uses `KAKAPO_BACKEND=openrouter`, `KAKAPO_MODEL` set to a model identifier, and `KAKAPO_API_KEY` (prompted on first launch if absent). Groq remains compatible with the legacy `GROQ_API_KEY` variable.

For another OpenAI-compatible service, configure `KAKAPO_BACKEND=openai`, `KAKAPO_BASE_URL=https://.../v1`, `KAKAPO_MODEL=...`, and, if required, `KAKAPO_API_KEY=...`. Local endpoints that do not require authentication can omit the key. These settings must be available to the process; keys entered interactively are stored in the restricted-permission config file.

## Chat commands

| Command | Action |
| --- | --- |
| `/` or `/help` | Show the command list |
| `/setup` | Change provider, model, base URL and key without restarting |
| `/doctor` | Check provider, model, YouTube authorization and terminal graphics |
| `/youtube-setup` | Import a single Desktop OAuth JSON from Downloads if needed, then show file status and the setup guide |
| `/verbose on` or `/verbose off` | Show or hide tool steps and generation stats |
| `/debug` or `/debug off` | Toggle diagnostics without tool contents or secrets |
| `/context` | Estimate the size of the prepared chat history and show the response limit |
| `/max-tokens 2048` | Set the response token limit for this session |
| `/report-mode compact\|full` | Choose compact or full YouTube report text for model requests |
| `/image-limit 0–10` | Limit images shown per response. Default: 4. Set `KAKAPO_IMAGE_LIMIT` at launch or change it in chat. |
| `/image-width <40–120>` | Set chart width in terminal columns, for example `/image-width 90` |
| `/report [days] [compare]` | Run YouTube Analytics directly. Add `compare` for the previous period. |
| `/report all` | Report for the full channel history through yesterday |
| `/report top 28`, `/report traffic 28`, `/report daily 28` | Run an individual report directly |
| `/report compare 30` | Compare the last 30 complete days with the preceding 30 |
| `/report formats [days\|all]` | Break down views and engaged views by format, and show channel-wide engagement and subscriber changes |
| `/new` | Create a chat |
| `/chats` | Open the saved-chat picker |
| `/chat <n>` | Switch to chat number `n` |
| `/del <n>` | Delete chat number `n` |
| `/exit` or `Ctrl+C` | Exit |

Chat files are stored in `out/.chats/`. Prompt-toolkit input history is stored in `.kakapo_history` in the current working directory.

## YouTube Analytics setup

[Detailed YouTube OAuth walkthrough](https://kakapo-agent.github.io/Kakapo/youtube-setup-en.html)

With a model that supports tool calling, ask Kakapo for channel totals, top videos, traffic sources, daily views and watch time, or a comparison with the preceding period. You can give exact dates or ask for the daily trend of a video using its YouTube link, ID, or title. Two videos can be compared over the same number of first days after publication. Ambiguous title searches display the original YouTube titles and links for you to choose from. Use `/youtube-setup` to check for the local OAuth files and get the setup link. Use `/report` for the first interactive Google sign-in.

Kakapo uses the YouTube Data API v3 and YouTube Analytics API v2.

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Create an OAuth 2.0 Client ID for a **Desktop app** and download `client_secret.json`.
4. Put it at `out/client_secret.json` in the project directory.
5. On the first report request, authorize Kakapo in the browser. The OAuth token is saved as `out/token.json`.

Do not publish or commit `client_secret.json` or `token.json`.

Use `/report all` for the full channel history. Try `/report 28` or `/report 28 compare` in chat with any backend. Reports cover completed calendar days through yesterday. A comparison uses the preceding period of the same length. It compares channel totals, content formats, and traffic sources. Missing rows remain blank in CSV, and a zero baseline has no percentage change. It saves `out/channel_comparison.csv`, `out/format_comparison.csv`, and `out/traffic_comparison.csv` as data becomes available. The traffic comparison chart requires at least one source with views in both periods.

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

For a video report, ask Kakapo to analyse its link since publication. The tool returns the verified title, publication timestamp, period totals and daily data. Current channel counters are lifetime values. Report metrics cover the requested dates through yesterday, subject to API availability. CTR is not currently included.

Direct CLI examples:

```bash
uv run --locked python yt_analytics.py --all-time
uv run --locked python yt_analytics.py --section daily --video VIDEO_ID --all-time
uv run --locked python yt_analytics.py 7 --section video-compare --video VIDEO_A --video-b VIDEO_B
uv run --locked python yt_analytics.py --section daily --from-date 2026-11-01 --to-date 2026-11-30
```

Video comparisons require both videos to have completed the requested number of days. Use day counts for comparisons and either dates or `--all-time` for other reports.

Ask for audience retention using a video link to get `out/retention.csv` and `out/retention.png`. Ask for search terms, related videos, external sites, or hashtags to get a traffic breakdown in `out/traffic_detail.csv`.

Use `/report <section> [days|all]` with `subscribed`, `countries`, `devices`, `demographics`, `sharing`, or `playlists`. Demographic percentages cover only the audience for which YouTube returned demographics. YouTube can omit rows in device, country, demographic, and detailed traffic reports, so their totals may differ from channel totals. Ask for concurrent viewers using a livestream link to get `out/livestream.csv` and `out/livestream.png`.

In Full mode, ask Kakapo for a chart based on a report. For example, ask for a pie chart of traffic sources, a bar chart comparing videos, or a line chart of daily views. Kakapo saves the PNG in `out/`.

### Hidden titles and displayed paths

To replace video titles in reports and charts, use `uv run python yt_analytics.py 28 --anonymize` or start Kakapo with `KAKAPO_ANONYMIZE=1`. Labels such as «Видео 1» are consistent within each report. Video IDs, links and metrics remain visible, so this mode hides video titles and the channel name and description.

Displayed paths use `out/…` within the project and `~/…` within your home directory. Title anonymization also applies to reports returned to the AI tool. Existing chats and titles in user prompts remain visible.

## Safety and local data

- Create an optional `profile.txt` beside `main.py` to personalize responses. Kakapo includes it automatically for local providers. Remote providers receive it only with an explicit `KAKAPO_SHARE_PROFILE=1` opt-in.
- In the interactive terminal Kakapo restores the latest chat and keeps up to 199 text messages per chat in `out/.chats/`. The model receives at most six prior messages.
- The `write_file` tool only writes inside `out/`.
- The `read_file` tool normalizes Unicode and blocks secret-like filenames and obvious credential contents.
- Only a small set of shell commands runs without confirmation. Other commands require approval; commands longer than 700 characters are rejected so no part of a command is hidden in the confirmation. Shell file readers are blocked; use `read_file` or the checked project search. Shell access to protected filenames, file-writing commands, and common script interpreters is blocked. Shell output is capped, and pipelines and redirection are not supported.
- Chat data, reports, and OAuth files are stored locally. Review `.gitignore` and never commit credentials or API keys.

### File access and output handling

Sensitive credential files and directories are blocked for model tools. Other hidden paths,
configuration files and unfamiliar file types require approval in an interactive terminal;
a piped `y` cannot approve a read. Chats, sessions, OAuth data and reports reject symlinks.
Existing output files are tightened to mode `0600` when written.

`profile.txt` is included automatically only for local providers. To explicitly share it
with a remote provider, set `KAKAPO_SHARE_PROFILE=1`. Changing provider settings with `/setup`
disables remote profile sharing again. Saved provider settings are parsed as data, never executed as shell code;
the settings directory and file must have permissions `0700` and `0600` respectively.

Model file reads validate ownership and a single hard link on the opened descriptor before
reading text or decoding images. Env/SSH names are normalized across case and separators;
obvious private-key headers and credential assignments in text/config files are also blocked.
Content checks are heuristics, not a guarantee that arbitrary files contain no secrets.
Native Ollama uses the same remote-HTTPS policy as compatible APIs; automatic redirects are
disabled in chat and diagnostics for both client types.

Project searches (`grep -r PATTERN .`) share read_file's name, owner, link and obvious-secret checks.
Grep receives checked text rather than paths it could reopen. Secret scanning covers files up to
16 MiB; grep searches the first 16 KiB. Responses are capped at 3000 characters. Search skips
hidden/service paths and out, checks at most 1000 files and has a 15-second total timeout. Special
files, including FIFOs, are rejected.

External display text is stripped of terminal ESC/OSC, control and bidi characters. YouTube sends
JSON metadata separately from report text. Automatic image display accepts only known generated
PNG names. Video titles never enter the system prompt; persisted context contains only video IDs.

Image decoding runs in a separate resource-limited process with an eight-second timeout. Limits:
10 MiB input, 20 megapixels and 8192 pixels per side. Animated files use the first frame. SVG files
with DOCTYPE, entities, active content, external references or CSS URLs are rejected. Normal raster
images and SVGs without these constructs remain supported.

## Troubleshooting

| Issue | Check |
| --- | --- |
| `kakapo: command not found` | Run `~/.local/bin/kakapo` or add `~/.local/bin` to `PATH`. |
| Ollama does not respond | Check that its service is running and `qwen3:8b` is downloaded. |
| Groq returns `401` | Check that the key is valid and has no extra characters. Do not post it publicly. |
| Missing OAuth file or `invalid_client` | Run `/youtube-setup` and check your local Desktop client JSON. |
| YouTube API is unavailable | Check that both APIs are enabled, OAuth is configured, and Google APIs are reachable from your network. |
| Images do not appear | Check ImageMagick and terminal image support. |

## In honour of the kākāpō

This project is named in honour of the **kākāpō**, a nocturnal, flightless parrot found only in New Zealand. It is the world's heaviest parrot species and is critically endangered.

- **325 birds** in the official count published on **1 September 2026**; source checked on 25 December 2026.
- The recovery programme began in **1995 with just 51 birds**. In 2026, **90 chicks** joined the official population.
- Predators, disease and low hatching success still threaten the species. Protected habitats and conservation work are essential to its survival.

[Population update — Department of Conservation](https://www.doc.govt.nz/news/media-releases/2026-media-releases/kakapo-population-reaches-new-milestone/) · [About the bird](https://www.doc.govt.nz/kakapo/) · [Kākāpō Recovery](https://www.doc.govt.nz/our-work/kakapo-recovery/)

## License

Kakapo is licensed under the [GNU Affero General Public License v3.0](LICENSE). The software is provided “as is”, without warranty.
