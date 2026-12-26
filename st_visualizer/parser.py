"""Fast SillyTavern data scanner and parser.

Reads character cards (PNG `ccv3`/`chara` metadata via chunk seeking without
decoding pixel data), solo chats, group chats, user personas, tags, and
world info/lorebooks from a SillyTavern user data directory.
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import re
import struct
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# Fast month lookup for SillyTavern's moment.js `LL LT` send_date format
_MONTH_MAP: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

# Example: "November 17, 2025 3:56am" or "January 14, 2024 12:25 PM"
_RE_SEND_DATE = re.compile(
    r"^\s*([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?\s*$"
)

# Example: "2024-1-14@00h25m23s" or "2023-9-11 @22h 53m 48s 160ms"
_RE_ST_CREATE_DATE = re.compile(
    r"(\d{4})-(\d{1,2})-(\d{1,2})\s*@\s*(\d{1,2})h\s*(\d{1,2})m\s*(\d{1,2})s"
)

# Example: "2024-01-14T00:25:23.123Z" or "2024-01-14 00:25:23"
_RE_ISO_DATE = re.compile(
    r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?)?"
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MIN_VALID_YEAR = 2018
_MAX_VALID_YEAR = datetime.now().year + 2


def _safe_datetime(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime | None:
    """Construct a datetime safely, rejecting out-of-range dates."""
    if not (_MIN_VALID_YEAR <= year <= _MAX_VALID_YEAR):
        return None
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def parse_st_datetime(value: Any) -> datetime | None:
    """Parse any SillyTavern timestamp format into a local naive `datetime`.

    Supports moment.js `LL LT` strings, SillyTavern `YYYY-M-D @HHh MMm SSs`
    strings, ISO-8601 strings, and Unix epoch seconds or milliseconds.

    Args:
        value: Raw timestamp value from JSON, JSONL, or filename.

    Returns:
        Parsed `datetime` or `None` if unparseable or out of range.
    """
    if value is None or value == "":
        return None

    # Numeric Unix timestamp (milliseconds or seconds)
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts <= 0:
            return None
        if ts > 1e11:
            ts /= 1000.0
        try:
            dt = datetime.fromtimestamp(ts)
            return dt if _MIN_VALID_YEAR <= dt.year <= _MAX_VALID_YEAR else None
        except (OverflowError, OSError, ValueError):
            return None

    if not isinstance(value, str):
        return None

    s = value.strip()
    if not s:
        return None

    # Pure digit string timestamp
    if s.isdigit():
        return parse_st_datetime(int(s))

    # 1. SillyTavern standard message send_date: "November 17, 2025 3:56am"
    m = _RE_SEND_DATE.match(s)
    if m:
        month = _MONTH_MAP.get(m.group(1).lower())
        if month:
            day = int(m.group(2))
            year = int(m.group(3))
            hour = int(m.group(4))
            minute = int(m.group(5))
            second = int(m.group(6) or 0)
            ampm = m.group(7)
            if ampm:
                ampm_l = ampm.lower()
                if ampm_l == "pm" and hour < 12:
                    hour += 12
                elif ampm_l == "am" and hour == 12:
                    hour = 0
            return _safe_datetime(year, month, day, hour, minute, second)

    # 2. SillyTavern create_date / filename timestamp: "2024-1-14 @00h 25m 20s 979ms"
    m = _RE_ST_CREATE_DATE.search(s)
    if m:
        return _safe_datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)), int(m.group(6)),
        )

    # 3. ISO-8601 / SQL date strings
    m = _RE_ISO_DATE.match(s)
    if m:
        return _safe_datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0),
        )

    return None


def _read_png_chara_json(png_path: Path) -> dict[str, Any] | None:
    """Extract embedded `ccv3` or `chara` JSON metadata from a PNG file.

    Uses chunk-length seeking to skip pixel `IDAT` chunks without loading image
    bytes into memory, keeping scans across thousands of cards fast.

    Args:
        png_path: Path to a character card PNG file.

    Returns:
        Decoded metadata dictionary, or `None` if no valid metadata chunk exists.
    """
    candidates: dict[str, bytes] = {}
    try:
        with png_path.open("rb") as f:
            if f.read(8) != _PNG_SIGNATURE:
                return None
            while True:
                header = f.read(8)
                if len(header) < 8:
                    break
                length, ctype = struct.unpack(">I4s", header)
                if ctype == b"tEXt":
                    payload = f.read(length)
                    f.seek(4, os.SEEK_CUR)  # Skip CRC
                    sep = payload.find(b"\x00")
                    if sep != -1:
                        key = payload[:sep].decode("latin1", errors="ignore").lower()
                        if key in ("chara", "ccv3"):
                            candidates[key] = payload[sep + 1 :]
                elif ctype == b"IEND":
                    break
                else:
                    # Skip chunk body + 4-byte CRC without reading bytes
                    f.seek(length + 4, os.SEEK_CUR)
    except OSError:
        return None

    # Prefer V3 chunk when both ccv3 and chara exist
    raw_b64 = candidates.get("ccv3") or candidates.get("chara")
    if not raw_b64:
        return None

    try:
        decoded = base64.b64decode(raw_b64)
        obj = json.loads(decoded.decode("utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _text_metrics(text: Any) -> tuple[int, int]:
    """Return `(char_count, utf8_byte_count)` for a string-like field."""
    if not isinstance(text, str) or not text:
        return 0, 0
    return len(text), len(text.encode("utf-8"))


@dataclass
class CharacterRecord:
    """Combined card metadata and aggregated chat metrics for one character."""

    key: str  # File stem (matches chats/<key>/ folder name)
    filename: str  # e.g. "Aria.png" (empty if card PNG was deleted)
    name: str
    has_card: bool = False
    has_thumbnail: bool = False
    png_bytes: int = 0
    added_dt: datetime | None = None
    added_source: str = ""  # "card_meta" or "file_stat"
    spec: str = "unknown"
    creator: str = ""
    fav: bool = False
    tags: list[str] = field(default_factory=list)
    lore_entries: int = 0
    alt_greetings_count: int = 0
    def_chars: int = 0
    def_bytes: int = 0
    def_breakdown: dict[str, int] = field(default_factory=dict)

    # Chat metrics
    chats_count: int = 0
    disk_bytes: int = 0
    msg_total: int = 0
    msg_user: int = 0
    msg_bot: int = 0
    chars_total: int = 0
    chars_user: int = 0
    chars_bot: int = 0
    bytes_total: int = 0
    bytes_user: int = 0
    bytes_bot: int = 0
    words_total: int = 0
    words_user: int = 0
    words_bot: int = 0
    swipes_total: int = 0
    swipes_chars: int = 0
    swipes_bytes: int = 0
    first_chat_dt: datetime | None = None
    last_chat_dt: datetime | None = None
    # Monthly activity map: "YYYY-MM" -> [msgs, chars, bytes, user_chars, bot_chars]
    monthly: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0, 0, 0]))
    # Individual chat session summaries for drill-down view
    sessions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class GroupRecord:
    """Aggregated metadata and chat metrics for one SillyTavern group."""

    group_id: str
    name: str
    members: list[str] = field(default_factory=list)
    added_dt: datetime | None = None
    chats_count: int = 0
    disk_bytes: int = 0
    msg_total: int = 0
    msg_user: int = 0
    msg_bot: int = 0
    chars_total: int = 0
    chars_user: int = 0
    chars_bot: int = 0
    bytes_total: int = 0
    bytes_user: int = 0
    bytes_bot: int = 0
    words_total: int = 0
    swipes_total: int = 0
    last_chat_dt: datetime | None = None
    member_stats: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0]))


@dataclass
class PersonaRecord:
    """Aggregated usage stats for a user persona / user_name."""

    name: str
    avatar_file: str = ""
    defined_in_settings: bool = False
    description_chars: int = 0
    msg_count: int = 0
    chars: int = 0
    bytes_utf8: int = 0
    words: int = 0
    solo_msgs: int = 0
    group_msgs: int = 0
    characters_chatted: set[str] = field(default_factory=set)
    first_dt: datetime | None = None
    last_dt: datetime | None = None
    monthly: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0]))


@dataclass
class ParsedSillyTavernData:
    """Complete raw parsed output ready for analytics aggregation."""

    user_data_dir: str
    user_handle: str
    scanned_at: str
    scan_duration_sec: float
    characters: dict[str, CharacterRecord]
    groups: dict[str, GroupRecord]
    personas: dict[str, PersonaRecord]
    # Daily timeline: "YYYY-MM-DD" -> dict of counters
    daily_activity: dict[str, list[int]]
    # Daily cards added: "YYYY-MM-DD" -> count
    daily_cards_added: dict[str, int]
    # Daily chats started: "YYYY-MM-DD" -> [solo_started, group_started]
    daily_chats_started: dict[str, list[int]]
    # Weekday (0=Mon..6=Sun) x Hour (0..23) -> [user_msgs, bot_msgs, user_chars, bot_chars, user_bytes, bot_bytes]
    weekday_hour: list[list[list[int]]]
    worlds_summary: dict[str, Any]
    tag_colors: dict[str, str]
    parse_warnings: list[str]


def _parse_settings(user_data_dir: Path) -> tuple[
    dict[str, list[str]],
    dict[str, str],
    dict[str, PersonaRecord],
]:
    """Read SillyTavern `settings.json` for user-assigned tags and defined personas.

    Args:
        user_data_dir: Path to `data/<user>`.

    Returns:
        Tuple of `(char_file_to_tags, tag_colors, defined_personas_by_name)`.
    """
    char_file_to_tags: dict[str, list[str]] = defaultdict(list)
    tag_colors: dict[str, str] = {}
    personas: dict[str, PersonaRecord] = {}

    settings_path = user_data_dir / "settings.json"
    if not settings_path.is_file():
        return char_file_to_tags, tag_colors, personas

    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return char_file_to_tags, tag_colors, personas

    # 1. Tags & tag_map
    tag_id_to_name: dict[str, str] = {}
    raw_tags = settings.get("tags")
    if isinstance(raw_tags, list):
        for t in raw_tags:
            if isinstance(t, dict) and t.get("id") and t.get("name"):
                tid = str(t["id"])
                tname = str(t["name"]).strip()
                if tname:
                    tag_id_to_name[tid] = tname
                    color = t.get("color") or ""
                    if color and color != "rgba(16, 16, 16, 1)":
                        tag_colors[tname] = color

    raw_tag_map = settings.get("tag_map")
    if isinstance(raw_tag_map, dict):
        for char_file, tag_ids in raw_tag_map.items():
            if not isinstance(tag_ids, list):
                continue
            names = [tag_id_to_name[str(tid)] for tid in tag_ids if str(tid) in tag_id_to_name]
            if names:
                char_file_to_tags[char_file] = names

    # 2. Personas from power_user.personas (maps avatar_filename -> persona_display_name)
    pu = settings.get("power_user")
    if isinstance(pu, dict):
        raw_personas = pu.get("personas")
        raw_descs = pu.get("persona_descriptions") or {}
        thumb_p_dir = user_data_dir / "thumbnails" / "persona"
        user_av_dir = user_data_dir / "User Avatars"
        if isinstance(raw_personas, dict):
            for avatar_file, pname in raw_personas.items():
                clean_name = str(pname).strip() if pname else Path(avatar_file).stem
                if not clean_name:
                    continue
                desc_info = raw_descs.get(avatar_file) if isinstance(raw_descs, dict) else None
                desc_text = desc_info.get("description", "") if isinstance(desc_info, dict) else ""
                # Only attach avatar_file if the image exists on disk to avoid 404s in live mode
                av_name = str(avatar_file)
                av_exists = (thumb_p_dir / av_name).is_file() or (user_av_dir / av_name).is_file()
                if clean_name not in personas:
                    personas[clean_name] = PersonaRecord(
                        name=clean_name,
                        avatar_file=av_name if av_exists else "",
                        defined_in_settings=True,
                        description_chars=len(desc_text) if isinstance(desc_text, str) else 0,
                    )

    return char_file_to_tags, tag_colors, personas


def _parse_character_cards(
    user_data_dir: Path,
    char_file_to_tags: dict[str, list[str]],
    warnings: list[str],
) -> tuple[dict[str, CharacterRecord], dict[str, int]]:
    """Scan top-level PNG character cards in `characters/` and extract metadata.

    Args:
        user_data_dir: Path to `data/<user>`.
        char_file_to_tags: Mapping from PNG filename to SillyTavern user tags.
        warnings: Mutable list to record non-fatal parse warnings.

    Returns:
        Tuple of `(characters_by_stem, daily_cards_added)`.
    """
    characters: dict[str, CharacterRecord] = {}
    daily_cards_added: dict[str, int] = defaultdict(int)

    chars_dir = user_data_dir / "characters"
    thumb_dir = user_data_dir / "thumbnails" / "avatar"
    existing_thumbs = (
        {p.name for p in thumb_dir.iterdir() if p.is_file()}
        if thumb_dir.is_dir()
        else set()
    )

    if not chars_dir.is_dir():
        warnings.append(f"Characters directory not found: {chars_dir}")
        return characters, daily_cards_added

    png_entries = [
        entry for entry in os.scandir(chars_dir)
        if entry.is_file() and entry.name.lower().endswith(".png")
    ]

    def _parse_single_card(entry: os.DirEntry[str]) -> CharacterRecord:
        png_path = Path(entry.path)
        stem = png_path.stem
        stat = entry.stat()
        meta = _read_png_chara_json(png_path)

        data_block = meta.get("data") if isinstance(meta, dict) and isinstance(meta.get("data"), dict) else {}
        top_block = meta if isinstance(meta, dict) else {}

        # Display name
        name = (
            (data_block.get("name") if isinstance(data_block.get("name"), str) else "")
            or (top_block.get("name") if isinstance(top_block.get("name"), str) else "")
            or stem
        ).strip() or stem

        # Spec version
        raw_spec = str(top_block.get("spec") or "").lower()
        raw_spec_ver = str(top_block.get("spec_version") or "")
        if "v3" in raw_spec or raw_spec_ver.startswith("3"):
            spec = "V3"
        elif "v2" in raw_spec or raw_spec_ver.startswith("2") or bool(data_block):
            spec = "V2"
        elif meta:
            spec = "V1"
        else:
            spec = "None"

        # Creator
        creator = (
            (data_block.get("creator") if isinstance(data_block.get("creator"), str) else "")
            or (top_block.get("creator") if isinstance(top_block.get("creator"), str) else "")
        ).strip()

        # Favorite flag
        ext = data_block.get("extensions") if isinstance(data_block.get("extensions"), dict) else {}
        raw_fav = top_block.get("fav", ext.get("fav", False))
        fav = raw_fav is True or (isinstance(raw_fav, str) and raw_fav.lower() == "true")

        # Merge embedded PNG tags with SillyTavern settings.json tags (case-insensitive dedupe)
        merged_tags: list[str] = []
        seen_tags: set[str] = set()
        for source_tags in (
            char_file_to_tags.get(entry.name, []),
            data_block.get("tags") if isinstance(data_block.get("tags"), list) else [],
            top_block.get("tags") if isinstance(top_block.get("tags"), list) else [],
        ):
            for t in source_tags:
                if isinstance(t, str):
                    clean_t = t.strip()
                    if clean_t and clean_t.lower() not in seen_tags:
                        seen_tags.add(clean_t.lower())
                        merged_tags.append(clean_t)

        # Embedded lorebook / character_book entries
        lore_entries = 0
        char_book = data_block.get("character_book") or top_block.get("character_book")
        if isinstance(char_book, dict):
            entries = char_book.get("entries")
            if isinstance(entries, (list, dict)):
                lore_entries = len(entries)

        # Card definition text size breakdown
        def get_field(field_name: str) -> str:
            val = data_block.get(field_name)
            if isinstance(val, str) and val:
                return val
            val = top_block.get(field_name)
            return val if isinstance(val, str) else ""

        alt_greetings_raw = data_block.get("alternate_greetings")
        alt_greetings_list = [g for g in alt_greetings_raw if isinstance(g, str)] if isinstance(alt_greetings_raw, list) else []
        alt_greetings_text = "".join(alt_greetings_list)

        fields_map = {
            "description": get_field("description"),
            "personality": get_field("personality"),
            "scenario": get_field("scenario"),
            "first_mes": get_field("first_mes"),
            "mes_example": get_field("mes_example"),
            "system_prompt": get_field("system_prompt"),
            "post_history": get_field("post_history_instructions"),
            "alt_greetings": alt_greetings_text,
            "creator_notes": get_field("creator_notes") or get_field("creatorcomment"),
        }

        def_breakdown: dict[str, int] = {}
        def_chars = 0
        def_bytes = 0
        for fname, fval in fields_map.items():
            fc, fb = _text_metrics(fval)
            if fc > 0:
                def_breakdown[fname] = fc
            def_chars += fc
            def_bytes += fb

        # Date added: prefer embedded card create_date, fall back to earliest file timestamp
        added_dt = parse_st_datetime(
            top_block.get("create_date") or data_block.get("create_date")
        )
        added_source = "card_meta"
        if added_dt is None:
            added_dt = parse_st_datetime(min(stat.st_ctime, stat.st_mtime))
            added_source = "file_stat"

        return CharacterRecord(
            key=stem,
            filename=entry.name,
            name=name,
            has_card=True,
            has_thumbnail=entry.name in existing_thumbs,
            png_bytes=stat.st_size,
            added_dt=added_dt,
            added_source=added_source,
            spec=spec,
            creator=creator,
            fav=fav,
            tags=merged_tags,
            lore_entries=lore_entries,
            alt_greetings_count=len(alt_greetings_list),
            def_chars=def_chars,
            def_bytes=def_bytes,
            def_breakdown=def_breakdown,
        )

    # Parallel I/O speeds up scanning thousands of PNG headers significantly on Windows
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for rec in pool.map(_parse_single_card, png_entries):
            characters[rec.key] = rec
            if rec.added_dt is not None:
                daily_cards_added[rec.added_dt.strftime("%Y-%m-%d")] += 1

    return characters, daily_cards_added


def _parse_worlds(user_data_dir: Path) -> dict[str, Any]:
    """Scan standalone World Info / Lorebook JSON files in `worlds/`.

    Args:
        user_data_dir: Path to `data/<user>`.

    Returns:
        Summary dictionary with counts, disk bytes, total entries, and top worlds.
    """
    worlds_dir = user_data_dir / "worlds"
    if not worlds_dir.is_dir():
        return {"count": 0, "total_bytes": 0, "total_entries": 0, "top_worlds": []}

    count = 0
    total_bytes = 0
    total_entries = 0
    world_rows: list[dict[str, Any]] = []

    for entry in os.scandir(worlds_dir):
        if not entry.is_file() or not entry.name.lower().endswith(".json"):
            continue
        count += 1
        fsize = entry.stat().st_size
        total_bytes += fsize
        entry_count = 0
        content_chars = 0
        try:
            obj = json.loads(Path(entry.path).read_text(encoding="utf-8", errors="replace"))
            entries = obj.get("entries") if isinstance(obj, dict) else None
            if isinstance(entries, dict):
                entry_count = len(entries)
                for ev in entries.values():
                    if isinstance(ev, dict) and isinstance(ev.get("content"), str):
                        content_chars += len(ev["content"])
            elif isinstance(entries, list):
                entry_count = len(entries)
                for ev in entries:
                    if isinstance(ev, dict) and isinstance(ev.get("content"), str):
                        content_chars += len(ev["content"])
        except Exception:
            pass

        total_entries += entry_count
        world_rows.append({
            "name": Path(entry.name).stem,
            "entries": entry_count,
            "chars": content_chars,
            "bytes": fsize,
        })

    world_rows.sort(key=lambda r: (r["entries"], r["bytes"]), reverse=True)
    return {
        "count": count,
        "total_bytes": total_bytes,
        "total_entries": total_entries,
        "top_worlds": world_rows[:25],
    }


def _iter_chat_messages(chat_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read a SillyTavern `.jsonl` or legacy `.json` chat file.

    Args:
        chat_path: Path to the chat file.

    Returns:
        Tuple of `(header_dict, message_dicts)`.
    """
    header: dict[str, Any] = {}
    messages: list[dict[str, Any]] = []

    if chat_path.suffix.lower() == ".jsonl":
        try:
            with chat_path.open("r", encoding="utf-8", errors="replace") as f:
                for line_idx, raw_line in enumerate(f):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    # Line 0 without `mes` is the chat header
                    if line_idx == 0 and "mes" not in obj:
                        header = obj
                    else:
                        messages.append(obj)
        except OSError:
            pass
    elif chat_path.suffix.lower() == ".json":
        try:
            raw = json.loads(chat_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, list) and raw:
                if isinstance(raw[0], dict) and "mes" not in raw[0]:
                    header = raw[0]
                    messages = [m for m in raw[1:] if isinstance(m, dict)]
                else:
                    messages = [m for m in raw if isinstance(m, dict)]
        except Exception:
            pass

    return header, messages


