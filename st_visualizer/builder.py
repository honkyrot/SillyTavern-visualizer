"""Standalone HTML dashboard builder for SillyTavern Visualizer.

Combines the HTML/CSS/Plotly.js template with the aggregated analytics JSON to
produce a single self-contained `.html` file or the live server shell.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_TEMPLATE_PATH = Path(__file__).resolve().parent / "web" / "template.html"

# Placeholder tokens embedded inside template.html
_DATA_PLACEHOLDER = "/*__ST_DATA_PLACEHOLDER__*/null"
_MODE_PLACEHOLDER = '"__ST_MODE_PLACEHOLDER__"'


def _safe_inline_json(payload: dict[str, Any]) -> str:
    """Serialize payload to compact JSON safe for embedding inside a `<script>` tag.

    Escapes `</` sequences and HTML comment delimiters so arbitrary character names,
    tags, or creator notes cannot terminate the surrounding `<script>` element.

    Args:
        payload: Analytics payload dictionary.

    Returns:
        Compact JSON string safe for inline `<script>` injection.
    """
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_dashboard_html(
    payload: dict[str, Any] | None,
    mode: str = "static",
) -> str:
    """Render the interactive dashboard HTML from the template.

    Args:
        payload: Analytics payload dictionary to embed, or `None` in live fetch mode.
        mode: Either `"static"` (one-and-done standalone file) or `"live"` (local server).

    Returns:
        Complete HTML document string.
    """
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    data_js = _safe_inline_json(payload) if payload is not None else "null"
    mode_js = json.dumps(mode)

    html = template.replace(_DATA_PLACEHOLDER, data_js, 1)
    html = html.replace(_MODE_PLACEHOLDER, mode_js, 1)
    return html


def write_standalone_html(
    payload: dict[str, Any],
    output_path: Path,
) -> Path:
    """Write a standalone one-and-done interactive HTML dashboard to disk.

    Args:
        payload: Aggregated analytics JSON dictionary.
        output_path: Destination file path for the generated HTML.

    Returns:
        Resolved path of the written HTML file.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    html = render_dashboard_html(payload, mode="static")
    output_path.write_text(html, encoding="utf-8")
    return output_path.resolve()
