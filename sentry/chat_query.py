"""Higher-level query helpers for SENTRY chat intelligence."""
from collections import Counter

from sentry.chat_store import chat_archive


def search_mrp(force_tag="", limit=50, before_id=None):
    """Return MRP-tagged rows, paging past general chat when no tag is supplied."""
    limit = min(max(int(limit or 50), 1), 250)
    if force_tag:
        return chat_archive.search(force_tag=force_tag, limit=limit, before_id=before_id)
    rows, cursor, pages = [], before_id, 0
    while len(rows) < limit and pages < 20:
        batch = chat_archive.search(limit=250, before_id=cursor)
        if not batch:
            break
        rows.extend(row for row in batch if row.get("mrp_tag"))
        cursor = int(batch[-1]["id"])
        pages += 1
        if len(batch) < 250:
            break
    return rows[:limit]


def search_filtered(*, mrp_only=False, limit=100, **kwargs):
    """Search with an optional all-MRP filter not provided by the low-level store."""
    if not mrp_only:
        return chat_archive.search(limit=limit, **kwargs)
    force_tag = kwargs.pop("force_tag", "")
    if force_tag:
        return chat_archive.search(force_tag=force_tag, limit=limit, **kwargs)

    wanted = min(max(int(limit or 100), 1), 250)
    out = []
    cursor = kwargs.pop("before_id", None)
    pages = 0
    while len(out) < wanted and pages < 20:
        batch = chat_archive.search(limit=250, before_id=cursor, **kwargs)
        if not batch:
            break
        out.extend(row for row in batch if row.get("mrp_tag"))
        cursor = int(batch[-1]["id"])
        pages += 1
        if len(batch) < 250:
            break
    return out[:wanted]


def export_rows(max_rows=5000, mrp_only=False, **kwargs):
    """Page through search results for a bounded staff CSV export."""
    max_rows = min(max(int(max_rows or 5000), 1), 20000)
    out = []
    cursor = kwargs.pop("before_id", None)
    while len(out) < max_rows:
        take = min(250, max_rows - len(out))
        batch = search_filtered(mrp_only=mrp_only, limit=take, before_id=cursor, **kwargs)
        if not batch:
            break
        out.extend(batch)
        cursor = int(batch[-1]["id"])
        if len(batch) < take:
            break
    return out


def bot_profile(bot_id, max_scan=10000):
    """Aggregate a simulation bot's archived chat history."""
    bot_id = str(bot_id or "")[:96]
    max_scan = min(max(int(max_scan), 250), 50000)
    total = 0
    cursor = None
    first = None
    last = None
    callsigns = Counter()
    tags = Counter()
    categories = Counter()
    while total < max_scan:
        batch = chat_archive.search(bot_id=bot_id, limit=min(250, max_scan-total), before_id=cursor)
        if not batch:
            break
        if last is None:
            last = batch[0]
        first = batch[-1]
        for row in batch:
            total += 1
            callsigns[str(row.get("callsign") or "UNKNOWN")] += 1
            if row.get("mrp_tag"):
                tags[str(row["mrp_tag"])] += 1
            categories[str(row.get("category") or "GENERAL")] += 1
        cursor = int(batch[-1]["id"])
        if len(batch) < 250:
            break
    return {
        "bot_id": bot_id,
        "messages_scanned": total,
        "first_seen": first.get("received_at") if first else None,
        "last_seen": last.get("received_at") if last else None,
        "callsigns": callsigns.most_common(10),
        "tags": tags.most_common(10),
        "categories": categories.most_common(10),
        "truncated": total >= max_scan,
    }


def recent_gaps(limit=20):
    """Return recent source-message ranges that SENTRY could not collect."""
    limit = min(max(int(limit or 20), 1), 100)
    if chat_archive.mode == "postgres":
        from psycopg.rows import dict_row
        with chat_archive._pg() as conn:
            chat_archive._ensure_pg(conn)
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT id,source_label,missing_from,missing_to,detected_at FROM sentry_chat_gaps ORDER BY id DESC LIMIT %s",
                    (limit,),
                )
                return [
                    {k: (str(v) if k == "detected_at" else v) for k, v in row.items()}
                    for row in cur.fetchall()
                ]
    rows = chat_archive._sqlite.execute(
        "SELECT id,source_label,missing_from,missing_to,detected_at FROM sentry_chat_gaps ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def storage_diagnostics():
    """Return DB size diagnostics without exposing connection details."""
    if chat_archive.mode == "postgres":
        with chat_archive._pg() as conn:
            chat_archive._ensure_pg(conn)
            db_bytes = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0] or 0)
            chat_bytes = int(conn.execute("SELECT pg_total_relation_size('sentry_chat_messages')").fetchone()[0] or 0)
            return {"storage": "postgres", "database_bytes": db_bytes, "chat_table_bytes": chat_bytes}
    try:
        page_count = int(chat_archive._sqlite.execute("PRAGMA page_count").fetchone()[0] or 0)
        page_size = int(chat_archive._sqlite.execute("PRAGMA page_size").fetchone()[0] or 0)
        return {"storage": "sqlite", "database_bytes": page_count * page_size, "chat_table_bytes": None}
    except Exception:
        return {"storage": "sqlite", "database_bytes": None, "chat_table_bytes": None}
