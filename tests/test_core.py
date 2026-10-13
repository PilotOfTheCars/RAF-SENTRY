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

    def test_response(self):
        self.assertIn("＠everyone", respond("incursion", callsign="@everyone", visits=6))

    def test_store(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(str(Path(directory) / "test.db"))
            self.assertEqual(store.record(123, "plAAF-21"), 1)
            self.assertEqual(store.record(123, "PLAAF-21"), 2)
            self.assertEqual(store.count(456, "PLAAF-21"), 0)
            store.db.close()


if __name__ == "__main__":
    unittest.main()
