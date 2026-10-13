import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS encounters (
            guild_id INTEGER NOT NULL,
            callsign TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(guild_id, callsign)
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS moderation_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            actor_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        self.db.commit()

    def record(self, guild_id: int, callsign: str) -> int:
        normalized = callsign.strip().upper()
        self.db.execute("""INSERT INTO encounters(guild_id, callsign, count) VALUES(?, ?, 1)
            ON CONFLICT(guild_id, callsign) DO UPDATE SET count = count + 1""", (guild_id, normalized))
        self.db.commit()
        return self.count(guild_id, normalized)

    def count(self, guild_id: int, callsign: str) -> int:
        row = self.db.execute("SELECT count FROM encounters WHERE guild_id=? AND callsign=?", (guild_id, callsign.strip().upper())).fetchone()
        return row[0] if row else 0

    def audit(self, guild_id: int, actor_id: int, action: str, target: str, reason: str):
        self.db.execute("INSERT INTO moderation_audit(guild_id, actor_id, action, target, reason) VALUES(?, ?, ?, ?, ?)",
                        (guild_id, actor_id, action, target, reason[:500]))
        self.db.commit()

    def recent_audit(self, guild_id: int, limit: int = 10):
        return self.db.execute(
            "SELECT id, action, target, actor_id, reason FROM moderation_audit WHERE guild_id=? ORDER BY id DESC LIMIT ?",
            (guild_id, min(max(limit, 1), 50))).fetchall()
