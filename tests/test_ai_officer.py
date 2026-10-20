import tempfile
import unittest
from pathlib import Path

from sentry.ai_officer import (
    AIUsageStore,
    DEFAULT_MODEL,
    FREE_MODEL_ALLOWLIST,
    extract_completion_text,
    make_messages,
    neutralise_mentions,
)


class AIOfficerTests(unittest.TestCase):
    def test_default_model_is_explicitly_free_allowlisted(self):
        self.assertIn(DEFAULT_MODEL, FREE_MODEL_ALLOWLIST)

    def test_extract_cloudflare_openai_completion(self):
        payload = {
            "result": {
                "choices": [
                    {"message": {"role": "assistant", "content": "Observed: 3 tracks."}}
                ]
            },
            "success": True,
        }
        self.assertEqual(extract_completion_text(payload), "Observed: 3 tracks.")

    def test_extract_legacy_response_shape(self):
        self.assertEqual(extract_completion_text({"result": {"response": "hello"}}), "hello")

    def test_mentions_are_neutralised(self):
        text = neutralise_mentions("@everyone @here <@123> <@&456>")
        self.assertNotIn("@everyone", text)
        self.assertNotIn("@here", text)
        self.assertIn("＠everyone", text)

    def test_evidence_packet_is_bounded(self):
        messages = make_messages("status?", {"blob": "x" * 50000}, [])
        self.assertLess(len(messages[-1]["content"]), 14500)

    def test_usage_reservation_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "ai.db")
            one = AIUsageStore(path)
            result = one.reserve()
            self.assertTrue(result["ok"])
            one.db.close()
            two = AIUsageStore(path)
            self.assertEqual(two.status()["used"], 1)
            two.db.close()


if __name__ == "__main__":
    unittest.main()
