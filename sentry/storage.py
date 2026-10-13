import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS encounters (guild_id INTEGER NOT NULL, callsign TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(guild_id, callsign))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS moderation_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, actor_id INTEGER NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS pilots (guild_id INTEGER NOT NULL, callsign TEXT NOT NULL, force TEXT, assessment TEXT, notes TEXT, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(guild_id, callsign))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS intel_events (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, callsign TEXT NOT NULL, event_type TEXT NOT NULL, summary TEXT NOT NULL, state TEXT NOT NULL, actor_id INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS intel_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, callsign TEXT NOT NULL, actor_id INTEGER NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_events_guild_call ON intel_events(guild_id, callsign, id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_notes_guild_call ON intel_notes(guild_id, callsign, id DESC)")
        self.db.commit()

    @staticmethod
    def norm(callsign): return callsign.strip().upper()[:64]

    def record(self, guild_id, callsign):
        c = self.norm(callsign)
        self.db.execute("INSERT INTO encounters(guild_id,callsign,count) VALUES(?,?,1) ON CONFLICT(guild_id,callsign) DO UPDATE SET count=count+1", (guild_id,c))
        self.db.commit(); return self.count(guild_id,c)

    def count(self, guild_id, callsign):
        row=self.db.execute("SELECT count FROM encounters WHERE guild_id=? AND callsign=?",(guild_id,self.norm(callsign))).fetchone(); return row[0] if row else 0

    def audit(self,guild_id,actor_id,action,target,reason):
        self.db.execute("INSERT INTO moderation_audit(guild_id,actor_id,action,target,reason) VALUES(?,?,?,?,?)",(guild_id,actor_id,action,target,reason[:500])); self.db.commit()

    def recent_audit(self,guild_id,limit=10):
        return self.db.execute("SELECT id,action,target,actor_id,reason FROM moderation_audit WHERE guild_id=? ORDER BY id DESC LIMIT ?",(guild_id,min(max(limit,1),50))).fetchall()

    def set_pilot_profile(self,guild_id,callsign,force,assessment,notes):
        c=self.norm(callsign)
        self.db.execute("INSERT INTO pilots(guild_id,callsign,force,assessment,notes) VALUES(?,?,?,?,?) ON CONFLICT(guild_id,callsign) DO UPDATE SET force=excluded.force,assessment=excluded.assessment,notes=excluded.notes,updated_at=CURRENT_TIMESTAMP",(guild_id,c,force,assessment,notes)); self.db.commit()

    def pilot_profile(self,guild_id,callsign):
        return self.db.execute("SELECT callsign,force,assessment,notes FROM pilots WHERE guild_id=? AND callsign=?",(guild_id,self.norm(callsign))).fetchone()

    def add_event(self,guild_id,callsign,event_type,summary,state,actor_id):
        cur=self.db.execute("INSERT INTO intel_events(guild_id,callsign,event_type,summary,state,actor_id) VALUES(?,?,?,?,?,?)",(guild_id,self.norm(callsign),event_type,summary,state,actor_id)); self.db.commit(); return cur.lastrowid

    def events(self,guild_id,callsign,limit=10):
        return self.db.execute("SELECT id,event_type,state,summary FROM intel_events WHERE guild_id=? AND callsign=? ORDER BY id DESC LIMIT ?",(guild_id,self.norm(callsign),min(limit,25))).fetchall()

    def event_count(self,guild_id,callsign):
        return self.db.execute("SELECT COUNT(*) FROM intel_events WHERE guild_id=? AND callsign=?",(guild_id,self.norm(callsign))).fetchone()[0]

    def add_note(self,guild_id,callsign,actor_id,note):
        cur=self.db.execute("INSERT INTO intel_notes(guild_id,callsign,actor_id,note) VALUES(?,?,?,?)",(guild_id,self.norm(callsign),actor_id,note)); self.db.commit(); return cur.lastrowid

    def notes(self,guild_id,callsign,limit=10):
        return self.db.execute("SELECT id,actor_id,note FROM intel_notes WHERE guild_id=? AND callsign=? ORDER BY id DESC LIMIT ?",(guild_id,self.norm(callsign),min(limit,25))).fetchall()
