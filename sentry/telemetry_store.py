"""Persistent public-GeoFS telemetry history for RAF SENTRY.

Only fields exposed by the GeoFS multiplayer feed are stored. This module does
not attempt to infer real-world identity, IP address, device data, or private
account information. Discord links remain a separate, explicit workflow.
"""
import json
import os
import sqlite3
import time
from pathlib import Path


class TelemetryStore:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=15)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.sample_seconds = max(60, int(os.getenv("SENTRY_TRACK_SAMPLE_SECONDS", "600")))
        self.retention_days = max(1, int(os.getenv("SENTRY_TRACK_RETENTION_DAYS", "7")))
        self._last_sample_at = {}
        self._last_cleanup = 0
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS pilot_master (
            pilot_key TEXT PRIMARY KEY,
            acid TEXT,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_unix INTEGER NOT NULL DEFAULT 0,
            first_session_id TEXT,
            last_session_id TEXT,
            samples INTEGER NOT NULL DEFAULT 0,
            estimated_online_seconds INTEGER NOT NULL DEFAULT 0,
            sessions INTEGER NOT NULL DEFAULT 0,
            last_callsign TEXT,
            last_force TEXT,
            last_aircraft TEXT,
            last_lat REAL,
            last_lon REAL,
            last_alt_ft INTEGER,
            last_heading REAL,
            last_speed_kt INTEGER,
            max_alt_ft INTEGER NOT NULL DEFAULT 0,
            min_alt_ft INTEGER,
            max_speed_kt INTEGER NOT NULL DEFAULT 0,
            total_distance_nm REAL NOT NULL DEFAULT 0,
            callsign_changes INTEGER NOT NULL DEFAULT 0,
            force_changes INTEGER NOT NULL DEFAULT 0,
            aircraft_changes INTEGER NOT NULL DEFAULT 0,
            session_changes INTEGER NOT NULL DEFAULT 0,
            gear_down_samples INTEGER NOT NULL DEFAULT 0,
            last_packet_time TEXT,
            last_source TEXT,
            last_co_json TEXT,
            last_ve_json TEXT,
            last_state_json TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_master_acid ON pilot_master(acid);
        CREATE INDEX IF NOT EXISTS idx_master_callsign ON pilot_master(last_callsign);
        CREATE INDEX IF NOT EXISTS idx_master_last_seen ON pilot_master(last_seen_unix DESC);

        CREATE TABLE IF NOT EXISTS pilot_alias_history (
            pilot_key TEXT NOT NULL,
            callsign TEXT NOT NULL,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sightings INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(pilot_key,callsign)
        );
        CREATE TABLE IF NOT EXISTS pilot_force_history (
            pilot_key TEXT NOT NULL,
            force_tag TEXT NOT NULL,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sightings INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(pilot_key,force_tag)
        );
        CREATE TABLE IF NOT EXISTS pilot_aircraft_history (
            pilot_key TEXT NOT NULL,
            aircraft TEXT NOT NULL,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sightings INTEGER NOT NULL DEFAULT 0,
            distance_nm REAL NOT NULL DEFAULT 0,
            max_alt_ft INTEGER NOT NULL DEFAULT 0,
            max_speed_kt INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(pilot_key,aircraft)
        );
        CREATE TABLE IF NOT EXISTS pilot_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_key TEXT NOT NULL,
            session_id TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_unix INTEGER NOT NULL,
            ended_at TEXT,
            ended_unix INTEGER,
            samples INTEGER NOT NULL DEFAULT 0,
            distance_nm REAL NOT NULL DEFAULT 0,
            max_alt_ft INTEGER NOT NULL DEFAULT 0,
            max_speed_kt INTEGER NOT NULL DEFAULT 0,
            start_lat REAL,
            start_lon REAL,
            end_lat REAL,
            end_lon REAL,
            last_callsign TEXT,
            last_aircraft TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_pilot ON pilot_sessions(pilot_key,id DESC);
        CREATE INDEX IF NOT EXISTS idx_sessions_open ON pilot_sessions(pilot_key,ended_unix);

        CREATE TABLE IF NOT EXISTS pilot_activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_key TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail TEXT NOT NULL,
            lat REAL,
            lon REAL,
            alt_ft INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_unix INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_activity_pilot ON pilot_activity_log(pilot_key,id DESC);

        CREATE TABLE IF NOT EXISTS pilot_daily (
            pilot_key TEXT NOT NULL,
            day TEXT NOT NULL,
            samples INTEGER NOT NULL DEFAULT 0,
            estimated_online_seconds INTEGER NOT NULL DEFAULT 0,
            distance_nm REAL NOT NULL DEFAULT 0,
            max_alt_ft INTEGER NOT NULL DEFAULT 0,
            max_speed_kt INTEGER NOT NULL DEFAULT 0,
            sessions INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(pilot_key,day)
        );

        CREATE TABLE IF NOT EXISTS pilot_track_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pilot_key TEXT NOT NULL,
            session_id TEXT,
            sampled_unix INTEGER NOT NULL,
            sampled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            callsign TEXT,
            force_tag TEXT,
            aircraft TEXT,
            lat REAL,
            lon REAL,
            alt_ft INTEGER,
            heading REAL,
            speed_kt INTEGER,
            source TEXT,
            packet_time TEXT,
            co_json TEXT,
            ve_json TEXT,
            state_json TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_track_pilot_time ON pilot_track_samples(pilot_key,sampled_unix DESC);
        CREATE INDEX IF NOT EXISTS idx_track_time ON pilot_track_samples(sampled_unix);
        """)
        self.db.commit()

    @staticmethod
    def norm(value, limit=64):
        return " ".join(str(value or "").strip().upper().split())[:limit]

    def _event(self, pilot_key, event_type, detail, lat, lon, alt_ft, now):
        self.db.execute(
            "INSERT INTO pilot_activity_log(pilot_key,event_type,detail,lat,lon,alt_ft,created_unix) VALUES(?,?,?,?,?,?,?)",
            (pilot_key,event_type,str(detail)[:500],lat,lon,alt_ft,now),
        )

    def _ensure_session(self, pilot_key, session_id, lat, lon, callsign, aircraft, now):
        open_row = self.db.execute(
            "SELECT id,session_id FROM pilot_sessions WHERE pilot_key=? AND ended_unix IS NULL ORDER BY id DESC LIMIT 1",
            (pilot_key,),
        ).fetchone()
        started = False
        if open_row and open_row[1] != session_id:
            self.db.execute("UPDATE pilot_sessions SET ended_at=CURRENT_TIMESTAMP,ended_unix=? WHERE id=?", (now,open_row[0]))
            open_row = None
        if not open_row:
            cur = self.db.execute(
                "INSERT INTO pilot_sessions(pilot_key,session_id,started_unix,start_lat,start_lon,end_lat,end_lon,last_callsign,last_aircraft) VALUES(?,?,?,?,?,?,?,?,?)",
                (pilot_key,session_id,now,lat,lon,lat,lon,callsign,str(aircraft)),
            )
            open_row = (cur.lastrowid, session_id)
            started = True
        return open_row[0], started

    def record(self, contact, classification, distance_nm=0.0):
        now = int(time.time())
        session_id = str(contact.get("id") or "")[:80]
        acid = contact.get("account_id")
        pilot_key = f"acid:{acid}" if acid not in (None, "") else f"session:{session_id or 'unknown'}"
        callsign = self.norm(contact.get("callsign") or "UNKNOWN")
        force = self.norm(classification.get("tag") or "", 80)
        aircraft = str(contact.get("aircraft") if contact.get("aircraft") is not None else "?")[:80]
        co = contact.get("co") or []
        ve = contact.get("ve") or []
        st = contact.get("st") if isinstance(contact.get("st"), dict) else {}
        try:
            lat, lon = float(co[0]), float(co[1])
            alt_ft = max(0, round(float(co[2]) * 3.28084))
            heading = float(co[3]) % 360 if len(co) > 3 else 0.0
        except (TypeError, ValueError, IndexError):
            return pilot_key
        try:
            speed = float(st.get("as"))
            speed_kt = round(speed) if 0 <= speed <= 5000 else 0
        except (TypeError, ValueError):
            speed_kt = 0
        gear_raw = st.get("gr")
        gear_down = int(gear_raw is True or (isinstance(gear_raw,(int,float)) and gear_raw >= 0.5))
        distance_nm = max(0.0, min(float(distance_nm or 0.0), 1000.0))

        old = self.db.execute(
            "SELECT last_seen_unix,last_session_id,last_callsign,last_force,last_aircraft,min_alt_ft FROM pilot_master WHERE pilot_key=?",
            (pilot_key,),
        ).fetchone()
        online_delta = 0
        session_changed = False
        callsign_changed = force_changed = aircraft_changed = False
        if old:
            online_delta = max(0, min(30, now - int(old[0] or now)))
            session_changed = bool(old[1] and session_id and old[1] != session_id)
            callsign_changed = bool(old[2] and old[2] != callsign)
            force_changed = bool(old[3] != force)
            aircraft_changed = bool(old[4] and old[4] != aircraft)

        session_row, session_started = self._ensure_session(pilot_key, session_id, lat, lon, callsign, aircraft, now)
        if not old:
            self._event(pilot_key,"FIRST_SEEN",f"{callsign} | AC {aircraft} | force {force or 'none'}",lat,lon,alt_ft,now)
        if session_started and old:
            self._event(pilot_key,"SESSION_START",f"session {session_id}",lat,lon,alt_ft,now)
        if callsign_changed:
            self._event(pilot_key,"CALLSIGN_CHANGE",f"{old[2]} -> {callsign}",lat,lon,alt_ft,now)
        if force_changed:
            self._event(pilot_key,"FORCE_TAG_CHANGE",f"{old[3] or 'none'} -> {force or 'none'}",lat,lon,alt_ft,now)
        if aircraft_changed:
            self._event(pilot_key,"AIRCRAFT_CHANGE",f"{old[4]} -> {aircraft}",lat,lon,alt_ft,now)

        min_alt = alt_ft if not old or old[5] is None else min(int(old[5]), alt_ft)
        self.db.execute("""
            INSERT INTO pilot_master(
                pilot_key,acid,last_seen_unix,first_session_id,last_session_id,samples,estimated_online_seconds,sessions,
                last_callsign,last_force,last_aircraft,last_lat,last_lon,last_alt_ft,last_heading,last_speed_kt,
                max_alt_ft,min_alt_ft,max_speed_kt,total_distance_nm,callsign_changes,force_changes,aircraft_changes,
                session_changes,gear_down_samples,last_packet_time,last_source,last_co_json,last_ve_json,last_state_json)
            VALUES(?,?,?,?,?,1,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?, ?,?,?,?, ?,?,?,?,?,?)
            ON CONFLICT(pilot_key) DO UPDATE SET
                acid=COALESCE(excluded.acid,pilot_master.acid),last_seen=CURRENT_TIMESTAMP,last_seen_unix=excluded.last_seen_unix,
                last_session_id=excluded.last_session_id,samples=pilot_master.samples+1,
                estimated_online_seconds=pilot_master.estimated_online_seconds+excluded.estimated_online_seconds,
                sessions=pilot_master.sessions+excluded.sessions,last_callsign=excluded.last_callsign,last_force=excluded.last_force,
                last_aircraft=excluded.last_aircraft,last_lat=excluded.last_lat,last_lon=excluded.last_lon,last_alt_ft=excluded.last_alt_ft,
                last_heading=excluded.last_heading,last_speed_kt=excluded.last_speed_kt,max_alt_ft=MAX(pilot_master.max_alt_ft,excluded.max_alt_ft),
                min_alt_ft=MIN(COALESCE(pilot_master.min_alt_ft,excluded.min_alt_ft),excluded.min_alt_ft),
                max_speed_kt=MAX(pilot_master.max_speed_kt,excluded.max_speed_kt),
                total_distance_nm=pilot_master.total_distance_nm+excluded.total_distance_nm,
                callsign_changes=pilot_master.callsign_changes+excluded.callsign_changes,
                force_changes=pilot_master.force_changes+excluded.force_changes,
                aircraft_changes=pilot_master.aircraft_changes+excluded.aircraft_changes,
                session_changes=pilot_master.session_changes+excluded.session_changes,
                gear_down_samples=pilot_master.gear_down_samples+excluded.gear_down_samples,
                last_packet_time=excluded.last_packet_time,last_source=excluded.last_source,last_co_json=excluded.last_co_json,
                last_ve_json=excluded.last_ve_json,last_state_json=excluded.last_state_json
        """, (
            pilot_key,str(acid) if acid not in (None,"") else None,now,session_id,session_id,online_delta,1 if session_started else 0,
            callsign,force,aircraft,lat,lon,alt_ft,heading,speed_kt,alt_ft,min_alt,speed_kt,distance_nm,
            int(callsign_changed),int(force_changed),int(aircraft_changed),int(session_changed),gear_down,
            str(contact.get("packet_time") or "")[:80],str(contact.get("source") or "")[:20],
            json.dumps(co[:6],separators=(",",":")),json.dumps(ve[:6],separators=(",",":")),json.dumps(st,separators=(",",":"))[:1000]
        ))

        self.db.execute("""INSERT INTO pilot_alias_history(pilot_key,callsign,sightings) VALUES(?,?,1)
            ON CONFLICT(pilot_key,callsign) DO UPDATE SET last_seen=CURRENT_TIMESTAMP,sightings=sightings+1""",(pilot_key,callsign))
        self.db.execute("""INSERT INTO pilot_force_history(pilot_key,force_tag,sightings) VALUES(?,?,1)
            ON CONFLICT(pilot_key,force_tag) DO UPDATE SET last_seen=CURRENT_TIMESTAMP,sightings=sightings+1""",(pilot_key,force or "(NONE)"))
        self.db.execute("""INSERT INTO pilot_aircraft_history(pilot_key,aircraft,sightings,distance_nm,max_alt_ft,max_speed_kt) VALUES(?,?,1,?,?,?)
            ON CONFLICT(pilot_key,aircraft) DO UPDATE SET last_seen=CURRENT_TIMESTAMP,sightings=sightings+1,
            distance_nm=distance_nm+excluded.distance_nm,max_alt_ft=MAX(max_alt_ft,excluded.max_alt_ft),max_speed_kt=MAX(max_speed_kt,excluded.max_speed_kt)""",
            (pilot_key,aircraft,distance_nm,alt_ft,speed_kt))
        self.db.execute("""UPDATE pilot_sessions SET samples=samples+1,distance_nm=distance_nm+?,max_alt_ft=MAX(max_alt_ft,?),
            max_speed_kt=MAX(max_speed_kt,?),end_lat=?,end_lon=?,last_callsign=?,last_aircraft=? WHERE id=?""",
            (distance_nm,alt_ft,speed_kt,lat,lon,callsign,aircraft,session_row))
        day=time.strftime("%Y-%m-%d",time.gmtime(now))
        self.db.execute("""INSERT INTO pilot_daily(pilot_key,day,samples,estimated_online_seconds,distance_nm,max_alt_ft,max_speed_kt,sessions)
            VALUES(?,?,1,?,?,?,?,?) ON CONFLICT(pilot_key,day) DO UPDATE SET samples=samples+1,
            estimated_online_seconds=estimated_online_seconds+excluded.estimated_online_seconds,distance_nm=distance_nm+excluded.distance_nm,
            max_alt_ft=MAX(max_alt_ft,excluded.max_alt_ft),max_speed_kt=MAX(max_speed_kt,excluded.max_speed_kt),sessions=sessions+excluded.sessions""",
            (pilot_key,day,online_delta,distance_nm,alt_ft,speed_kt,1 if session_started else 0))

        last_sample = self._last_sample_at.get(pilot_key, 0)
        significant = callsign_changed or force_changed or aircraft_changed or session_started
        if significant or now-last_sample >= self.sample_seconds:
            self._last_sample_at[pilot_key]=now
            self.db.execute("""INSERT INTO pilot_track_samples(pilot_key,session_id,sampled_unix,callsign,force_tag,aircraft,lat,lon,alt_ft,heading,speed_kt,source,packet_time,co_json,ve_json,state_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (pilot_key,session_id,now,callsign,force,aircraft,lat,lon,alt_ft,heading,speed_kt,str(contact.get("source") or "")[:20],
                 str(contact.get("packet_time") or "")[:80],json.dumps(co[:6],separators=(",",":")),json.dumps(ve[:6],separators=(",",":")),json.dumps(st,separators=(",",":"))[:1000]))

        if now-self._last_cleanup > 3600:
            cutoff=now-self.retention_days*86400
            self.db.execute("DELETE FROM pilot_track_samples WHERE sampled_unix<?",(cutoff,))
            self._last_cleanup=now
        self.db.commit()
        return pilot_key

    def close_stale_sessions(self, stale_seconds=90):
        now=int(time.time())
        self.db.execute("UPDATE pilot_sessions SET ended_at=CURRENT_TIMESTAMP,ended_unix=? WHERE ended_unix IS NULL AND started_unix<? AND id IN (SELECT s.id FROM pilot_sessions s LEFT JOIN pilot_master p ON p.pilot_key=s.pilot_key WHERE p.last_seen_unix<?)",(now,now-stale_seconds,now-stale_seconds))
        self.db.commit()

    def resolve_key(self, query):
        q=self.norm(query,80)
        row=self.db.execute("SELECT pilot_key FROM pilot_master WHERE UPPER(pilot_key)=? OR UPPER(COALESCE(acid,''))=? ORDER BY last_seen_unix DESC LIMIT 1",(q,q)).fetchone()
        if row:return row[0]
        row=self.db.execute("SELECT pilot_key FROM pilot_alias_history WHERE UPPER(callsign) LIKE ? ORDER BY last_seen DESC LIMIT 1",(f"%{q}%",)).fetchone()
        return row[0] if row else None

    def profile(self, query):
        key=self.resolve_key(query)
        if not key:return None
        return self.db.execute("SELECT * FROM pilot_master WHERE pilot_key=?",(key,)).fetchone()

    def aliases(self,key,limit=25):
        return self.db.execute("SELECT callsign,first_seen,last_seen,sightings FROM pilot_alias_history WHERE pilot_key=? ORDER BY sightings DESC,last_seen DESC LIMIT ?",(key,min(limit,100))).fetchall()

    def forces(self,key,limit=25):
        return self.db.execute("SELECT force_tag,first_seen,last_seen,sightings FROM pilot_force_history WHERE pilot_key=? ORDER BY sightings DESC,last_seen DESC LIMIT ?",(key,min(limit,100))).fetchall()

    def aircraft(self,key,limit=25):
        return self.db.execute("SELECT aircraft,first_seen,last_seen,sightings,distance_nm,max_alt_ft,max_speed_kt FROM pilot_aircraft_history WHERE pilot_key=? ORDER BY sightings DESC,last_seen DESC LIMIT ?",(key,min(limit,100))).fetchall()

    def sessions(self,key,limit=15):
        return self.db.execute("SELECT id,session_id,started_at,ended_at,samples,distance_nm,max_alt_ft,max_speed_kt,start_lat,start_lon,end_lat,end_lon,last_callsign,last_aircraft FROM pilot_sessions WHERE pilot_key=? ORDER BY id DESC LIMIT ?",(key,min(limit,50))).fetchall()

    def activity(self,key,limit=25):
        return self.db.execute("SELECT id,event_type,detail,lat,lon,alt_ft,created_at FROM pilot_activity_log WHERE pilot_key=? ORDER BY id DESC LIMIT ?",(key,min(limit,100))).fetchall()

    def daily(self,key,days=14):
        return self.db.execute("SELECT day,samples,estimated_online_seconds,distance_nm,max_alt_ft,max_speed_kt,sessions FROM pilot_daily WHERE pilot_key=? ORDER BY day DESC LIMIT ?",(key,min(max(days,1),90))).fetchall()

    def track_samples(self,key,hours=24,limit=50):
        cutoff=int(time.time())-min(max(hours,1),168)*3600
        return self.db.execute("SELECT sampled_at,callsign,force_tag,aircraft,lat,lon,alt_ft,heading,speed_kt,session_id FROM pilot_track_samples WHERE pilot_key=? AND sampled_unix>=? ORDER BY sampled_unix DESC LIMIT ?",(key,cutoff,min(limit,200))).fetchall()

    def counts(self):
        return {
            "profiles": self.db.execute("SELECT COUNT(*) FROM pilot_master").fetchone()[0],
            "aliases": self.db.execute("SELECT COUNT(*) FROM pilot_alias_history").fetchone()[0],
            "sessions": self.db.execute("SELECT COUNT(*) FROM pilot_sessions").fetchone()[0],
            "events": self.db.execute("SELECT COUNT(*) FROM pilot_activity_log").fetchone()[0],
            "track_samples": self.db.execute("SELECT COUNT(*) FROM pilot_track_samples").fetchone()[0],
        }


telemetry_store = TelemetryStore(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))
