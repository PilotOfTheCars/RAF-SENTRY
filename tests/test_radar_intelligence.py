"""Deterministic tests for derived live radar intelligence."""
import unittest
from sentry.radar_intelligence import analyze, distance_nm

class RadarIntelligenceTests(unittest.TestCase):
    def track(self, ident, lat, lon, alt=10000, heading=90, age=1):
        return {"id": ident, "lat": lat, "lon": lon, "alt_ft": alt,
                "heading": heading, "age_s": age, "tag": "UK", "aircraft": 2}

    def test_formation_and_nearest(self):
        tracks = [self.track("a", 51, 0), self.track("b", 51, 0.02)]
        result = analyze(tracks)
        self.assertEqual(len(result["possible_formation_pairs"]), 1)
        self.assertEqual(tracks[0]["nearest_contact"]["track_id"], "b")
        self.assertEqual(len(result["close_encounters"]), 1)

    def test_different_heading_not_formation(self):
        tracks = [self.track("a", 51, 0), self.track("b", 51, 0.02, heading=270)]
        self.assertFalse(analyze(tracks)["possible_formation_pairs"])

    def test_stale_excluded(self):
        tracks = [self.track("a", 51, 0), self.track("b", 51, 0.02, age=100)]
        self.assertEqual(analyze(tracks)["observed_tracks"], 1)
        self.assertIsNone(tracks[0]["nearest_contact"])

    def test_dateline(self):
        self.assertLess(distance_nm(self.track("a", 0, 179.99),
                                    self.track("b", 0, -179.99)), 2)

    def test_bounded(self):
        tracks = [self.track(str(i), 0, i * 0.01) for i in range(5)]
        result = analyze(tracks, max_contacts=2)
        self.assertFalse(result["analysis_complete"])
        self.assertEqual(result["observed_tracks"], 2)

if __name__ == "__main__":
    unittest.main()
