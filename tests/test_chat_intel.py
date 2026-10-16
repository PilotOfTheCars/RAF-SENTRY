import os
import tempfile
import unittest

os.environ.setdefault("SENTRY_DB_PATH", os.path.join(tempfile.gettempdir(), "raf-sentry-chat-test.sqlite3"))
os.environ.setdefault("SENTRY_CHAT_BOT_ONLY_MODE", "false")
os.environ.pop("DATABASE_URL", None)

from sentry.chat_store import classify_message, decode_message, chat_archive


class ChatIntelTests(unittest.TestCase):
    def test_decodes_geofs_chat(self):
        self.assertEqual(decode_message("FOX%202%20BRAA%20090%2F15"), "FOX 2 BRAA 090/15")

    def test_combat_and_mrp_classification(self):
        result = classify_message("TEST [UK]", "FOX 2, BRAA 090/15, engaging bandit")
        self.assertEqual(result["force_tag"], "UK")
        self.assertEqual(result["category"], "COMBAT")
        self.assertGreaterEqual(result["ops_score"], 4)
        self.assertTrue(result["is_operational"])

    def test_atc_classification(self):
        result = classify_message("CIVBOT", "Tower cleared takeoff runway 22, climb 5000")
        self.assertEqual(result["category"], "ATC")

    def test_bot_only_gate_defaults_closed(self):
        self.assertFalse(chat_archive.enabled)


if __name__ == "__main__":
    unittest.main()
