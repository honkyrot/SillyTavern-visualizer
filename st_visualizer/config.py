"""Configuration loader for SillyTavern Visualizer.

Reads settings from a local `.env` file and environment variables without
requiring third-party packages.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class VisualizerConfig:
    """Resolved runtime configuration for scanning, building, and serving."""

    sillytavern_dir: Path
    user_handle: str
    user_data_dir: Path
    output_html: Path
    server_host: str
    server_port: int
    project_root: Path


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a `.env` file into key-value pairs while preserving Windows backslashes.

    Args:
        env_path: Path to the `.env` file.

    Returns:
        Dictionary of parsed environment variable names and string values.
    """
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values

    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Support optional POSIX-style `export KEY=VALUE`
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        # Strip matching surrounding single or double quotes without unescaping Windows paths
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            # Remove inline comments on unquoted values
            if " #" in value:
                value = value.split(" #", 1)[0].strip()

        if key:
            values[key] = value

    return values


def resolve_user_data_dir(sillytavern_dir: Path, user_handle: str) -> Path:
    """Resolve the active SillyTavern user data folder from the configured root path.

    Handles both standard multi-user installs (`<root>/data/<user_handle>`) and
    legacy/direct data paths where `characters` and `chats` live directly inside
    the configured folder or `<root>/public`.

    Args:
        sillytavern_dir: Path provided in `SILLYTAVERN_DIR`.
        user_handle: SillyTavern user folder name (default `default-user`).

    Returns:
        Path to the directory containing `characters/`, `chats/`, and `settings.json`.
    """
    # Standard modern SillyTavern layout: <root>/data/<user_handle>
    candidate = sillytavern_dir / "data" / user_handle
    if candidate.is_dir():
        return candidate

    # Direct user data directory layout (if user pointed straight to data/default-user)
    if (sillytavern_dir / "characters").is_dir() or (sillytavern_dir / "chats").is_dir():
        return sillytavern_dir

    # Legacy SillyTavern layout: <root>/public
    legacy_public = sillytavern_dir / "public"
    if (legacy_public / "characters").is_dir() or (legacy_public / "chats").is_dir():
        return legacy_public

    # Fall back to the standard expected path so error messages stay clear
    return candidate


def load_config(
    env_file: Path | None = None,
    sillytavern_dir_override: str | None = None,
    user_override: str | None = None,
    output_override: str | None = None,
    host_override: str | None = None,
    port_override: int | None = None,
) -> VisualizerConfig:
    """Load configuration from `.env`, environment variables, and CLI overrides.

    Precedence order (highest to lowest):
    CLI overrides > `.env` file > existing process environment > built-in defaults.

    Args:
        env_file: Optional path to a `.env` file. Defaults to `<project_root>/.env`.
        sillytavern_dir_override: Optional CLI override for SillyTavern directory.
        user_override: Optional CLI override for SillyTavern user handle.
        output_override: Optional CLI override for standalone HTML output path.
        host_override: Optional CLI override for web server bind host.
        port_override: Optional CLI override for web server port.

    Returns:
        Populated `VisualizerConfig` instance.
    """
    project_root = Path(__file__).resolve().parent.parent
    resolved_env_path = env_file if env_file is not None else (project_root / ".env")
    env_values = parse_env_file(resolved_env_path)

    def get_setting(name: str, default: str) -> str:
        # Prefer explicit .env file over ambient shell variables so project config is predictable
        if name in env_values and env_values[name] != "":
            return env_values[name]
        return os.environ.get(name, default)

    st_dir_str = sillytavern_dir_override or get_setting("SILLYTAVERN_DIR", "")
    if not st_dir_str:
        raise ValueError(
            "SILLYTAVERN_DIR is not configured. Set it in .env or pass --st-dir."
        )

    st_dir = Path(st_dir_str).expanduser()
    user_handle = user_override or get_setting("SILLYTAVERN_USER", "default-user")
    user_data_dir = resolve_user_data_dir(st_dir, user_handle)

    output_str = output_override or get_setting("OUTPUT_HTML", "output/sillytavern_dashboard.html")
    output_path = Path(output_str)
    if not output_path.is_absolute():
        output_path = project_root / output_path

    server_host = host_override or get_setting("SERVER_HOST", "127.0.0.1")
    port_raw = str(port_override) if port_override is not None else get_setting("SERVER_PORT", "8765")
    try:
        server_port = int(port_raw)
    except ValueError as exc:
        raise ValueError(f"Invalid SERVER_PORT value: {port_raw!r}") from exc

    return VisualizerConfig(
        sillytavern_dir=st_dir,
        user_handle=user_handle,
        user_data_dir=user_data_dir,
        output_html=output_path,
        server_host=server_host,
        server_port=server_port,
        project_root=project_root,
    )
