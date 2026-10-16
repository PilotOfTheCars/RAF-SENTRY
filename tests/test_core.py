import json
import tempfile
import unittest
from pathlib import Path

from sentry.registry import classify_callsign
from sentry.engine import respond
from sentry.storage import Store


class CoreTests(unittest.TestCase):
    def test_force(self):
        self.assertEqual(classify_callsign("PLAAF-21")["name"], "Chinese Empire")
        self.assertEqual(classify_callsign("[U]-47")["status"], "HOSTILE_BY_RAF_POLICY")
        self.assertEqual(classify_callsign("RAAF-04")["status"], "DIPLOMACY_UNDETERMINED")

    def test_force_tag_anywhere(self):
        self.assertEqual(classify_callsign("[EVENT] POTC [UK]")["tag"], "UK")
        self.assertEqual(classify_callsign("POTC-UK-01")["tag"], "UK")
        self.assertEqual(classify_callsign("USAIR123")["tag"], "")
        self.assertEqual(classify_callsign("[UK] [RAAF] TEST")["status"], "AMBIGUOUS")

    def test_response(self):
        self.assertIn("＠everyone", respond("incursion", callsign="@everyone", visits=6))

    def test_store(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(str(Path(directory) / "test.db"))
            self.assertEqual(store.record(123, "plAAF-21"), 1)
            self.assertEqual(store.record(123, "PLAAF-21"), 2)
            self.assertEqual(store.count(456, "PLAAF-21"), 0)
            store.db.close()

    def test_territory_config_shape(self):
        data = json.loads(Path("data/mrp_territories.json").read_text("utf-8"))
        self.assertEqual(data["our_force"], "UK")
        self.assertIn("UK", data["territories"])
        self.assertEqual(data["coverage_status"], "COUNTRY_SNAPPED_FROM_APPROXIMATE_GMRP_RASTER")
        self.assertTrue(data["territories"]["UK"].get("snap_raster_to_countries"))
        polygons = data["territories"]["UK"]["custom_polygons"]
        self.assertGreaterEqual(len(polygons), 40)
        self.assertEqual(data["digitisation"]["polygon_count"], len(polygons))
        self.assertGreater(data["digitisation"]["vertex_count"], 300)
        self.assertEqual(data["digitisation"]["projection"], "Robinson")


if __name__ == "__main__":
    unittest.main()
