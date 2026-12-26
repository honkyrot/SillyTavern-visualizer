"""Local multi-threaded HTTP server for live SillyTavern dashboard viewing.

Serves the interactive Plotly.js dashboard, live `/api/refresh` rescanning,
gzip-compressed `/api/data`, standalone HTML export via `/api/export`, and
on-demand character and persona avatar thumbnails directly from SillyTavern.
"""

from __future__ import annotations

import gzip
import json
import mimetypes
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .analytics import build_analytics_payload
from .builder import render_dashboard_html
from .config import VisualizerConfig
from .parser import scan_sillytavern


class DashboardState:
    """Thread-safe container for cached analytics data and live rescans."""

    def __init__(self, config: VisualizerConfig, initial_payload: dict[str, Any] | None = None) -> None:
        """Initialize server state with optional pre-computed analytics payload."""
        self.config = config
        self._lock = threading.Lock()
        self._payload: dict[str, Any] | None = initial_payload
        self._json_bytes: bytes = b""
        self._json_gzip: bytes = b""
        if initial_payload is not None:
            self._store_payload_unlocked(initial_payload)

    def _store_payload_unlocked(self, payload: dict[str, Any]) -> None:
        """Cache raw and gzip-compressed JSON bytes for fast HTTP responses."""
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self._payload = payload
        self._json_bytes = raw
        self._json_gzip = gzip.compress(raw, compresslevel=5)

    def get_json_bytes(self, accept_gzip: bool) -> tuple[bytes, bool]:
        """Return cached JSON payload bytes, scanning on first access if needed."""
        with self._lock:
            if self._payload is None:
                parsed = scan_sillytavern(self.config.user_data_dir, self.config.user_handle)
                self._store_payload_unlocked(build_analytics_payload(parsed))
            if accept_gzip:
                return self._json_gzip, True
            return self._json_bytes, False

    def refresh(self, accept_gzip: bool) -> tuple[bytes, bool]:
        """Force a fresh scan of SillyTavern data and update cached bytes."""
        parsed = scan_sillytavern(self.config.user_data_dir, self.config.user_handle)
        payload = build_analytics_payload(parsed)
        with self._lock:
            self._store_payload_unlocked(payload)
            if accept_gzip:
                return self._json_gzip, True
            return self._json_bytes, False

    def get_standalone_html(self) -> bytes:
        """Build a standalone one-and-done HTML snapshot from the cached payload."""
        with self._lock:
            if self._payload is None:
                parsed = scan_sillytavern(self.config.user_data_dir, self.config.user_handle)
                self._store_payload_unlocked(build_analytics_payload(parsed))
            assert self._payload is not None
            return render_dashboard_html(self._payload, mode="static").encode("utf-8")