def _update_persona(
    personas: dict[str, PersonaRecord],
    persona_name: str,
    chars: int,
    utf8_bytes: int,
    words: int,
    dt: datetime | None,
    char_key: str | None,
    is_group: bool,
) -> None:
    """Record one user message under a PersonaRecord."""
    clean = (persona_name or "User").strip() or "User"
    rec = personas.get(clean)
    if rec is None:
        rec = PersonaRecord(name=clean)
        personas[clean] = rec

    rec.msg_count += 1
    rec.chars += chars
    rec.bytes_utf8 += utf8_bytes
    rec.words += words
    if is_group:
        rec.group_msgs += 1
    else:
        rec.solo_msgs += 1
    if char_key:
        rec.characters_chatted.add(char_key)
    if dt is not None:
        if rec.first_dt is None or dt < rec.first_dt:
            rec.first_dt = dt
        if rec.last_dt is None or dt > rec.last_dt:
            rec.last_dt = dt
        ym = dt.strftime("%Y-%m")
        bucket = rec.monthly[ym]
        bucket[0] += 1
        bucket[1] += chars
        bucket[2] += utf8_bytes


def scan_sillytavern(user_data_dir: Path, user_handle: str = "default-user") -> ParsedSillyTavernData:
    """Scan all SillyTavern character cards, chats, groups, personas, and worlds.

    Args:
        user_data_dir: Resolved path to SillyTavern's `data/<user>` directory.
        user_handle: Active user profile handle name.

    Returns:
        `ParsedSillyTavernData` containing all raw parsed structures.
    """
    t0 = time.perf_counter()
    warnings: list[str] = []

    if not user_data_dir.is_dir():
        raise FileNotFoundError(
            f"SillyTavern user data directory does not exist: {user_data_dir}"
        )

    # 1. Settings (tags & personas)
    char_file_to_tags, tag_colors, personas = _parse_settings(user_data_dir)

    # 2. Character cards (PNG chunk scan)
    characters, daily_cards_added = _parse_character_cards(
        user_data_dir, char_file_to_tags, warnings
    )

    # Shared timeline & heatmap accumulators
    # Daily bucket layout:
    # [0] user_msgs, [1] bot_msgs, [2] group_msgs,
    # [3] user_chars, [4] bot_chars, [5] group_chars,
    # [6] user_bytes, [7] bot_bytes, [8] group_bytes,
    # [9] user_words, [10] bot_words, [11] swipes
    daily_activity: dict[str, list[int]] = defaultdict(lambda: [0] * 12)
    daily_chats_started: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    # 7 weekdays (0=Mon..6=Sun) x 24 hours -> [user_msgs, bot_msgs, user_chars, bot_chars, user_bytes, bot_bytes]
    weekday_hour: list[list[list[int]]] = [[[0] * 6 for _ in range(24)] for _ in range(7)]

    # 3. Solo chats
    chats_dir = user_data_dir / "chats"
    if chats_dir.is_dir():
        for char_entry in os.scandir(chats_dir):
            if not char_entry.is_dir():
                continue

            char_key = char_entry.name
            char_rec = characters.get(char_key)
            if char_rec is None:
                # Chat history exists for a deleted or renamed character card
                char_rec = CharacterRecord(
                    key=char_key,
                    filename="",
                    name=char_key,
                    has_card=False,
                )
                characters[char_key] = char_rec

            for chat_entry in os.scandir(char_entry.path):
                if not chat_entry.is_file():
                    continue
                lower_name = chat_entry.name.lower()
                if not (lower_name.endswith(".jsonl") or lower_name.endswith(".json")):
                    continue

                chat_path = Path(chat_entry.path)
                file_stat = chat_entry.stat()
                disk_bytes = file_stat.st_size
                header, messages = _iter_chat_messages(chat_path)

                char_rec.chats_count += 1
                char_rec.disk_bytes += disk_bytes

                # Update display name from header if card was deleted
                if not char_rec.has_card and isinstance(header.get("character_name"), str) and header["character_name"].strip():
                    char_rec.name = header["character_name"].strip()

                header_user = str(header.get("user_name") or "").strip()
                chat_dt = (
                    parse_st_datetime(header.get("create_date"))
                    or parse_st_datetime(chat_path.stem)
                    or parse_st_datetime(file_stat.st_mtime)
                )

                sess_msgs = 0
                sess_user_msgs = 0
                sess_bot_msgs = 0
                sess_chars = 0
                sess_bytes = 0
                sess_first_dt: datetime | None = chat_dt
                sess_last_dt: datetime | None = chat_dt
                sess_personas: dict[str, int] = defaultdict(int)

                for msg in messages:
                    is_system = bool(msg.get("is_system"))
                    is_user = bool(msg.get("is_user"))
                    # Skip hidden/system banners from user vs character metrics
                    if is_system and not is_user:
                        continue

                    mes = msg.get("mes")
                    if not isinstance(mes, str):
                        mes = ""

                    c_len = len(mes)
                    b_len = len(mes.encode("utf-8"))
                    w_len = len(mes.split()) if mes else 0

                    # Count extra swipes (regenerations) beyond the active reply
                    swipes_list = msg.get("swipes")
                    swipe_extras = 0
                    swipe_extra_chars = 0
                    swipe_extra_bytes = 0
                    if isinstance(swipes_list, list) and len(swipes_list) > 1:
                        swipe_extras = len(swipes_list) - 1
                        active_idx = msg.get("swipe_id")
                        for idx, sw in enumerate(swipes_list):
                            if idx == active_idx or not isinstance(sw, str):
                                continue
                            swipe_extra_chars += len(sw)
                            swipe_extra_bytes += len(sw.encode("utf-8"))

                    msg_dt = parse_st_datetime(msg.get("send_date")) or chat_dt

                    sess_msgs += 1
                    sess_chars += c_len
                    sess_bytes += b_len

                    char_rec.msg_total += 1
                    char_rec.chars_total += c_len
                    char_rec.bytes_total += b_len
                    char_rec.words_total += w_len
                    char_rec.swipes_total += swipe_extras
                    char_rec.swipes_chars += swipe_extra_chars
                    char_rec.swipes_bytes += swipe_extra_bytes

                    if is_user:
                        sess_user_msgs += 1
                        char_rec.msg_user += 1
                        char_rec.chars_user += c_len
                        char_rec.bytes_user += b_len
                        char_rec.words_user += w_len

                        pname = str(msg.get("name") or header_user or "User").strip() or "User"
                        sess_personas[pname] += 1
                        _update_persona(
                            personas, pname, c_len, b_len, w_len, msg_dt, char_key, is_group=False
                        )
                    else:
                        sess_bot_msgs += 1
                        char_rec.msg_bot += 1
                        char_rec.chars_bot += c_len
                        char_rec.bytes_bot += b_len
                        char_rec.words_bot += w_len

                    if msg_dt is not None:
                        if sess_first_dt is None or msg_dt < sess_first_dt:
                            sess_first_dt = msg_dt
                        if sess_last_dt is None or msg_dt > sess_last_dt:
                            sess_last_dt = msg_dt

                        day_key = msg_dt.strftime("%Y-%m-%d")
                        db = daily_activity[day_key]
                        if is_user:
                            db[0] += 1
                            db[3] += c_len
                            db[6] += b_len
                            db[9] += w_len
                        else:
                            db[1] += 1
                            db[4] += c_len
                            db[7] += b_len
                            db[10] += w_len
                        db[11] += swipe_extras

                        wh = weekday_hour[msg_dt.weekday()][msg_dt.hour]
                        if is_user:
                            wh[0] += 1
                            wh[2] += c_len
                            wh[4] += b_len
                        else:
                            wh[1] += 1
                            wh[3] += c_len
                            wh[5] += b_len

                        ym = msg_dt.strftime("%Y-%m")
                        mb = char_rec.monthly[ym]
                        mb[0] += 1
                        mb[1] += c_len
                        mb[2] += b_len
                        if is_user:
                            mb[3] += c_len
                        else:
                            mb[4] += c_len

                # Track chat start date on timeline
                start_dt = sess_first_dt or chat_dt
                if start_dt is not None:
                    daily_chats_started[start_dt.strftime("%Y-%m-%d")][0] += 1
                    if char_rec.first_chat_dt is None or start_dt < char_rec.first_chat_dt:
                        char_rec.first_chat_dt = start_dt
                if sess_last_dt is not None:
                    if char_rec.last_chat_dt is None or sess_last_dt > char_rec.last_chat_dt:
                        char_rec.last_chat_dt = sess_last_dt

                primary_persona = (
                    max(sess_personas.items(), key=lambda kv: kv[1])[0]
                    if sess_personas
                    else (header_user or "")
                )
                char_rec.sessions.append({
                    "file": chat_path.stem,
                    "date": start_dt.strftime("%Y-%m-%d") if start_dt else "",
                    "last": sess_last_dt.strftime("%Y-%m-%d") if sess_last_dt else "",
                    "msgs": sess_msgs,
                    "u_msgs": sess_user_msgs,
                    "b_msgs": sess_bot_msgs,
                    "chars": sess_chars,
                    "bytes": sess_bytes,
                    "disk": disk_bytes,
                    "persona": primary_persona,
                })
    else:
        warnings.append(f"Chats directory not found: {chats_dir}")

    # 4. Groups and Group Chats
    groups: dict[str, GroupRecord] = {}
    chat_id_to_group_id: dict[str, str] = {}

    groups_dir = user_data_dir / "groups"
    if groups_dir.is_dir():
        for entry in os.scandir(groups_dir):
            if not entry.is_file() or not entry.name.lower().endswith(".json"):
                continue
            try:
                gobj = json.loads(Path(entry.path).read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(gobj, dict):
                continue

            gid = str(gobj.get("id") or Path(entry.name).stem)
            gname = str(gobj.get("name") or gid).strip() or gid
            members_raw = gobj.get("members") if isinstance(gobj.get("members"), list) else []
            members = [Path(str(m)).stem for m in members_raw if isinstance(m, str)]
            g_added = parse_st_datetime(gobj.get("date_added") or gobj.get("create_date"))

            groups[gid] = GroupRecord(
                group_id=gid,
                name=gname,
                members=members,
                added_dt=g_added,
            )

            # Map group chat IDs back to this group
            for cid in (gobj.get("chats") or []):
                if isinstance(cid, str) and cid:
                    chat_id_to_group_id[cid] = gid
            if isinstance(gobj.get("chat_id"), str) and gobj["chat_id"]:
                chat_id_to_group_id[gobj["chat_id"]] = gid

    gchats_dir = user_data_dir / "group chats"
    if gchats_dir.is_dir():
        for entry in os.scandir(gchats_dir):
            if not entry.is_file():
                continue
            lower_name = entry.name.lower()
            if not (lower_name.endswith(".jsonl") or lower_name.endswith(".json")):
                continue

            gpath = Path(entry.path)
            fstat = entry.stat()
            disk_bytes = fstat.st_size
            cid = gpath.stem
            gid = chat_id_to_group_id.get(cid, f"unlinked:{cid}")
            grec = groups.get(gid)
            if grec is None:
                grec = GroupRecord(group_id=gid, name=f"Archived Group ({cid[:16]})")
                groups[gid] = grec

            header, messages = _iter_chat_messages(gpath)
            grec.chats_count += 1
            grec.disk_bytes += disk_bytes

            chat_dt = parse_st_datetime(header.get("create_date")) or parse_st_datetime(fstat.st_mtime)
            first_msg_dt: datetime | None = None

            for msg in messages:
                is_system = bool(msg.get("is_system"))
                is_user = bool(msg.get("is_user"))
                if is_system and not is_user:
                    continue

                mes = msg.get("mes")
                if not isinstance(mes, str):
                    mes = ""
                c_len = len(mes)
                b_len = len(mes.encode("utf-8"))
                w_len = len(mes.split()) if mes else 0

                swipes_list = msg.get("swipes")
                swipe_extras = (len(swipes_list) - 1) if isinstance(swipes_list, list) and len(swipes_list) > 1 else 0
                msg_dt = parse_st_datetime(msg.get("send_date")) or chat_dt

                grec.msg_total += 1
                grec.chars_total += c_len
                grec.bytes_total += b_len
                grec.words_total += w_len
                grec.swipes_total += swipe_extras

                speaker = str(msg.get("name") or ("User" if is_user else "Character")).strip() or "Unknown"
                ms = grec.member_stats[speaker]
                ms[0] += 1
                ms[1] += c_len
                ms[2] += b_len

                if is_user:
                    grec.msg_user += 1
                    grec.chars_user += c_len
                    grec.bytes_user += b_len
                    _update_persona(
                        personas, speaker, c_len, b_len, w_len, msg_dt, None, is_group=True
                    )
                else:
                    grec.msg_bot += 1
                    grec.chars_bot += c_len
                    grec.bytes_bot += b_len

                if msg_dt is not None:
                    if first_msg_dt is None or msg_dt < first_msg_dt:
                        first_msg_dt = msg_dt
                    if grec.last_chat_dt is None or msg_dt > grec.last_chat_dt:
                        grec.last_chat_dt = msg_dt

                    day_key = msg_dt.strftime("%Y-%m-%d")
                    db = daily_activity[day_key]
                    db[2] += 1
                    db[5] += c_len
                    db[8] += b_len
                    if is_user:
                        db[0] += 1
                        db[3] += c_len
                        db[6] += b_len
                        db[9] += w_len
                    else:
                        db[1] += 1
                        db[4] += c_len
                        db[7] += b_len
                        db[10] += w_len
                    db[11] += swipe_extras

                    wh = weekday_hour[msg_dt.weekday()][msg_dt.hour]
                    if is_user:
                        wh[0] += 1
                        wh[2] += c_len
                        wh[4] += b_len
                    else:
                        wh[1] += 1
                        wh[3] += c_len
                        wh[5] += b_len

            gstart = first_msg_dt or chat_dt
            if gstart is not None:
                daily_chats_started[gstart.strftime("%Y-%m-%d")][1] += 1

    # 5. World Info / Lorebooks
    worlds_summary = _parse_worlds(user_data_dir)

    elapsed = round(time.perf_counter() - t0, 2)
    return ParsedSillyTavernData(
        user_data_dir=str(user_data_dir),
        user_handle=user_handle,
        scanned_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        scan_duration_sec=elapsed,
        characters=characters,
        groups=groups,
        personas=personas,
        daily_activity=dict(daily_activity),
        daily_cards_added=dict(daily_cards_added),
        daily_chats_started=dict(daily_chats_started),
        weekday_hour=weekday_hour,
        worlds_summary=worlds_summary,
        tag_colors=tag_colors,
        parse_warnings=warnings,
    )
