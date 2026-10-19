import os
import tempfile
import time
import unittest

from sentry.strategic_store import StrategicStore, summarise_contacts


class FakeTerritory:
    ready = True

    def locate(self, lat, lon):
        if lat > 0:
            return {"inside": True, "zone": "TEST SECTOR", "penetration_nm": 12.0}
        return {"inside": False}


class StrategicIntelTests(unittest.TestCase):
    def make_store(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        store = StrategicStore(os.path.join(td.name, "intel.sqlite3"))
        self.addCleanup(store.db.close)
        return store

    def test_summarise_contacts_and_sector_pressure(self):
        now = time.monotonic()
        contacts = [
            {"callsign": "RAF [UK] 1", "co": [10, 20, 1000], "seen": now},
            {"callsign": "OTHER [USA] 2", "co": [11, 21, 1000], "seen": now},
            {"callsign": "CIVIL", "co": [-5, 10, 1000], "seen": now},
        ]
        s = summarise_contacts(contacts, FakeTerritory(), now_monotonic=now)
        self.assertEqual(s["total_tracks"], 3)
        self.assertEqual(s["raf_tracks"], 1)
        self.assertEqual(s["foreign_tracks"], 1)
        self.assertEqual(s["foreign_inside_raf"], 1)
        self.assertEqual(s["sector_counts"]["TEST SECTOR"]["USA"], 1)

    def test_reliability_and_force_baseline(self):
        store = self.make_store()
        now = int(time.time())
        for i in range(20):
            bucket = now - (20 - i) * 300
            store.save_snapshot({
                "total_tracks": 10,
                "recognised_tracks": 3,
                "raf_tracks": 1,
                "foreign_tracks": 2,
                "untagged_tracks": 7,
                "foreign_inside_raf": 0,
                "force_counts": {"USA": 2, "UK": 1},
                "sector_counts": {},
            }, True, 10, bucket_unix=bucket)
        baseline = store.force_baseline("USA", days=7, exclude_minutes=0)
        self.assertGreaterEqual(baseline["samples"], 20)
        self.assertEqual(baseline["mean"], 2.0)
        rel = store.reliability(24)
        self.assertGreater(rel["samples"], 0)
        self.assertEqual(rel["feed_live_pct"], 100.0)

    def test_memory_search(self):
        store = self.make_store()
        mid = store.add_memory(123, "LESSON", "Northern patrol", "Fuel planning mattered", "RTB safely", "Stage tanker earlier", "patrol north", 99)
        self.assertGreater(mid, 0)
        rows = store.search_memory(123, "tanker", 10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Northern patrol")


if __name__ == "__main__":
    unittest.main()
