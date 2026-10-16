"""RAF SENTRY bot-only simulation chat archive.

This module is enabled only when SENTRY_CHAT_BOT_ONLY_MODE=true. In that mode
GeoFS chat participants are expected to be simulation bots, so stable bot IDs
and complete message history may be retained for operational analysis.

Postgres/Neon is preferred and is used directly when DATABASE_URL is present so
chat growth does not inflate the SQLite snapshot. SQLite is a local fallback.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import unquote_plus

from sentry.registry import classify_callsign

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
BOT_ONLY_MODE = os.getenv("SENTRY_CHAT_BOT_ONLY_MODE", "false").lower() == "true"
CHAT_ENABLED = os.getenv("SENTRY_CHAT_ENABLED", "true").lower() == "true"
SOURCE_LABEL = os.getenv("SENTRY_CHAT_SOURCE_LABEL", "GMRP_BOT_SIM").strip()[:64] or "GMRP_BOT_SIM"

COMBAT_RE = re.compile(
    r"\b(fox\s*[123]?|splash|guns?|gun\s*kill|missile|engag(?:e|ed|ing|ement)?|"
    r"dogfight|merge|bandit|bogey|hostile|tally|visual|kill(?:ed|ing)?|shot\s*down|"
    r"defend(?:ing)?|break\s*(?:left|right)?|spike|lock(?:ed)?|pitbull|notch|crank)\b",
    re.I,
)
OPS_RE = re.compile(
    r"\b(scramble|intercept|cap|rtb|vector|bearing|braa|angels?|target|contact|"
    r"strike|patrol|formation|escort|inbound|outbound|heading|altitude|speed)\b",
    re.I,
)
ATC_RE = re.compile(
    r"\b(cleared|runway|rwy|taxi|hold\s*short|takeoff|landing|approach|departure|"
    r"tower|ground|squawk|descend|climb|maintain|frequency|final)\b",
    re.I,
)
CODE_RE = re.compile(
    r"(?:\b(?:hdg|brg|alt|spd|braa|rwy|sqk)\s*[:=\-/ ]?\s*[A-Z0-9.]+|"
    r"\[[A-Z0-9_-]{1,16}\]|\b\d{2,3}/\d{2,3}\b|\b\d{3}\s*(?:kt|kts|nm|ft)\b)",
    re.I,
)


def decode_message(value) -> str:
    try:
        return unquote_plus(str(value or ""))[:4000]
    except Exception:
        return str(value or "")[:4000]


def classify_message(callsign: str, message: str):
    force = classify_callsign(callsign)
    combat = len(COMBAT_RE.findall(message))
    ops = len(OPS_RE.findall(message))
    atc = len(ATC_RE.findall(message))
    code = len(CODE_RE.findall(message))
    score = min(20, combat * 4 + ops * 2 + atc + code * 2)
    if combat:
        category = "COMBAT"
    elif score >= 4:
        category = "OPERATIONAL"
    elif atc >= 2:
        category = "ATC"
    elif force.get("tag"):
        category = "MRP"
    else:
        category = "GENERAL"
    return {
        "force_tag": str(force.get("tag") or "")[:32],
        "force_status": str(force.get("status") or "UNKNOWN")[:48],
        "category": category,
        "ops_score": score,
        "is_operational": bool(score >= 4),
    }


class ChatArchive:
    def __init__(self):
        self.mode = "postgres" if DATABASE_URL else "sqlite"
        self.enabled = CHAT_ENABLED and BOT_ONLY_MODE
        self.last_error = None
        self.last_ingest_unix = None
        self.last_source_msg_id = None
        self.ingested = 0
        self.duplicates = 0
        self.gaps_detected = 0
        self._lock = threading.RLock()
        self._sqlite = None
        if self.mode == "sqlite":
            Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
            self._sqlite = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
            self._sqlite.row_factory = sqlite3.Row
            self._sqlite.execute("PRAGMA journal_mode=WAL")
            self._sqlite.execute("PRAGMA synchronous=NORMAL")
            self._ensure_sqlite()

    def _pg(self):
        import psycopg
        return psycopg.connect(DATABASE_URL, connect_timeout=12, autocommit=True)

    def _ensure_pg(self, conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentry_chat_messages (
                id BIGSERIAL PRIMARY KEY,
                source_label TEXT NOT NULL,
                source_msg_id BIGINT,
                bot_uid TEXT NOT NULL DEFAULT '',
                bot_account_id TEXT NOT NULL DEFAULT '',
                callsign TEXT NOT NULL,
                mrp_tag TEXT NOT NULL DEFAULT '',
                force_status TEXT NOT NULL DEFAULT 'UNKNOWN',
                category TEXT NOT NULL DEFAULT 'GENERAL',
                ops_score INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL,
                class_hint TEXT NOT NULL DEFAULT '',
                server_time BIGINT,
                received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(source_label, source_msg_id, bot_uid, message)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_bot_uid ON sentry_chat_messages(bot_uid,id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_acid ON sentry_chat_messages(bot_account_id,id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_callsign ON sentry_chat_messages(callsign,id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_tag ON sentry_chat_messages(mrp_tag,id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_category ON sentry_chat_messages(category,id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_received ON sentry_chat_messages(received_at DESC)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentry_chat_gaps (
                id BIGSERIAL PRIMARY KEY,
                source_label TEXT NOT NULL,
                missing_from BIGINT NOT NULL,
                missing_to BIGINT NOT NULL,
                detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(source_label, missing_from, missing_to)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentry_chat_access_audit (
                id BIGSERIAL PRIMARY KEY,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                query_text TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

    def _ensure_sqlite(self):
        db = self._sqlite
        db.execute("""
            CREATE TABLE IF NOT EXISTS sentry_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_label TEXT NOT NULL,
                source_msg_id INTEGER,
                bot_uid TEXT NOT NULL DEFAULT '',
                bot_account_id TEXT NOT NULL DEFAULT '',
                callsign TEXT NOT NULL,
                mrp_tag TEXT NOT NULL DEFAULT '',
                force_status TEXT NOT NULL DEFAULT 'UNKNOWN',
                category TEXT NOT NULL DEFAULT 'GENERAL',
                ops_score INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL,
                class_hint TEXT NOT NULL DEFAULT '',
                server_time INTEGER,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(source_label, source_msg_id, bot_uid, message)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_bot_uid ON sentry_chat_messages(bot_uid,id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_acid ON sentry_chat_messages(bot_account_id,id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_callsign ON sentry_chat_messages(callsign,id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_tag ON sentry_chat_messages(mrp_tag,id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_sentry_chat_category ON sentry_chat_messages(category,id DESC)")
        db.execute("""CREATE TABLE IF NOT EXISTS sentry_chat_gaps (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source_label TEXT NOT NULL,
            missing_from INTEGER NOT NULL, missing_to INTEGER NOT NULL,
            detected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source_label,missing_from,missing_to))""")
        db.execute("""CREATE TABLE IF NOT EXISTS sentry_chat_access_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
            query_text TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.commit()

    def ingest_response(self, data: dict):
        if not self.enabled or not isinstance(data, dict):
            return 0
        messages = data.get("chatMessages")
        if not isinstance(messages, list) or not messages:
            return 0
        try:
            last_id = int(data.get("lastMsgId"))
        except (TypeError, ValueError):
            last_id = None
        first_id = last_id - len(messages) + 1 if last_id is not None else None
        server_time = data.get("serverTime") if isinstance(data.get("serverTime"), (int, float)) else None
        rows = []
        for index, item in enumerate(messages):
            if not isinstance(item, dict):
                continue
            text = decode_message(item.get("msg") or item.get("message") or "").strip()
            if not text:
                continue
            callsign = " ".join(str(item.get("cs") or "UNKNOWN").split())[:64] or "UNKNOWN"
            meta = classify_message(callsign, text)
            rows.append({
                "source_msg_id": (first_id + index) if first_id is not None else None,
                "bot_uid": str(item.get("uid") or item.get("id") or "")[:96],
                "bot_account_id": str(item.get("acid") or "")[:96],
                "callsign": callsign,
                "mrp_tag": meta["force_tag"],
                "force_status": meta["force_status"],
                "category": meta["category"],
                "ops_score": meta["ops_score"],
                "message": text,
                "class_hint": str(item.get("cls") or item.get("rs") or "")[:64],
                "server_time": int(server_time) if server_time is not None else None,
            })
        if not rows:
            return 0
        with self._lock:
            try:
                inserted = self._insert_rows(rows, first_id, last_id)
                self.last_error = None
                self.last_ingest_unix = int(time.time())
                self.last_source_msg_id = last_id
                return inserted
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:180]
                return 0

    def _insert_rows(self, rows, first_id, last_id):
        inserted = 0
        if self.mode == "postgres":
            with self._pg() as conn:
                self._ensure_pg(conn)
                prev = conn.execute(
                    "SELECT MAX(source_msg_id) FROM sentry_chat_messages WHERE source_label=%s",
                    (SOURCE_LABEL,),
                ).fetchone()[0]
                if prev is not None and first_id is not None and first_id > int(prev) + 1:
                    conn.execute(
                        "INSERT INTO sentry_chat_gaps(source_label,missing_from,missing_to) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                        (SOURCE_LABEL, int(prev) + 1, first_id - 1),
                    )
                    self.gaps_detected += 1
                for row in rows:
                    cur = conn.execute("""
                        INSERT INTO sentry_chat_messages(
                            source_label,source_msg_id,bot_uid,bot_account_id,callsign,mrp_tag,
                            force_status,category,ops_score,message,class_hint,server_time
                        ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING
                        RETURNING id
                    """, (
                        SOURCE_LABEL,row["source_msg_id"],row["bot_uid"],row["bot_account_id"],row["callsign"],
                        row["mrp_tag"],row["force_status"],row["category"],row["ops_score"],row["message"],
                        row["class_hint"],row["server_time"],
                    ))
                    if cur.fetchone():
                        inserted += 1
                    else:
                        self.duplicates += 1
        else:
            db = self._sqlite
            prev = db.execute("SELECT MAX(source_msg_id) FROM sentry_chat_messages WHERE source_label=?", (SOURCE_LABEL,)).fetchone()[0]
            if prev is not None and first_id is not None and first_id > int(prev) + 1:
                db.execute("INSERT OR IGNORE INTO sentry_chat_gaps(source_label,missing_from,missing_to) VALUES(?,?,?)", (SOURCE_LABEL,int(prev)+1,first_id-1))
                self.gaps_detected += 1
            for row in rows:
                cur = db.execute("""
                    INSERT OR IGNORE INTO sentry_chat_messages(
                        source_label,source_msg_id,bot_uid,bot_account_id,callsign,mrp_tag,
                        force_status,category,ops_score,message,class_hint,server_time
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    SOURCE_LABEL,row["source_msg_id"],row["bot_uid"],row["bot_account_id"],row["callsign"],
                    row["mrp_tag"],row["force_status"],row["category"],row["ops_score"],row["message"],
                    row["class_hint"],row["server_time"],
                ))
                inserted += max(0, cur.rowcount)
            db.commit()
        self.ingested += inserted
        return inserted

    def search(self, query="", bot_id="", callsign="", force_tag="", category="", operational=False, limit=50, before_id=None, ascending=False):
        limit = min(max(int(limit or 50), 1), 250)
        query = str(query or "")[:240]
        bot_id = str(bot_id or "")[:96]
        callsign = str(callsign or "")[:64]
        force_tag = str(force_tag or "").upper().strip("[]")[:32]
        category = str(category or "").upper()[:24]
        where, args = [], []
        pg = self.mode == "postgres"
        ph = "%s" if pg else "?"
        if query:
            where.append(f"(message ILIKE {ph} OR callsign ILIKE {ph})" if pg else f"(message LIKE {ph} COLLATE NOCASE OR callsign LIKE {ph} COLLATE NOCASE)")
            args.extend([f"%{query}%", f"%{query}%"])
        if bot_id:
            where.append(f"(bot_uid={ph} OR bot_account_id={ph})")
            args.extend([bot_id, bot_id])
        if callsign:
            where.append(f"callsign ILIKE {ph}" if pg else f"callsign LIKE {ph} COLLATE NOCASE")
            args.append(f"%{callsign}%")
        if force_tag:
            where.append(f"mrp_tag={ph}")
            args.append(force_tag)
        if category:
            where.append(f"category={ph}")
            args.append(category)
        if operational:
            where.append("ops_score>=4")
        if before_id:
            where.append(f"id<{ph}")
            args.append(int(before_id))
        clause = " WHERE " + " AND ".join(where) if where else ""
        order = "ASC" if ascending else "DESC"
        sql = (
            "SELECT id,source_msg_id,bot_uid,bot_account_id,callsign,mrp_tag,force_status,category,ops_score,message,class_hint,server_time,received_at "
            f"FROM sentry_chat_messages{clause} ORDER BY id {order} LIMIT {ph}"
        )
        args.append(limit)
        with self._lock:
            if pg:
                from psycopg.rows import dict_row
                with self._pg() as conn:
                    self._ensure_pg(conn)
                    with conn.cursor(row_factory=dict_row) as cur:
                        cur.execute(sql, tuple(args))
                        rows = cur.fetchall()
                        return [{k: (str(v) if k == "received_at" else v) for k, v in row.items()} for row in rows]
            rows = self._sqlite.execute(sql, tuple(args)).fetchall()
            return [dict(row) for row in rows]

    def context(self, message_id: int, radius=5):
        radius = min(max(int(radius), 1), 15)
        target = self.search(limit=1, before_id=int(message_id) + 1)
        if not target or int(target[0]["id"]) != int(message_id):
            return []
        low, high = int(message_id) - radius, int(message_id) + radius
        pg = self.mode == "postgres"
        with self._lock:
            if pg:
                from psycopg.rows import dict_row
                with self._pg() as conn:
                    self._ensure_pg(conn)
                    with conn.cursor(row_factory=dict_row) as cur:
                        cur.execute("SELECT id,source_msg_id,bot_uid,bot_account_id,callsign,mrp_tag,force_status,category,ops_score,message,class_hint,server_time,received_at FROM sentry_chat_messages WHERE id BETWEEN %s AND %s ORDER BY id ASC", (low, high))
                        return [{k: (str(v) if k == "received_at" else v) for k, v in row.items()} for row in cur.fetchall()]
            rows = self._sqlite.execute("SELECT id,source_msg_id,bot_uid,bot_account_id,callsign,mrp_tag,force_status,category,ops_score,message,class_hint,server_time,received_at FROM sentry_chat_messages WHERE id BETWEEN ? AND ? ORDER BY id ASC", (low, high)).fetchall()
            return [dict(row) for row in rows]

    def stats(self):
        with self._lock:
            try:
                if self.mode == "postgres":
                    with self._pg() as conn:
                        self._ensure_pg(conn)
                        row = conn.execute("""SELECT COUNT(*), COUNT(*) FILTER (WHERE received_at>=NOW()-INTERVAL '24 hours'), COUNT(*) FILTER (WHERE mrp_tag<>''), COUNT(*) FILTER (WHERE ops_score>=4), COUNT(*) FILTER (WHERE category='COMBAT') FROM sentry_chat_messages""").fetchone()
                        gaps = conn.execute("SELECT COUNT(*) FROM sentry_chat_gaps").fetchone()[0]
                else:
                    row = self._sqlite.execute("""SELECT COUNT(*), SUM(CASE WHEN received_at>=datetime('now','-1 day') THEN 1 ELSE 0 END), SUM(CASE WHEN mrp_tag<>'' THEN 1 ELSE 0 END), SUM(CASE WHEN ops_score>=4 THEN 1 ELSE 0 END), SUM(CASE WHEN category='COMBAT' THEN 1 ELSE 0 END) FROM sentry_chat_messages""").fetchone()
                    gaps = self._sqlite.execute("SELECT COUNT(*) FROM sentry_chat_gaps").fetchone()[0]
                return {
                    "enabled": self.enabled,
                    "bot_only_mode": BOT_ONLY_MODE,
                    "storage": self.mode,
                    "messages": int(row[0] or 0),
                    "last_24h": int(row[1] or 0),
                    "mrp_messages": int(row[2] or 0),
                    "operational_messages": int(row[3] or 0),
                    "combat_messages": int(row[4] or 0),
                    "collection_gaps": int(gaps or 0),
                    "last_ingest_unix": self.last_ingest_unix,
                    "last_source_msg_id": self.last_source_msg_id,
                    "last_error": self.last_error,
                }
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:180]
                return {"enabled": self.enabled, "bot_only_mode": BOT_ONLY_MODE, "storage": self.mode, "messages": 0, "last_error": self.last_error}

    def audit(self, actor: str, action: str, query_text=""):
        actor, action, query_text = str(actor)[:120], str(action)[:80], str(query_text)[:500]
        try:
            if self.mode == "postgres":
                with self._pg() as conn:
                    self._ensure_pg(conn)
                    conn.execute("INSERT INTO sentry_chat_access_audit(actor,action,query_text) VALUES(%s,%s,%s)", (actor, action, query_text))
            else:
                self._sqlite.execute("INSERT INTO sentry_chat_access_audit(actor,action,query_text) VALUES(?,?,?)", (actor, action, query_text))
                self._sqlite.commit()
        except Exception:
            pass


chat_archive = ChatArchive()
