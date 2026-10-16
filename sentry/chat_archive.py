"""Bounded staff-only GeoFS public-chat intelligence archive for RAF SENTRY."""
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import unquote_plus

from sentry.registry import classify_callsign

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
RETENTION_DAYS = min(180, max(7, int(os.getenv("SENTRY_CHAT_RETENTION_DAYS", "90") or 90)))

COMBAT_RE = re.compile(r"\b(fox\s*[123]?|splash|missile|guns?|engag(?:e|ed|ing|ement)?|intercept|scramble|dogfight|bandit|bogey|merge|kill(?:ed|ing)?|shot\s*down|defensive|hostile|target|lock(?:ed)?|weapons?\s*hot|tally|no\s*joy)\b", re.I)
COMMAND_RE = re.compile(r"\b(rtb|cap|vector|bearing|heading|hdg|braa|angels?|contact|formation|push|hold|orbit|patrol|sector|flight|wingman|lead|rejoin|proceed|standby)\b", re.I)
ATC_RE = re.compile(r"\b(cleared|runway|rwy|taxi|hold\s*short|takeoff|landing|approach|departure|tower|ground|squawk|descend|climb|maintain|final|base|downwind)\b", re.I)
CODE_RE = re.compile(r"(?:\b(?:hdg|brg|alt|spd|braa|rwy|sqk)\s*[:= -]?\s*[0-9]{2,5}\b|\b[0-9]{2,3}/[0-9]{2,3}\b|\b[0-9]{3}\s*(?:deg|°)\b|\[[A-Z0-9_-]{1,12}\])", re.I)


def decode_message(value):
    try:
        return unquote_plus(str(value or ""))[:4000]
    except Exception:
        return str(value or "")[:4000]


def classify_chat(callsign, message):
    force = classify_callsign(callsign)
    combat = len(COMBAT_RE.findall(message))
    command = len(COMMAND_RE.findall(message))
    atc = len(ATC_RE.findall(message))
    code = len(CODE_RE.findall(message))
    score = min(99, combat * 4 + command * 2 + code * 2 + min(atc, 3))
    operational = bool(combat or command >= 2 or code >= 2 or score >= 5)
    if combat:
        category = "COMBAT"
    elif operational:
        category = "COMMAND"
    elif atc >= 2:
        category = "ATC"
    elif force.get("tag"):
        category = "MRP"
    else:
        category = "GENERAL"
    return str(force.get("tag") or ""), str(force.get("status") or "UNKNOWN"), category, score, operational


