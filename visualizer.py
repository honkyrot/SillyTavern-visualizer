"""CLI entry point for SillyTavern Visualizer.

Supports two complementary modes (or both in one pass):
1. One-and-done standalone HTML export (`--build`, default)
2. Live local web server with refresh button and avatar thumbnails (`--serve`)
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from st_visualizer.analytics import build_analytics_payload
from st_visualizer.builder import write_standalone_html
from st_visualizer.config import load_config
from st_visualizer.parser import scan_sillytavern
from st_visualizer.server import run_live_server


def _format_bytes(num_bytes: int) -> str:
    """Format a byte count into a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def build_arg_parser() -> argparse.ArgumentParser:
    """Create the command-line argument parser."""
    parser = argparse.ArgumentParser(
        prog="visualizer.py",
        description="Interactive Plotly.js visualizer for SillyTavern character cards, chats, personas, and timelines.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--build",
        action="store_true",
        help="Generate a standalone one-and-done interactive HTML file (default).",
    )
    mode_group.add_argument(
        "--serve",
        action="store_true",
        help="Run the local live web server with refresh button and avatar thumbnails.",
    )
    mode_group.add_argument(
        "--both",
        action="store_true",
        help="Generate the standalone HTML file AND start the live web server from one scan.",
    )

    parser.add_argument("--env", type=Path, default=None, help="Path to custom .env file (default: .env).")
    parser.add_argument("--st-dir", type=str, default=None, help="Override SILLYTAVERN_DIR from .env.")
    parser.add_argument("--user", type=str, default=None, help="Override SILLYTAVERN_USER from .env.")
    parser.add_argument("--output", "-o", type=str, default=None, help="Override OUTPUT_HTML file path.")
    parser.add_argument("--host", type=str, default=None, help="Override SERVER_HOST for live mode.")
    parser.add_argument("--port", type=int, default=None, help="Override SERVER_PORT for live mode.")
    parser.add_argument(
        "--open",
        action="store_true",
        help="Automatically open the generated HTML or live server URL in your default browser.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the SillyTavern Visualizer CLI."""
    args = build_arg_parser().parse_args(argv)

    # Default to standalone one-and-done build when no mode flag is passed
    do_build = args.build or args.both or (not args.serve)
    do_serve = args.serve or args.both

    try:
        config = load_config(
            env_file=args.env,
            sillytavern_dir_override=args.st_dir,
            user_override=args.user,
            output_override=args.output,
            host_override=args.host,
            port_override=args.port,
        )
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    print(f"Scanning SillyTavern data at: {config.user_data_dir}")
    try:
        parsed = scan_sillytavern(config.user_data_dir, config.user_handle)
    except FileNotFoundError as exc:
        print(f"Path error: {exc}", file=sys.stderr)
        return 1

    payload = build_analytics_payload(parsed)
    ov = payload["overview"]
    print(
        f"Scan complete in {parsed.scan_duration_sec:.2f}s | "
        f"Cards: {ov['total_cards']:,} | "
        f"Chats: {ov['total_chats']:,} | "
        f"Messages: {ov['total_msgs']:,} | "
        f"Text: {ov['total_chars']:,} chars ({_format_bytes(ov['total_bytes'])}) | "
        f"Disk: {_format_bytes(ov['total_chat_disk_bytes'])}"
    )

    if do_build:
        out_path = write_standalone_html(payload, config.output_html)
        html_size = _format_bytes(out_path.stat().st_size)
        print(f"Standalone HTML written to: {out_path} ({html_size})")
        if args.open and not do_serve:
            webbrowser.open(out_path.as_uri())

    if do_serve:
        run_live_server(config, initial_payload=payload, open_browser=args.open)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
