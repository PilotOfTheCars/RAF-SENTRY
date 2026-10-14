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
        self.db.execute("""CREATE TABLE IF NOT EXISTS geofs_pilot_stats (
            pilot_key TEXT PRIMARY KEY,
            acid TEXT,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sightings INTEGER NOT NULL DEFAULT 0,
            aliases TEXT NOT NULL DEFAULT '',
            last_callsign TEXT,
            last_force TEXT,
            last_aircraft TEXT,
            last_lat REAL,
            last_lon REAL,
            max_alt_ft INTEGER NOT NULL DEFAULT 0,
            max_speed_kt INTEGER NOT NULL DEFAULT 0,
            distance_nm REAL NOT NULL DEFAULT 0,
            intrusions INTEGER NOT NULL DEFAULT 0,
            max_penetration_nm REAL NOT NULL DEFAULT 0
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS territory_intrusions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_key TEXT NOT NULL,
            acid TEXT,
            callsign TEXT NOT NULL,
            force_tag TEXT,
            territory_force TEXT NOT NULL,
            zone TEXT,
            penetration_nm REAL NOT NULL DEFAULT 0,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            aircraft TEXT,
            entered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            exited_at TEXT
        )""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_events_guild_call ON intel_events(guild_id, callsign, id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_notes_guild_call ON intel_notes(guild_id, callsign, id DESC)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_intrusions_pilot ON territory_intrusions(pilot_key,id DESC)")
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

    def upsert_geofs_pilot(self, pilot_key, acid, callsign, force, aircraft, lat, lon, alt_ft, speed_kt, distance_delta_nm=0.0):
        alias = self.norm(callsign)
        row = self.db.execute("SELECT aliases FROM geofs_pilot_stats WHERE pilot_key=?", (pilot_key,)).fetchone()
        aliases = set(filter(None, (row[0].split('|') if row else [])))
        aliases.add(alias)
        aliases_text = '|'.join(sorted(aliases))[:1800]
        self.db.execute("""
            INSERT INTO geofs_pilot_stats(pilot_key,acid,sightings,aliases,last_callsign,last_force,last_aircraft,last_lat,last_lon,max_alt_ft,max_speed_kt,distance_nm)
            VALUES(?,?,1,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(pilot_key) DO UPDATE SET
              acid=COALESCE(excluded.acid,geofs_pilot_stats.acid),
              last_seen=CURRENT_TIMESTAMP,
              sightings=geofs_pilot_stats.sightings+1,
              aliases=excluded.aliases,
              last_callsign=excluded.last_callsign,
              last_force=excluded.last_force,
              last_aircraft=excluded.last_aircraft,
              last_lat=excluded.last_lat,
              last_lon=excluded.last_lon,
              max_alt_ft=MAX(geofs_pilot_stats.max_alt_ft,excluded.max_alt_ft),
              max_speed_kt=MAX(geofs_pilot_stats.max_speed_kt,excluded.max_speed_kt),
              distance_nm=geofs_pilot_stats.distance_nm+excluded.distance_nm
        """, (pilot_key, str(acid) if acid not in (None, '') else None, aliases_text, alias, force, str(aircraft), lat, lon, int(max(0, alt_ft or 0)), int(max(0, speed_kt or 0)), max(0.0, distance_delta_nm)))
        self.db.commit()

    def geofs_pilot(self, query):
        q = str(query).strip().upper()
        row = self.db.execute("SELECT pilot_key,acid,first_seen,last_seen,sightings,aliases,last_callsign,last_force,last_aircraft,max_alt_ft,max_speed_kt,distance_nm,intrusions,max_penetration_nm FROM geofs_pilot_stats WHERE UPPER(pilot_key)=? OR UPPER(COALESCE(acid,''))=?", (q,q)).fetchone()
        if row: return row
        return self.db.execute("SELECT pilot_key,acid,first_seen,last_seen,sightings,aliases,last_callsign,last_force,last_aircraft,max_alt_ft,max_speed_kt,distance_nm,intrusions,max_penetration_nm FROM geofs_pilot_stats WHERE UPPER(aliases) LIKE ? ORDER BY last_seen DESC LIMIT 1", (f'%{q}%',)).fetchone()

    def start_intrusion(self, pilot_key, acid, callsign, force_tag, territory_force, zone, penetration_nm, lat, lon, aircraft):
        cur = self.db.execute("INSERT INTO territory_intrusions(pilot_key,acid,callsign,force_tag,territory_force,zone,penetration_nm,lat,lon,aircraft) VALUES(?,?,?,?,?,?,?,?,?,?)", (pilot_key, str(acid) if acid not in (None,'') else None, self.norm(callsign), force_tag, territory_force, zone, penetration_nm, lat, lon, str(aircraft)))
        self.db.execute("UPDATE geofs_pilot_stats SET intrusions=intrusions+1,max_penetration_nm=MAX(max_penetration_nm,?) WHERE pilot_key=?", (penetration_nm,pilot_key))
        self.db.commit(); return cur.lastrowid

    def update_intrusion_depth(self, intrusion_id, pilot_key, penetration_nm):
        self.db.execute("UPDATE territory_intrusions SET penetration_nm=MAX(penetration_nm,?) WHERE id=?", (penetration_nm,intrusion_id))
        self.db.execute("UPDATE geofs_pilot_stats SET max_penetration_nm=MAX(max_penetration_nm,?) WHERE pilot_key=?", (penetration_nm,pilot_key))
        self.db.commit()

    def end_intrusion(self, intrusion_id):
        self.db.execute("UPDATE territory_intrusions SET exited_at=CURRENT_TIMESTAMP WHERE id=? AND exited_at IS NULL", (intrusion_id,)); self.db.commit()

    def recent_intrusions(self, limit=10):
        return self.db.execute("SELECT id,callsign,force_tag,territory_force,zone,penetration_nm,entered_at,exited_at FROM territory_intrusions ORDER BY id DESC LIMIT ?", (min(max(limit,1),50),)).fetchall()
