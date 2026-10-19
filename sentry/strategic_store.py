"""Persistent aggregate intelligence for RAF SENTRY.

This store deliberately works at force/sector/operation level.  It records
periodic aggregate snapshots from the public GeoFS picture, measured collector
health, RAF-territory pressure and staff-authored operational memory.  It does
not infer real-world identity or hostile intent.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from sentry.registry import classify_callsign

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
OUR_FORCE = os.getenv("SENTRY_OUR_FORCE", "UK").strip().upper() or "UK"
SNAPSHOT_SECONDS = max(60, int(os.getenv("SENTRY_INTEL_SNAPSHOT_SECONDS", "300")))
RETENTION_DAYS = max(7, int(os.getenv("SENTRY_INTEL_RETENTION_DAYS", "400")))


def _percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return ordered[index]


def _coords(contact):
    co = contact.get("co") or []
    try:
        lat, lon = float(co[0]), float(co[1])
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (TypeError, ValueError, IndexError):
        pass
    return None


def summarise_contacts(contacts, territory_engine=None, now_monotonic=None):
    """Create an aggregate intelligence snapshot from live contacts."""
    now_monotonic = time.monotonic() if now_monotonic is None else now_monotonic
    force_counts = Counter()
    sector_counts = defaultdict(Counter)
    recognised = raf = foreign = untagged = foreign_inside = 0
    ages = []

    for contact in contacts:
        cls = classify_callsign(str(contact.get("callsign") or ""))
        tag = str(cls.get("tag") or "").upper()
        if tag:
            recognised += 1
            force_counts[tag] += 1
            if tag == OUR_FORCE:
                raf += 1
            else:
                foreign += 1
        else:
            untagged += 1
            force_counts["UNTAGGED"] += 1

        try:
            ages.append(max(0.0, now_monotonic - float(contact.get("seen", now_monotonic))))
        except (TypeError, ValueError):
            pass

        if not tag or tag == OUR_FORCE or territory_engine is None or not getattr(territory_engine, "ready", False):
            continue
        point = _coords(contact)
        if not point:
            continue
        try:
            zone = territory_engine.locate(*point)
        except Exception:
            zone = None
        if zone and zone.get("inside"):
            foreign_inside += 1
            sector = str(zone.get("zone") or "RAF TERRITORY")[:80]
            sector_counts[sector][tag] += 1

    return {
        "total_tracks": len(contacts),
        "recognised_tracks": recognised,
        "raf_tracks": raf,
        "foreign_tracks": foreign,
        "untagged_tracks": untagged,
        "foreign_inside_raf": foreign_inside,
        "newest_age_s": min(ages) if ages else None,
        "oldest_age_s": max(ages) if ages else None,
        "force_counts": dict(force_counts),
        "sector_counts": {sector: dict(counts) for sector, counts in sector_counts.items()},
    }


class StrategicStore:
    def __init__(self, path=DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA busy_timeout=15000")
        self._last_cleanup = 0
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS strategic_snapshots (
            bucket_unix INTEGER PRIMARY KEY,
            captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            total_tracks INTEGER NOT NULL,
            recognised_tracks INTEGER NOT NULL,
            raf_tracks INTEGER NOT NULL,
            foreign_tracks INTEGER NOT NULL,
            untagged_tracks INTEGER NOT NULL,
            foreign_inside_raf INTEGER NOT NULL,
            feed_live INTEGER NOT NULL,
            map_users INTEGER,
            newest_age_s REAL,
            oldest_age_s REAL,
            force_counts_json TEXT NOT NULL,
            sector_counts_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_strategic_captured ON strategic_snapshots(bucket_unix DESC);

        CREATE TABLE IF NOT EXISTS operational_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            outcome TEXT NOT NULL DEFAULT '',
            lessons TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            actor_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_unix INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_memory_guild_time ON operational_memory(guild_id,id DESC);
        CREATE INDEX IF NOT EXISTS idx_memory_category ON operational_memory(guild_id,category,id DESC);
        """)
        self.db.commit()

    def save_snapshot(self, summary, feed_live, map_users=None, bucket_unix=None):
        now = int(time.time())
        bucket = int(bucket_unix if bucket_unix is not None else now - (now % SNAPSHOT_SECONDS))
        self.db.execute("""
            INSERT INTO strategic_snapshots(
                bucket_unix,total_tracks,recognised_tracks,raf_tracks,foreign_tracks,untagged_tracks,
                foreign_inside_raf,feed_live,map_users,newest_age_s,oldest_age_s,force_counts_json,sector_counts_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(bucket_unix) DO UPDATE SET
                captured_at=CURRENT_TIMESTAMP,total_tracks=excluded.total_tracks,
                recognised_tracks=excluded.recognised_tracks,raf_tracks=excluded.raf_tracks,
                foreign_tracks=excluded.foreign_tracks,untagged_tracks=excluded.untagged_tracks,
                foreign_inside_raf=excluded.foreign_inside_raf,feed_live=excluded.feed_live,
                map_users=excluded.map_users,newest_age_s=excluded.newest_age_s,oldest_age_s=excluded.oldest_age_s,
                force_counts_json=excluded.force_counts_json,sector_counts_json=excluded.sector_counts_json
        """, (
            bucket, int(summary.get("total_tracks", 0)), int(summary.get("recognised_tracks", 0)),
            int(summary.get("raf_tracks", 0)), int(summary.get("foreign_tracks", 0)),
            int(summary.get("untagged_tracks", 0)), int(summary.get("foreign_inside_raf", 0)),
            1 if feed_live else 0, int(map_users) if isinstance(map_users, int) else None,
            summary.get("newest_age_s"), summary.get("oldest_age_s"),
            json.dumps(summary.get("force_counts") or {}, separators=(",", ":"), sort_keys=True),
            json.dumps(summary.get("sector_counts") or {}, separators=(",", ":"), sort_keys=True),
        ))
        if now - self._last_cleanup > 86400:
            cutoff = now - RETENTION_DAYS * 86400
            self.db.execute("DELETE FROM strategic_snapshots WHERE bucket_unix < ?", (cutoff,))
            self._last_cleanup = now
        self.db.commit()
        return bucket

    def capture(self, contacts, territory_engine, status):
        summary = summarise_contacts(contacts, territory_engine)
        live = status.get("map_state") == "connected" or status.get("state") in {"connected", "global_map_connected"}
        users = status.get("map_user_count", status.get("server_user_count"))
        self.save_snapshot(summary, live, users)
        return summary

    def _snapshot_rows(self, hours=24):
        since = int(time.time()) - max(1, int(hours)) * 3600
        return self.db.execute(
            "SELECT * FROM strategic_snapshots WHERE bucket_unix>=? ORDER BY bucket_unix ASC", (since,)
        ).fetchall()

    def reliability(self, hours=24):
        rows = self._snapshot_rows(hours)
        if not rows:
            return {"samples": 0, "coverage_pct": 0.0, "feed_live_pct": 0.0, "history_hours": 0.0, "latest_age_min": None}
        now = int(time.time())
        first = int(rows[0]["bucket_unix"])
        latest = int(rows[-1]["bucket_unix"])
        requested_start = now - max(1, int(hours)) * 3600
        observed_start = max(first, requested_start)
        expected = max(1, int((max(0, now - observed_start)) / SNAPSHOT_SECONDS) + 1)
        coverage = min(100.0, len(rows) * 100.0 / expected)
        live = sum(int(r["feed_live"] or 0) for r in rows) * 100.0 / len(rows)
        return {
            "samples": len(rows),
            "coverage_pct": round(coverage, 1),
            "feed_live_pct": round(live, 1),
            "history_hours": round(max(0, now - first) / 3600, 1),
            "latest_age_min": round(max(0, now - latest) / 60, 1),
        }

    def activity_summary(self, hours=24):
        rows = self._snapshot_rows(hours)
        if not rows:
            return {"samples": 0, "reliability": self.reliability(hours), "force_peaks": [], "force_averages": []}
        totals = [int(r["total_tracks"]) for r in rows]
        foreign = [int(r["foreign_tracks"]) for r in rows]
        inside = [int(r["foreign_inside_raf"]) for r in rows]
        sums = Counter()
        peaks = Counter()
        for row in rows:
            try:
                counts = json.loads(row["force_counts_json"] or "{}")
            except Exception:
                counts = {}
            for tag, value in counts.items():
                if tag == "UNTAGGED":
                    continue
                value = int(value or 0)
                sums[tag] += value
                peaks[tag] = max(peaks[tag], value)
        averages = [(tag, round(total / len(rows), 2)) for tag, total in sums.items()]
        averages.sort(key=lambda x: (-x[1], x[0]))
        peak_list = sorted(peaks.items(), key=lambda x: (-x[1], x[0]))
        return {
            "samples": len(rows),
            "avg_tracks": round(statistics.fmean(totals), 1),
            "peak_tracks": max(totals),
            "avg_foreign": round(statistics.fmean(foreign), 1),
            "peak_foreign": max(foreign),
            "peak_foreign_inside_raf": max(inside),
            "force_peaks": peak_list[:20],
            "force_averages": averages[:20],
            "reliability": self.reliability(hours),
        }

    def force_baseline(self, tag, days=7, exclude_minutes=15):
        tag = str(tag or "").upper().strip("[]")[:24]
        now = int(time.time())
        since = now - max(1, int(days)) * 86400
        until = now - max(0, int(exclude_minutes)) * 60
        rows = self.db.execute(
            "SELECT force_counts_json FROM strategic_snapshots WHERE bucket_unix BETWEEN ? AND ? ORDER BY bucket_unix",
            (since, until),
        ).fetchall()
        values = []
        for row in rows:
            try:
                values.append(int(json.loads(row[0] or "{}").get(tag, 0) or 0))
            except Exception:
                values.append(0)
        if not values:
            return {"tag": tag, "samples": 0, "mean": 0.0, "median": 0.0, "std": 0.0, "max": 0, "p95": 0.0}
        return {
            "tag": tag,
            "samples": len(values),
            "mean": round(statistics.fmean(values), 2),
            "median": round(statistics.median(values), 2),
            "std": round(statistics.pstdev(values), 2) if len(values) > 1 else 0.0,
            "max": max(values),
            "p95": round(_percentile(values, 0.95), 2),
        }

    def force_window(self, tag, hours=24):
        tag = str(tag or "").upper().strip("[]")[:24]
        rows = self._snapshot_rows(hours)
        values = []
        for row in rows:
            try:
                values.append(int(json.loads(row["force_counts_json"] or "{}").get(tag, 0) or 0))
            except Exception:
                values.append(0)
        if not values:
            return {"tag": tag, "samples": 0, "mean": 0.0, "max": 0, "present_pct": 0.0}
        return {
            "tag": tag,
            "samples": len(values),
            "mean": round(statistics.fmean(values), 2),
            "max": max(values),
            "present_pct": round(sum(1 for v in values if v > 0) * 100 / len(values), 1),
        }

    def detect_anomalies(self, current_force_counts, days=7):
        results = []
        for tag, current in sorted((current_force_counts or {}).items()):
            if tag in {"UNTAGGED", OUR_FORCE}:
                continue
            current = int(current or 0)
            if current < 2:
                continue
            baseline = self.force_baseline(tag, days=days)
            if baseline["samples"] < 12:
                continue
            mean = baseline["mean"]
            std = baseline["std"]
            if baseline["max"] == 0:
                results.append({"tag": tag, "current": current, "label": "NEW PRESENCE", "severity": "HIGH", **baseline})
                continue
            threshold = max(3, math.ceil(mean + 2.5 * max(std, 0.5)))
            if current >= threshold and current >= max(2, mean * 1.6):
                ratio = current / max(mean, 0.25)
                severity = "HIGH" if ratio >= 3 or current >= baseline["max"] + 3 else "ELEVATED"
                results.append({"tag": tag, "current": current, "label": "ACTIVITY SURGE", "severity": severity, **baseline})
        results.sort(key=lambda x: (x["severity"] != "HIGH", -x["current"], x["tag"]))
        return results

    def intrusion_summary(self, hours=24):
        hours = min(max(int(hours), 1), 24 * 30)
        modifier = f"-{hours} hours"
        rows = self.db.execute("""
            SELECT COALESCE(force_tag,'?') AS force_tag, COALESCE(zone,'RAF TERRITORY') AS zone,
                   COUNT(*) AS n, MAX(penetration_nm) AS max_depth, MAX(entered_at) AS last_seen
            FROM territory_intrusions
            WHERE entered_at >= datetime('now', ?)
            GROUP BY force_tag, zone
            ORDER BY n DESC, max_depth DESC
        """, (modifier,)).fetchall()
        total = sum(int(r["n"]) for r in rows)
        return {
            "total": total,
            "groups": [dict(r) for r in rows[:30]],
        }

    def recent_sector_pressure(self, hours=6):
        rows = self._snapshot_rows(hours)
        totals = Counter()
        peaks = Counter()
        for row in rows:
            try:
                sectors = json.loads(row["sector_counts_json"] or "{}")
            except Exception:
                sectors = {}
            for sector, forces in sectors.items():
                value = sum(int(v or 0) for v in (forces or {}).values())
                totals[sector] += value
                peaks[sector] = max(peaks[sector], value)
        if not rows:
            return []
        out = []
        for sector, total in totals.items():
            out.append({"sector": sector, "avg_foreign": round(total / len(rows), 2), "peak_foreign": peaks[sector]})
        out.sort(key=lambda x: (-x["peak_foreign"], -x["avg_foreign"], x["sector"]))
        return out[:20]

    def add_memory(self, guild_id, category, title, summary, outcome, lessons, tags, actor_id):
        now = int(time.time())
        cur = self.db.execute("""
            INSERT INTO operational_memory(guild_id,category,title,summary,outcome,lessons,tags,actor_id,created_unix)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (
            int(guild_id), str(category)[:32].upper(), str(title)[:120], str(summary)[:1800],
            str(outcome)[:1200], str(lessons)[:1200], str(tags)[:240], int(actor_id), now,
        ))
        self.db.commit()
        return cur.lastrowid

    def recent_memory(self, guild_id, limit=10):
        return self.db.execute("""
            SELECT id,category,title,summary,outcome,lessons,tags,actor_id,created_at
            FROM operational_memory WHERE guild_id=? ORDER BY id DESC LIMIT ?
        """, (int(guild_id), min(max(int(limit), 1), 25))).fetchall()

    def search_memory(self, guild_id, query, limit=10):
        q = f"%{str(query or '')[:120]}%"
        return self.db.execute("""
            SELECT id,category,title,summary,outcome,lessons,tags,actor_id,created_at
            FROM operational_memory
            WHERE guild_id=? AND (title LIKE ? COLLATE NOCASE OR summary LIKE ? COLLATE NOCASE OR
                outcome LIKE ? COLLATE NOCASE OR lessons LIKE ? COLLATE NOCASE OR tags LIKE ? COLLATE NOCASE)
            ORDER BY id DESC LIMIT ?
        """, (int(guild_id), q, q, q, q, q, min(max(int(limit), 1), 25))).fetchall()


strategic_store = StrategicStore()
