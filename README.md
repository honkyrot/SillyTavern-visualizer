# SillyTavern Visualizer

An interactive Plotly.js analytics dashboard for your local SillyTavern installation. Built with zero third-party Python dependencies (standard library only), supporting both:

1. One-and-done standalone HTML export, it generates a single self-contained `.html` file you can open anywhere or archive.
2. Live local web server, it serves the dashboard on `localhost` with a one-click Refresh Data rescan button, Export Static HTML download, and lazy-loaded character & persona avatar thumbnails.

## Features

- Overview & Bytes/Chars: Total character cards, solo & group chats, messages, text character counts, UTF-8 byte counts, chat `.jsonl` disk size, words & estimated tokens, swipes/regenerations, User vs. Character comparisons, Top Characters bar chart (clickable), and Messages vs. Bytes/Chars engagement scatter map.
- Timelines: Daily / Weekly / Monthly toggleable Chats & Activity timeline with Plotly range slider and cumulative curve, Character Cards Added timeline (from embedded PNG `create_date` with file timestamp fallback), and Solo vs. Group activity over time.
- Activity Heatmaps: GitHub-style yearly Calendar Heatmap (switchable across messages, chars, bytes, cards added, and chats started) plus Day-of-Week × Hour-of-Day rhythm heatmap and hourly/weekday breakdowns.
- Cards & Metadata: Fast PNG chunk-seeking metadata parser (`ccv3`/`chara` V1/V2/V3) with collection coverage (user replied vs. greeting only vs. never opened), Top Tags (merged PNG + SillyTavern `settings.json` tags), Top Creators, card definition text breakdown, PNG/definition size distributions, and standalone World Info / Lorebook stats.
- Groups & Personas: User persona volume, timeline, and table alongside multi-character group chat volume and top speakers.

## Configuration

Edit `.env` (or copy `.env.example` to `.env`):

```dotenv
SILLYTAVERN_DIR="C:\PATH\SillyTavern"
SILLYTAVERN_USER="default-user"
OUTPUT_HTML="output/sillytavern_dashboard.html"
SERVER_HOST="127.0.0.1"
SERVER_PORT="8765"
```

## Usage (Windows PowerShell or Double-Click `.bat`)

### Quick `.bat` Launchers

Double-click any of these from File Explorer (or run from a terminal):

- `build_dashboard.bat` - Builds the standalone one-and-done HTML and opens it in your browser.
- `start_live_server.bat` - Starts the live local web server (with Refresh button & avatars) and opens it.
- `build_and_serve.bat` - Builds the standalone HTML AND launches the live server from one scan.

### Command Line (PowerShell)

```powershell
# 1. One-and-done standalone interactive HTML file (default)
python visualizer.py --build --open

# 2. Live local web server (with Refresh button & avatar thumbnails)
python visualizer.py --serve --open

# 3. Generate standalone HTML AND start the live web server from a single scan
python visualizer.py --both --open
```

### CLI Options

| Flag | Description |
| --- | --- |
| `--build` | Generate standalone HTML at `OUTPUT_HTML` (default mode). |
| `--serve` | Run the live local web server at `http://SERVER_HOST:SERVER_PORT`. |
| `--both` | Build the standalone HTML and launch the live server from one scan. |
| `--open` | Automatically open the generated HTML or live URL in your browser. |
| `--env <path>` | Use a custom `.env` file path. |
| `--st-dir <path>` | Override `SILLYTAVERN_DIR`. |
| `--user <handle>` | Override `SILLYTAVERN_USER`. |
| `--output <path>` | Override `OUTPUT_HTML`. |
| `--host <addr>` / `--port <num>` | Override live server bind address and port. |
