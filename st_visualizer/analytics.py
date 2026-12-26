"""Analytics aggregator for SillyTavern Visualizer.

Transforms `ParsedSillyTavernData` into a compact, chart-ready JSON dictionary
consumed identically by both the standalone HTML dashboard and the live server.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .parser import ParsedSillyTavernData


def build_analytics_payload(parsed: ParsedSillyTavernData) -> dict[str, Any]:
    """Aggregate parsed SillyTavern records into a frontend-ready JSON payload.

    Args:
        parsed: Raw output from `scan_sillytavern`.

    Returns:
        JSON-serializable dictionary powering all Plotly charts, heatmaps,
        tables, and per-character drill-down modals.
    """
    all_chars = list(parsed.characters.values())
    card_chars = [c for c in all_chars if c.has_card]
    chatted_chars = [c for c in all_chars if c.msg_total > 0]
    active_cards = [c for c in card_chars if c.msg_total > 0]
    # "Truly chatted" = user actually sent at least 1 message (not just opened greeting)
    user_chatted_cards = [c for c in card_chars if c.msg_user > 0]
    greeting_only_cards = [c for c in card_chars if c.msg_total > 0 and c.msg_user == 0]
    never_opened_cards = [c for c in card_chars if c.msg_total == 0]

    # Global totals across solo + group chats
    solo_chats = sum(c.chats_count for c in all_chars)
    group_chats = sum(g.chats_count for g in parsed.groups.values())

    solo_disk_bytes = sum(c.disk_bytes for c in all_chars)
    group_disk_bytes = sum(g.disk_bytes for g in parsed.groups.values())
    cards_png_bytes = sum(c.png_bytes for c in card_chars)
    cards_def_chars = sum(c.def_chars for c in card_chars)
    cards_def_bytes = sum(c.def_bytes for c in card_chars)

    solo_user_msgs = sum(c.msg_user for c in all_chars)
    solo_bot_msgs = sum(c.msg_bot for c in all_chars)
    group_user_msgs = sum(g.msg_user for g in parsed.groups.values())
    group_bot_msgs = sum(g.msg_bot for g in parsed.groups.values())

    total_user_msgs = solo_user_msgs + group_user_msgs
    total_bot_msgs = solo_bot_msgs + group_bot_msgs
    total_msgs = total_user_msgs + total_bot_msgs

    total_user_chars = sum(c.chars_user for c in all_chars) + sum(g.chars_user for g in parsed.groups.values())
    total_bot_chars = sum(c.chars_bot for c in all_chars) + sum(g.chars_bot for g in parsed.groups.values())
    total_chars = total_user_chars + total_bot_chars

    total_user_bytes = sum(c.bytes_user for c in all_chars) + sum(g.bytes_user for g in parsed.groups.values())
    total_bot_bytes = sum(c.bytes_bot for c in all_chars) + sum(g.bytes_bot for g in parsed.groups.values())
    total_bytes = total_user_bytes + total_bot_bytes

    total_user_words = sum(c.words_user for c in all_chars)
    total_bot_words = sum(c.words_bot for c in all_chars)
    total_group_words = sum(g.words_total for g in parsed.groups.values())
    total_words = total_user_words + total_bot_words + total_group_words

    total_swipes = sum(c.swipes_total for c in all_chars) + sum(g.swipes_total for g in parsed.groups.values())
    total_swipes_chars = sum(c.swipes_chars for c in all_chars)
    total_swipes_bytes = sum(c.swipes_bytes for c in all_chars)

    # Sorted daily timeline arrays (columnar format keeps JSON compact and fast)
    all_days = sorted(
        set(parsed.daily_activity.keys())
        | set(parsed.daily_cards_added.keys())
        | set(parsed.daily_chats_started.keys())
    )

    tl_dates: list[str] = []
    tl_u_msgs: list[int] = []
    tl_b_msgs: list[int] = []
    tl_g_msgs: list[int] = []
    tl_u_chars: list[int] = []
    tl_b_chars: list[int] = []
    tl_g_chars: list[int] = []
    tl_u_bytes: list[int] = []
    tl_b_bytes: list[int] = []
    tl_g_bytes: list[int] = []
    tl_words: list[int] = []
    tl_swipes: list[int] = []
    tl_cards_added: list[int] = []
    tl_solo_started: list[int] = []
    tl_group_started: list[int] = []

    years_set: set[int] = set()
    active_days_count = 0

    for day in all_days:
        years_set.add(int(day[:4]))
        act = parsed.daily_activity.get(day)
        c_add = parsed.daily_cards_added.get(day, 0)
        c_start = parsed.daily_chats_started.get(day)

        um = act[0] if act else 0
        bm = act[1] if act else 0
        if um + bm > 0:
            active_days_count += 1

        tl_dates.append(day)
        tl_u_msgs.append(um)
        tl_b_msgs.append(bm)
        tl_g_msgs.append(act[2] if act else 0)
        tl_u_chars.append(act[3] if act else 0)
        tl_b_chars.append(act[4] if act else 0)
        tl_g_chars.append(act[5] if act else 0)
        tl_u_bytes.append(act[6] if act else 0)
        tl_b_bytes.append(act[7] if act else 0)
        tl_g_bytes.append(act[8] if act else 0)
        tl_words.append((act[9] + act[10]) if act else 0)
        tl_swipes.append(act[11] if act else 0)
        tl_cards_added.append(c_add)
        tl_solo_started.append(c_start[0] if c_start else 0)
        tl_group_started.append(c_start[1] if c_start else 0)

    # Card metadata aggregations: tags, creators, specs, definition fields, lorebooks
    tag_card_counts: Counter[str] = Counter()
    tag_msg_counts: Counter[str] = Counter()
    creator_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])  # [cards, msgs, chars, bytes]
    spec_counts: Counter[str] = Counter()
    def_field_totals: Counter[str] = Counter()
    cards_with_lore = 0
    total_embedded_lore_entries = 0
    favorites_count = 0
    png_size_list: list[int] = []
    def_chars_list: list[int] = []

    for c in card_chars:
        spec_counts[c.spec] += 1
        if c.fav:
            favorites_count += 1
        if c.lore_entries > 0:
            cards_with_lore += 1
            total_embedded_lore_entries += c.lore_entries
        png_size_list.append(c.png_bytes)
        def_chars_list.append(c.def_chars)
        for fk, fv in c.def_breakdown.items():
            def_field_totals[fk] += fv

        for t in c.tags:
            tag_card_counts[t] += 1
            tag_msg_counts[t] += c.msg_total

        if c.creator:
            cs = creator_stats[c.creator]
            cs[0] += 1
            cs[1] += c.msg_total
            cs[2] += c.chars_total
            cs[3] += c.bytes_total

    top_tags = [
        {
            "tag": t,
            "cards": cnt,
            "msgs": tag_msg_counts[t],
            "color": parsed.tag_colors.get(t, ""),
        }
        for t, cnt in tag_card_counts.most_common(60)
    ]

    top_creators = [
        {
            "creator": cr,
            "cards": vals[0],
            "msgs": vals[1],
            "chars": vals[2],
            "bytes": vals[3],
        }
        for cr, vals in sorted(
            creator_stats.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True
        )[:40]
    ]

    # Compact per-character rows (sorted by total bytes desc by default)
    character_rows: list[dict[str, Any]] = []
    for c in sorted(all_chars, key=lambda x: (x.bytes_total, x.msg_total, x.png_bytes), reverse=True):
        # Keep monthly sorted by YYYY-MM
        monthly_sorted = {ym: c.monthly[ym] for ym in sorted(c.monthly.keys())}
        sessions_sorted = sorted(c.sessions, key=lambda s: s["date"], reverse=True)
        character_rows.append({
            "k": c.key,
            "f": c.filename,
            "n": c.name,
            "hc": 1 if c.has_card else 0,
            "ht": 1 if c.has_thumbnail else 0,
            "fav": 1 if c.fav else 0,
            "sp": c.spec,
            "cr": c.creator,
            "tg": c.tags,
            "le": c.lore_entries,
            "ag": c.alt_greetings_count,
            "pb": c.png_bytes,
            "dc": c.def_chars,
            "db": c.def_bytes,
            "dfd": c.def_breakdown,
            "ad": c.added_dt.strftime("%Y-%m-%d") if c.added_dt else "",
            "fc": c.first_chat_dt.strftime("%Y-%m-%d") if c.first_chat_dt else "",
            "lc": c.last_chat_dt.strftime("%Y-%m-%d") if c.last_chat_dt else "",
            "ch": c.chats_count,
            "dk": c.disk_bytes,
            "mt": c.msg_total,
            "mu": c.msg_user,
            "mb": c.msg_bot,
            "ct": c.chars_total,
            "cu": c.chars_user,
            "cb": c.chars_bot,
            "bt": c.bytes_total,
            "bu": c.bytes_user,
            "bb": c.bytes_bot,
            "wt": c.words_total,
            "wu": c.words_user,
            "wb": c.words_bot,
            "sw": c.swipes_total,
            "mo": monthly_sorted,
            "ss": sessions_sorted,
        })

    # Personas rows
    persona_rows: list[dict[str, Any]] = []
    for p in sorted(
        parsed.personas.values(),
        key=lambda x: (x.bytes_utf8, x.msg_count, 1 if x.defined_in_settings else 0),
        reverse=True,
    ):
        persona_rows.append({
            "name": p.name,
            "avatar": p.avatar_file,
            "defined": p.defined_in_settings,
            "desc_chars": p.description_chars,
            "msgs": p.msg_count,
            "chars": p.chars,
            "bytes": p.bytes_utf8,
            "words": p.words,
            "solo_msgs": p.solo_msgs,
            "group_msgs": p.group_msgs,
            "unique_chars": len(p.characters_chatted),
            "first_date": p.first_dt.strftime("%Y-%m-%d") if p.first_dt else "",
            "last_date": p.last_dt.strftime("%Y-%m-%d") if p.last_dt else "",
            "monthly": {ym: p.monthly[ym] for ym in sorted(p.monthly.keys())},
        })

    # Group rows
    group_rows: list[dict[str, Any]] = []
    for g in sorted(
        parsed.groups.values(),
        key=lambda x: (x.bytes_total, x.msg_total),
        reverse=True,
    ):
        top_members = [
            {"name": mname, "msgs": vals[0], "chars": vals[1], "bytes": vals[2]}
            for mname, vals in sorted(
                g.member_stats.items(), key=lambda kv: kv[1][1], reverse=True
            )[:15]
        ]
        group_rows.append({
            "id": g.group_id,
            "name": g.name,
            "members": g.members,
            "added": g.added_dt.strftime("%Y-%m-%d") if g.added_dt else "",
            "last_chat": g.last_chat_dt.strftime("%Y-%m-%d") if g.last_chat_dt else "",
            "chats": g.chats_count,
            "disk_bytes": g.disk_bytes,
            "msgs": g.msg_total,
            "u_msgs": g.msg_user,
            "b_msgs": g.msg_bot,
            "chars": g.chars_total,
            "u_chars": g.chars_user,
            "b_chars": g.chars_bot,
            "bytes": g.bytes_total,
            "u_bytes": g.bytes_user,
            "b_bytes": g.bytes_bot,
            "words": g.words_total,
            "swipes": g.swipes_total,
            "member_stats": top_members,
        })

    overview = {
        "total_cards": len(card_chars),
        "total_entities": len(all_chars),
        "archived_chat_chars": len(all_chars) - len(card_chars),
        "active_cards": len(active_cards),
        "user_chatted_cards": len(user_chatted_cards),
        "greeting_only_cards": len(greeting_only_cards),
        "never_opened_cards": len(never_opened_cards),
        "untouched_cards": len(card_chars) - len(user_chatted_cards),
        "favorites": favorites_count,
        "solo_chats": solo_chats,
        "group_chats": group_chats,
        "total_chats": solo_chats + group_chats,
        "groups_count": len(parsed.groups),
        "total_msgs": total_msgs,
        "user_msgs": total_user_msgs,
        "bot_msgs": total_bot_msgs,
        "total_chars": total_chars,
        "user_chars": total_user_chars,
        "bot_chars": total_bot_chars,
        "total_bytes": total_bytes,
        "user_bytes": total_user_bytes,
        "bot_bytes": total_bot_bytes,
        "solo_disk_bytes": solo_disk_bytes,
        "group_disk_bytes": group_disk_bytes,
        "total_chat_disk_bytes": solo_disk_bytes + group_disk_bytes,
        "cards_png_bytes": cards_png_bytes,
        "cards_def_chars": cards_def_chars,
        "cards_def_bytes": cards_def_bytes,
        "total_words": total_words,
        "user_words": total_user_words,
        "bot_words": total_bot_words,
        "est_tokens": round(total_chars / 4),
        "total_swipes": total_swipes,
        "swipes_chars": total_swipes_chars,
        "swipes_bytes": total_swipes_bytes,
        "active_days": active_days_count,
        "first_date": all_days[0] if all_days else "",
        "last_date": all_days[-1] if all_days else "",
        "personas_defined": sum(1 for p in parsed.personas.values() if p.defined_in_settings),
        "personas_total": len(parsed.personas),
        "cards_with_lore": cards_with_lore,
        "embedded_lore_entries": total_embedded_lore_entries,
        "worlds_count": parsed.worlds_summary["count"],
        "worlds_entries": parsed.worlds_summary["total_entries"],
        "worlds_bytes": parsed.worlds_summary["total_bytes"],
        "avg_user_chars": round(total_user_chars / total_user_msgs, 1) if total_user_msgs else 0,
        "avg_bot_chars": round(total_bot_chars / total_bot_msgs, 1) if total_bot_msgs else 0,
        "avg_user_bytes": round(total_user_bytes / total_user_msgs, 1) if total_user_msgs else 0,
        "avg_bot_bytes": round(total_bot_bytes / total_bot_msgs, 1) if total_bot_msgs else 0,
    }

    return {
        "meta": {
            "user_data_dir": parsed.user_data_dir,
            "user_handle": parsed.user_handle,
            "scanned_at": parsed.scanned_at,
            "scan_duration_sec": parsed.scan_duration_sec,
            "years": sorted(years_set),
            "warnings": parsed.parse_warnings,
        },
        "overview": overview,
        "timeline": {
            "dates": tl_dates,
            "u_msgs": tl_u_msgs,
            "b_msgs": tl_b_msgs,
            "g_msgs": tl_g_msgs,
            "u_chars": tl_u_chars,
            "b_chars": tl_b_chars,
            "g_chars": tl_g_chars,
            "u_bytes": tl_u_bytes,
            "b_bytes": tl_b_bytes,
            "g_bytes": tl_g_bytes,
            "words": tl_words,
            "swipes": tl_swipes,
            "cards_added": tl_cards_added,
            "solo_started": tl_solo_started,
            "group_started": tl_group_started,
        },
        "weekday_hour": parsed.weekday_hour,
        "cards_meta": {
            "specs": dict(spec_counts),
            "def_fields": dict(def_field_totals),
            "top_tags": top_tags,
            "top_creators": top_creators,
            "png_sizes": png_size_list,
            "def_chars_dist": def_chars_list,
            "worlds": parsed.worlds_summary,
        },
        "personas": persona_rows,
        "groups": group_rows,
        "characters": character_rows,
    }