class ChatArchive:
    def __init__(self, path=DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS geofs_chat_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_msg_id INTEGER,
            callsign TEXT NOT NULL,
            message TEXT NOT NULL,
            force_tag TEXT NOT NULL DEFAULT '',
            force_status TEXT NOT NULL DEFAULT 'UNKNOWN',
            category TEXT NOT NULL DEFAULT 'GENERAL',
            ops_score INTEGER NOT NULL DEFAULT 0,
            operational INTEGER NOT NULL DEFAULT 0,
            received_unix INTEGER NOT NULL,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source_msg_id,callsign,message)
        )""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_callsign ON geofs_chat_messages(callsign,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_force ON geofs_chat_messages(force_tag,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_ops ON geofs_chat_messages(operational,ops_score DESC,id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_time ON geofs_chat_messages(received_unix DESC)")
        self.db.execute("CREATE TABLE IF NOT EXISTS sentry_chat_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS sentry_chat_access_audit(id INTEGER PRIMARY KEY AUTOINCREMENT,actor_id TEXT NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        self.db.commit()
        self.last_error = None
        self.inserted_this_process = 0
        self._last_purge = 0

    def _meta(self, key, default="0"):
        row = self.db.execute("SELECT value FROM sentry_chat_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else default

    def cursor(self):
        try:
            return max(0, int(self._meta("cursor", "0") or 0))
        except Exception:
            return 0

    def ingest_batch(self, messages, last_msg_id=None):
        now = int(time.time())
        try:
            last_id = int(last_msg_id) if last_msg_id is not None else None
        except (TypeError, ValueError):
            last_id = None
        count = len(messages) if isinstance(messages, list) else 0
        first_id = last_id - count + 1 if last_id is not None and count else None
        inserted = 0
        for index, item in enumerate(messages or []):
            if not isinstance(item, dict):
                continue
            source_id = first_id + index if first_id is not None else None
            callsign = " ".join(str(item.get("cs") or "UNKNOWN").split())[:96] or "UNKNOWN"
            message = decode_message(item.get("msg") or "").strip()
            if not message:
                continue
            tag, status, category, score, operational = classify_chat(callsign, message)
            cur = self.db.execute("""INSERT OR IGNORE INTO geofs_chat_messages(
                source_msg_id,callsign,message,force_tag,force_status,category,ops_score,operational,received_unix
            ) VALUES(?,?,?,?,?,?,?,?,?)""", (source_id,callsign,message,tag[:32],status[:64],category,score,1 if operational else 0,now))
            inserted += max(0, cur.rowcount)
        if last_id is not None:
            self.db.execute("INSERT INTO sentry_chat_meta(key,value) VALUES('cursor',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(last_id),))
        self.db.commit()
        if now - self._last_purge > 3600:
            self.purge(now)
        self.inserted_this_process += inserted
        return inserted

    def purge(self, now=None):
        cutoff = int(now or time.time()) - RETENTION_DAYS * 86400
        self.db.execute("DELETE FROM geofs_chat_messages WHERE received_unix<?", (cutoff,))
        self.db.commit()
        self._last_purge = int(now or time.time())

    def search(self, query="", callsign="", force_tag="", mrp_only=False, ops_only=False, min_score=0, limit=50, before_id=None):
        limit = min(max(int(limit or 50),1),250)
        where, args = [], []
        if query:
            q = str(query)[:240]
            where.append("(message LIKE ? COLLATE NOCASE OR callsign LIKE ? COLLATE NOCASE)")
            args += [f"%{q}%",f"%{q}%"]
        if callsign:
            where.append("callsign LIKE ? COLLATE NOCASE")
            args.append("%"+str(callsign)[:96]+"%")
        if force_tag:
            where.append("UPPER(force_tag)=?")
            args.append(str(force_tag).upper().strip("[]")[:32])
        if mrp_only:
            where.append("force_tag<>''")
        if ops_only:
            where.append("operational=1")
        if min_score:
            where.append("ops_score>=?")
            args.append(max(0,min(int(min_score),99)))
        if before_id:
            where.append("id<?")
            args.append(int(before_id))
        clause = " WHERE "+" AND ".join(where) if where else ""
        rows = self.db.execute("SELECT id,source_msg_id,callsign,message,force_tag,force_status,category,ops_score,operational,received_unix,received_at FROM geofs_chat_messages"+clause+" ORDER BY id DESC LIMIT ?", (*args,limit)).fetchall()
        return [dict(r) for r in rows]

    def context(self, message_id, before=8, after=8):
        mid=int(message_id); before=min(max(int(before),0),30); after=min(max(int(after),0),30)
        select="id,source_msg_id,callsign,message,force_tag,force_status,category,ops_score,operational,received_unix,received_at"
        prev=self.db.execute(f"SELECT {select} FROM geofs_chat_messages WHERE id<? ORDER BY id DESC LIMIT ?",(mid,before)).fetchall()
        target=self.db.execute(f"SELECT {select} FROM geofs_chat_messages WHERE id=?",(mid,)).fetchone()
        nxt=self.db.execute(f"SELECT {select} FROM geofs_chat_messages WHERE id>? ORDER BY id ASC LIMIT ?",(mid,after)).fetchall()
        return [dict(r) for r in list(reversed(prev))+([target] if target else [])+list(nxt)]

    def audit(self, actor_id, action, detail=""):
        self.db.execute("INSERT INTO sentry_chat_access_audit(actor_id,action,detail) VALUES(?,?,?)",(str(actor_id)[:96],str(action)[:64],str(detail)[:500]))
        self.db.commit()

    def stats(self):
        now=int(time.time())
        row=self.db.execute("""SELECT COUNT(*),SUM(CASE WHEN received_unix>=? THEN 1 ELSE 0 END),SUM(CASE WHEN force_tag<>'' THEN 1 ELSE 0 END),SUM(CASE WHEN operational=1 THEN 1 ELSE 0 END) FROM geofs_chat_messages""",(now-86400,)).fetchone()
        return {"messages":int(row[0] or 0),"last_24h":int(row[1] or 0),"mrp_messages":int(row[2] or 0),"operational_messages":int(row[3] or 0),"cursor":self.cursor(),"retention_days":RETENTION_DAYS,"inserted_this_process":self.inserted_this_process}


chat_archive=ChatArchive()
