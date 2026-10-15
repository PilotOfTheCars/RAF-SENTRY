"""Bounded staff-only GeoFS public-chat archive for RAF SENTRY.

Stores message text, callsign, force tag and operational classification for a
configurable retention period. Stable GeoFS account/session identifiers are not
persisted in this archive.
"""
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import unquote_plus

from sentry.registry import classify_callsign

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
RETENTION_DAYS = max(7, int(os.getenv("SENTRY_CHAT_RETENTION_DAYS", "90")))

OPS_RE = re.compile(
    r"\b(fox\s*[123]?|splash|missile|guns?|engag(?:e|ed|ing|ement)?|intercept|"
    r"scramble|dogfight|bandit|bogey|merge|kill(?:ed|ing)?|shot\s*down|rtb|cap|"
    r"hostile|target|lock(?:ed)?|braa|angels?|vector|bearing|contact|defend|strike)\b",
    re.I,
)
ATC_RE = re.compile(
    r"\b(cleared|runway|rwy|taxi|hold\s*short|takeoff|landing|approach|departure|"
    r"tower|ground|squawk|descend|climb)\b",
    re.I,
)
CODE_RE = re.compile(r"(?:\b(?:hdg|brg|alt|spd|braa|rwy)\s*[:= -]?\s*\d+|\[[A-Z0-9_-]{1,12}\]|\b\d{2,3}/\d{2,3}\b)", re.I)


def decode_message(value):
    try:
        return unquote_plus(str(value or ""))[:2000]
    except Exception:
        return str(value or "")[:2000]


def classify_chat(callsign, message):
    force = classify_callsign(callsign)
    ops = len(OPS_RE.findall(message))
    code = len(CODE_RE.findall(message))
    atc = len(ATC_RE.findall(message))
    if ops or code >= 2:
        category = "OPERATIONAL"
    elif atc >= 2:
        category = "ATC"
    elif force.get("tag"):
        category = "MRP"
    else:
        category = "GENERAL"
    return str(force.get("tag") or ""), str(force.get("status") or "UNKNOWN"), category, min(9, ops * 2 + code)


class ChatArchive:
    def __init__(self, path=DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS geofs_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_msg_id INTEGER,
                callsign TEXT NOT NULL,
                message TEXT NOT NULL,
                force_tag TEXT NOT NULL DEFAULT '',
                force_status TEXT NOT NULL DEFAULT 'UNKNOWN',
                category TEXT NOT NULL DEFAULT 'GENERAL',
                ops_score INTEGER NOT NULL DEFAULT 0,
                received_unix INTEGER NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(source_msg_id, callsign, message)
            )
        """)
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_callsign ON geofs_chat_messages(callsign,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_tag ON geofs_chat_messages(force_tag,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_category ON geofs_chat_messages(category,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_time ON geofs_chat_messages(received_unix DESC)")
        self.db.commit()
        self._last_purge = 0

    def ingest(self, source_msg_id, callsign, raw_message):
        message = decode_message(raw_message).strip()
        callsign = " ".join(str(callsign or "UNKNOWN").split())[:64] or "UNKNOWN"
        if not message:
            return False
        tag, status, category, score = classify_chat(callsign, message)
        now = int(time.time())
        cur = self.db.execute("""
            INSERT OR IGNORE INTO geofs_chat_messages(
                source_msg_id,callsign,message,force_tag,force_status,category,ops_score,received_unix
            ) VALUES(?,?,?,?,?,?,?,?)
        """, (source_msg_id, callsign, message, tag[:32], status[:48], category, score, now))
        self.db.commit()
        if now - self._last_purge > 3600:
            self.purge()
        return cur.rowcount > 0

    def purge(self):
        cutoff = int(time.time()) - RETENTION_DAYS * 86400
        self.db.execute("DELETE FROM geofs_chat_messages WHERE received_unix < ?", (cutoff,))
        self.db.commit()
        self._last_purge = int(time.time())

    def search(self, query="", callsign="", mrp_only=False, ops_only=False, limit=50, before_id=None):
        limit = min(max(int(limit or 50), 1), 250)
        where, args = [], []
        if query:
            where.append("message LIKE ?")
            args.append("%" + str(query)[:200] + "%")
        if callsign:
            where.append("UPPER(callsign) LIKE UPPER(?)")
            args.append("%" + str(callsign)[:64] + "%")
        if mrp_only:
            where.append("force_tag<>''")
        if ops_only:
            where.append("category='OPERATIONAL'")
        if before_id:
            where.append("id<?")
            args.append(int(before_id))
        clause = " WHERE " + " AND ".join(where) if where else ""
        rows = self.db.execute(
            "SELECT id,source_msg_id,callsign,message,force_tag,force_status,category,ops_score,received_unix,received_at "
            + "FROM geofs_chat_messages" + clause + " ORDER BY id DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def stats(self):
        now = int(time.time())
        total = self.db.execute("SELECT COUNT(*) FROM geofs_chat_messages").fetchone()[0]
        last24 = self.db.execute("SELECT COUNT(*) FROM geofs_chat_messages WHERE received_unix>=?", (now - 86400,)).fetchone()[0]
        mrp = self.db.execute("SELECT COUNT(*) FROM geofs_chat_messages WHERE force_tag<>''").fetchone()[0]
        ops = self.db.execute("SELECT COUNT(*) FROM geofs_chat_messages WHERE category='OPERATIONAL'").fetchone()[0]
        return {"messages": total, "last_24h": last24, "mrp_messages": mrp, "operational_messages": ops, "retention_days": RETENTION_DAYS}


chat_archive = ChatArchive()
