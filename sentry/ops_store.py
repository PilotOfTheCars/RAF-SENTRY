"""SQLite persistence for RAF SENTRY operational workflows.

This intentionally keeps Discord administration/training records separate from
GeoFS telemetry statistics.  On Render Free the filesystem is ephemeral; move
SENTRY_DB_PATH to persistent storage/database for long-term retention.
"""
import sqlite3
import time
from pathlib import Path


class OpsStore:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS geofs_links (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            acid TEXT NOT NULL,
            callsign TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(guild_id,user_id)
        );
        CREATE TABLE IF NOT EXISTS patrols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            callsign TEXT,
            acid TEXT,
            started_at INTEGER NOT NULL,
            ended_at INTEGER,
            start_distance_nm REAL,
            end_distance_nm REAL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_patrols_guild_user ON patrols(guild_id,user_id,id DESC);
        CREATE TABLE IF NOT EXISTS training_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            trainee_id INTEGER NOT NULL,
            trainer_id INTEGER NOT NULL,
            topic TEXT NOT NULL,
            score REAL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_training_trainee ON training_logs(guild_id,trainee_id,id DESC);
        CREATE TABLE IF NOT EXISTS trainer_assignments (
            guild_id INTEGER NOT NULL,
            trainee_id INTEGER NOT NULL,
            trainer_id INTEGER NOT NULL,
            assigned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(guild_id,trainee_id)
        );
        CREATE TABLE IF NOT EXISTS engagement_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            actor_id INTEGER NOT NULL,
            killer_callsign TEXT NOT NULL,
            target_callsign TEXT NOT NULL,
            outcome TEXT NOT NULL,
            state TEXT NOT NULL,
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_engagement_killer ON engagement_logs(guild_id,killer_callsign,id DESC);
        CREATE TABLE IF NOT EXISTS loa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            started_at INTEGER NOT NULL,
            ends_at INTEGER,
            ended_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_loa_active ON loa(guild_id,user_id,ended_at);
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            user_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            due_at INTEGER NOT NULL,
            message TEXT NOT NULL,
            sent INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(sent,due_at);
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            query TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_by INTEGER NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_watchlist_guild ON watchlist(guild_id,active,id DESC);
        """)
        self.db.commit()

    @staticmethod
    def norm(value):
        return " ".join(str(value or "").strip().upper().split())[:64]

    # Discord <-> GeoFS account links are self-claims until staff verify them.
    def set_link(self, guild_id, user_id, acid, callsign, verified=False):
        self.db.execute("""INSERT INTO geofs_links(guild_id,user_id,acid,callsign,verified)
            VALUES(?,?,?,?,?) ON CONFLICT(guild_id,user_id) DO UPDATE SET
            acid=excluded.acid,callsign=excluded.callsign,verified=excluded.verified,updated_at=CURRENT_TIMESTAMP""",
            (guild_id,user_id,str(acid)[:40],self.norm(callsign),1 if verified else 0))
        self.db.commit()

    def link(self, guild_id, user_id):
        return self.db.execute("SELECT acid,callsign,verified,updated_at FROM geofs_links WHERE guild_id=? AND user_id=?",(guild_id,user_id)).fetchone()

    def unlink(self, guild_id, user_id):
        self.db.execute("DELETE FROM geofs_links WHERE guild_id=? AND user_id=?",(guild_id,user_id)); self.db.commit()

    def find_links(self, guild_id, query, limit=10):
        q=f"%{self.norm(query)}%"
        return self.db.execute("SELECT user_id,acid,callsign,verified FROM geofs_links WHERE guild_id=? AND (UPPER(acid) LIKE ? OR UPPER(callsign) LIKE ?) ORDER BY updated_at DESC LIMIT ?",(guild_id,q,q,min(limit,25))).fetchall()

    # Patrols.
    def start_patrol(self,guild_id,user_id,callsign,acid,start_distance_nm=None,notes=""):
        current=self.active_patrol(guild_id,user_id)
        if current: return None
        cur=self.db.execute("INSERT INTO patrols(guild_id,user_id,callsign,acid,started_at,start_distance_nm,notes) VALUES(?,?,?,?,?,?,?)",(guild_id,user_id,self.norm(callsign),str(acid or "")[:40],int(time.time()),start_distance_nm,notes[:500]))
        self.db.commit(); return cur.lastrowid

    def active_patrol(self,guild_id,user_id):
        return self.db.execute("SELECT id,callsign,acid,started_at,start_distance_nm,notes FROM patrols WHERE guild_id=? AND user_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",(guild_id,user_id)).fetchone()

    def end_patrol(self,guild_id,user_id,end_distance_nm=None):
        row=self.active_patrol(guild_id,user_id)
        if not row: return None
        self.db.execute("UPDATE patrols SET ended_at=?,end_distance_nm=? WHERE id=?",(int(time.time()),end_distance_nm,row[0])); self.db.commit()
        return self.db.execute("SELECT id,callsign,started_at,ended_at,start_distance_nm,end_distance_nm FROM patrols WHERE id=?",(row[0],)).fetchone()

    def patrol_stats(self,guild_id,user_id):
        return self.db.execute("SELECT COUNT(*),COALESCE(SUM(CASE WHEN ended_at IS NOT NULL THEN ended_at-started_at ELSE 0 END),0),COALESCE(SUM(CASE WHEN end_distance_nm IS NOT NULL AND start_distance_nm IS NOT NULL THEN MAX(0,end_distance_nm-start_distance_nm) ELSE 0 END),0) FROM patrols WHERE guild_id=? AND user_id=?",(guild_id,user_id)).fetchone()

    def patrol_leaderboard(self,guild_id,limit=10):
        return self.db.execute("SELECT user_id,COUNT(*),COALESCE(SUM(CASE WHEN ended_at IS NOT NULL THEN ended_at-started_at ELSE 0 END),0),COALESCE(SUM(CASE WHEN end_distance_nm IS NOT NULL AND start_distance_nm IS NOT NULL THEN MAX(0,end_distance_nm-start_distance_nm) ELSE 0 END),0) FROM patrols WHERE guild_id=? GROUP BY user_id ORDER BY 3 DESC LIMIT ?",(guild_id,min(limit,25))).fetchall()

    def active_patrols(self,guild_id,limit=25):
        return self.db.execute("SELECT id,user_id,callsign,started_at FROM patrols WHERE guild_id=? AND ended_at IS NULL ORDER BY started_at ASC LIMIT ?",(guild_id,min(limit,50))).fetchall()

    # Training.
    def add_training(self,guild_id,trainee_id,trainer_id,topic,score,notes):
        cur=self.db.execute("INSERT INTO training_logs(guild_id,trainee_id,trainer_id,topic,score,notes) VALUES(?,?,?,?,?,?)",(guild_id,trainee_id,trainer_id,topic[:80],score,notes[:700]));self.db.commit();return cur.lastrowid

    def training_logs(self,guild_id,trainee_id,limit=10):
        return self.db.execute("SELECT id,trainer_id,topic,score,notes,created_at FROM training_logs WHERE guild_id=? AND trainee_id=? ORDER BY id DESC LIMIT ?",(guild_id,trainee_id,min(limit,25))).fetchall()

    def training_stats(self,guild_id,user_id,as_trainer=False):
        col="trainer_id" if as_trainer else "trainee_id"
        return self.db.execute(f"SELECT COUNT(*),AVG(score),MAX(score),MIN(score) FROM training_logs WHERE guild_id=? AND {col}=?",(guild_id,user_id)).fetchone()

    def set_trainer(self,guild_id,trainee_id,trainer_id):
        self.db.execute("INSERT INTO trainer_assignments(guild_id,trainee_id,trainer_id) VALUES(?,?,?) ON CONFLICT(guild_id,trainee_id) DO UPDATE SET trainer_id=excluded.trainer_id,assigned_at=CURRENT_TIMESTAMP",(guild_id,trainee_id,trainer_id));self.db.commit()

    def remove_trainer(self,guild_id,trainee_id):
        self.db.execute("DELETE FROM trainer_assignments WHERE guild_id=? AND trainee_id=?",(guild_id,trainee_id));self.db.commit()

    def trainer_for(self,guild_id,trainee_id):
        return self.db.execute("SELECT trainer_id,assigned_at FROM trainer_assignments WHERE guild_id=? AND trainee_id=?",(guild_id,trainee_id)).fetchone()

    # Manually recorded GMRP combat outcomes; never inferred from radar.
    def add_engagement(self,guild_id,actor_id,killer,target,outcome,state,evidence):
        cur=self.db.execute("INSERT INTO engagement_logs(guild_id,actor_id,killer_callsign,target_callsign,outcome,state,evidence) VALUES(?,?,?,?,?,?,?)",(guild_id,actor_id,self.norm(killer),self.norm(target),outcome,state,evidence[:700]));self.db.commit();return cur.lastrowid

    def engagements(self,guild_id,callsign,limit=10):
        c=self.norm(callsign)
        return self.db.execute("SELECT id,killer_callsign,target_callsign,outcome,state,evidence,created_at FROM engagement_logs WHERE guild_id=? AND (killer_callsign=? OR target_callsign=?) ORDER BY id DESC LIMIT ?",(guild_id,c,c,min(limit,25))).fetchall()

    def kill_leaderboard(self,guild_id,limit=10,validated_only=True):
        extra="AND state='OFFICIALLY_VALIDATED'" if validated_only else ""
        return self.db.execute(f"SELECT killer_callsign,COUNT(*) FROM engagement_logs WHERE guild_id=? AND outcome='KILL' {extra} GROUP BY killer_callsign ORDER BY 2 DESC,1 ASC LIMIT ?",(guild_id,min(limit,25))).fetchall()

    def reset_engagements(self,guild_id):
        self.db.execute("DELETE FROM engagement_logs WHERE guild_id=?",(guild_id,));self.db.commit()

    # Leave of absence.
    def start_loa(self,guild_id,user_id,reason,days=None):
        self.end_loa(guild_id,user_id)
        now=int(time.time());ends=now+int(days*86400) if days else None
        cur=self.db.execute("INSERT INTO loa(guild_id,user_id,reason,started_at,ends_at) VALUES(?,?,?,?,?)",(guild_id,user_id,reason[:500],now,ends));self.db.commit();return cur.lastrowid

    def end_loa(self,guild_id,user_id):
        self.db.execute("UPDATE loa SET ended_at=? WHERE guild_id=? AND user_id=? AND ended_at IS NULL",(int(time.time()),guild_id,user_id));self.db.commit()

    def active_loa(self,guild_id,limit=50):
        return self.db.execute("SELECT id,user_id,reason,started_at,ends_at FROM loa WHERE guild_id=? AND ended_at IS NULL ORDER BY started_at DESC LIMIT ?",(guild_id,min(limit,100))).fetchall()

    # Reminders.
    def add_reminder(self,guild_id,user_id,channel_id,due_at,message):
        cur=self.db.execute("INSERT INTO reminders(guild_id,user_id,channel_id,due_at,message) VALUES(?,?,?,?,?)",(guild_id,user_id,channel_id,int(due_at),message[:500]));self.db.commit();return cur.lastrowid

    def due_reminders(self,now=None,limit=25):
        now=int(now or time.time())
        return self.db.execute("SELECT id,user_id,channel_id,message FROM reminders WHERE sent=0 AND due_at<=? ORDER BY due_at ASC LIMIT ?",(now,min(limit,100))).fetchall()

    def mark_reminder_sent(self,rid):
        self.db.execute("UPDATE reminders SET sent=1 WHERE id=?",(rid,));self.db.commit()

    # Watchlist.
    def add_watch(self,guild_id,query,reason,created_by):
        cur=self.db.execute("INSERT INTO watchlist(guild_id,query,reason,created_by) VALUES(?,?,?,?)",(guild_id,self.norm(query),reason[:500],created_by));self.db.commit();return cur.lastrowid

    def remove_watch(self,guild_id,watch_id):
        self.db.execute("UPDATE watchlist SET active=0 WHERE guild_id=? AND id=?",(guild_id,watch_id));self.db.commit()

    def watches(self,guild_id=None):
        if guild_id is None:
            return self.db.execute("SELECT id,guild_id,query,reason,created_by FROM watchlist WHERE active=1 ORDER BY id DESC").fetchall()
        return self.db.execute("SELECT id,guild_id,query,reason,created_by FROM watchlist WHERE guild_id=? AND active=1 ORDER BY id DESC",(guild_id,)).fetchall()