def _safe_resolve_file(base_dir: Path, raw_name: str) -> Path | None:
    """Resolve a single filename inside `base_dir`, blocking directory traversal."""
    clean_name = Path(unquote(raw_name)).name
    if not clean_name or clean_name in (".", ".."):
        return None
    candidate = (base_dir / clean_name).resolve()
    try:
        candidate.relative_to(base_dir.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _make_handler(state: DashboardState) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to a `DashboardState` instance."""

    class VisualizerRequestHandler(BaseHTTPRequestHandler):
        """HTTP handler serving the dashboard UI, JSON API, and avatars."""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            """Suppress noisy per-avatar request logs while keeping errors visible."""
            return

        def _send_bytes(
            self,
            body: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            """Send a binary HTTP response with proper headers."""
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _accepts_gzip(self) -> bool:
            """Check whether the client supports gzip response encoding."""
            return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

        def do_GET(self) -> None:  # noqa: N802
            """Handle dashboard page, data API, static export, and avatar images."""
            parsed_url = urlparse(self.path)
            path = parsed_url.path

            if path in ("/", "/index.html"):
                html = render_dashboard_html(payload=None, mode="live").encode("utf-8")
                self._send_bytes(
                    html,
                    "text/html; charset=utf-8",
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            if path == "/api/data":
                try:
                    body, is_gz = state.get_json_bytes(self._accepts_gzip())
                    headers = {"Cache-Control": "no-cache"}
                    if is_gz:
                        headers["Content-Encoding"] = "gzip"
                    self._send_bytes(body, "application/json; charset=utf-8", extra_headers=headers)
                except Exception as exc:
                    err = json.dumps({"error": str(exc)}).encode("utf-8")
                    self._send_bytes(err, "application/json; charset=utf-8", HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/export":
                try:
                    html_bytes = state.get_standalone_html()
                    self._send_bytes(
                        html_bytes,
                        "text/html; charset=utf-8",
                        extra_headers={
                            "Content-Disposition": 'attachment; filename="sillytavern_dashboard.html"',
                            "Cache-Control": "no-store",
                        },
                    )
                except Exception as exc:
                    err = json.dumps({"error": str(exc)}).encode("utf-8")
                    self._send_bytes(err, "application/json; charset=utf-8", HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path.startswith("/api/avatar/"):
                raw_name = path[len("/api/avatar/"):]
                udir = state.config.user_data_dir
                # Prefer pre-generated lightweight thumbnails for snappy gallery loading
                img_path = (
                    _safe_resolve_file(udir / "thumbnails" / "avatar", raw_name)
                    or _safe_resolve_file(udir / "characters", raw_name)
                )
                if img_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Avatar not found")
                    return
                mime = mimetypes.guess_type(img_path.name)[0] or "image/png"
                self._send_bytes(
                    img_path.read_bytes(),
                    mime,
                    extra_headers={"Cache-Control": "public, max-age=3600"},
                )
                return

            if path.startswith("/api/persona-avatar/"):
                raw_name = path[len("/api/persona-avatar/"):]
                udir = state.config.user_data_dir
                img_path = (
                    _safe_resolve_file(udir / "thumbnails" / "persona", raw_name)
                    or _safe_resolve_file(udir / "User Avatars", raw_name)
                )
                if img_path is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Persona avatar not found")
                    return
                mime = mimetypes.guess_type(img_path.name)[0] or "image/png"
                self._send_bytes(
                    img_path.read_bytes(),
                    mime,
                    extra_headers={"Cache-Control": "public, max-age=3600"},
                )
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:  # noqa: N802
            """Handle live rescan requests via POST /api/refresh."""
            parsed_url = urlparse(self.path)
            if parsed_url.path == "/api/refresh":
                try:
                    body, is_gz = state.refresh(self._accepts_gzip())
                    headers = {"Cache-Control": "no-store"}
                    if is_gz:
                        headers["Content-Encoding"] = "gzip"
                    self._send_bytes(body, "application/json; charset=utf-8", extra_headers=headers)
                except Exception as exc:
                    err = json.dumps({"error": str(exc)}).encode("utf-8")
                    self._send_bytes(err, "application/json; charset=utf-8", HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    return VisualizerRequestHandler


def run_live_server(
    config: VisualizerConfig,
    initial_payload: dict[str, Any] | None = None,
    open_browser: bool = False,
) -> None:
    """Start the local live SillyTavern Visualizer web server.

    Args:
        config: Loaded visualizer configuration.
        initial_payload: Optional pre-computed analytics payload to avoid rescanning on startup.
        open_browser: If `True`, automatically open the dashboard URL in the default browser.
    """
    state = DashboardState(config, initial_payload=initial_payload)
    handler_cls = _make_handler(state)
    server = ThreadingHTTPServer((config.server_host, config.server_port), handler_cls)
    url = f"http://{config.server_host}:{config.server_port}"

    print(f"Live dashboard running at {url}")
    print(f"Watching SillyTavern data: {config.user_data_dir}")
    print("Press Ctrl+C to stop.")

    if open_browser:
        import webbrowser
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down live server...")
    finally:
        server.server_close()
