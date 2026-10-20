import json
import os
import tempfile
import unittest

os.environ.setdefault("SENTRY_DB_PATH", os.path.join(tempfile.gettempdir(), "raf-sentry-geofs-chat-test.sqlite3"))
os.environ.setdefault("SENTRY_CHAT_BOT_ONLY_MODE", "false")
os.environ.pop("DATABASE_URL", None)

import sentry.headless_probe as hp


SAMPLE = {
    "myId": "4335605638136",
    "userCount": 1054,
    "users": [],
    "chatMessages": [
        {
            "uid": "4338763347782",
            "acid": 458448,
            "cs": "BOT [UK]",
            "rs": "r1",
            "msg": "FOX%202%20BRAA%20090%2F15",
        }
    ],
    "lastMsgId": 2062,
    "serverTime": 1762433925624,
}


class FakeArchive:
    enabled = True
    last_error = None

    def __init__(self):
        self.seen = []

    def ingest_response(self, data):
        # Capture a copy so the test verifies the raw GeoFS response reaches
        # the archive before the probe advances its ci cursor.
        self.seen.append((json.loads(json.dumps(data)), data.get("lastMsgId")))
        return len(data.get("chatMessages") or [])


class FakeResponse:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self):
        return json.dumps(SAMPLE)


class FakeSession:
    def post(self, *args, **kwargs):
        return FakeResponse()


class GeoFSChatPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_update_response_is_archived_and_cursor_advances(self):
        original = hp.chat_archive
        fake = FakeArchive()
        hp.chat_archive = fake
        try:
            probe = hp.HeadlessProbe()
            probe._session = FakeSession()
            await probe._poll_update()

            self.assertEqual(len(fake.seen), 1)
            self.assertEqual(fake.seen[0][1], 2062)
            self.assertEqual(probe.chat_message_id, 2062)
            self.assertTrue(probe.chat_feed_seen)
            self.assertEqual(probe.chat_last_batch_count, 1)
            self.assertEqual(probe.chat_messages_ingested, 1)
            self.assertEqual(probe.state, "connected")
        finally:
            hp.chat_archive = original

    def test_chat_protocol_detection(self):
        self.assertTrue(hp._chat_feed_present({"chatMessages": []}))
        self.assertTrue(hp._chat_feed_present({"lastMsgId": 7}))
        self.assertFalse(hp._chat_feed_present({"users": []}))


if __name__ == "__main__":
    unittest.main()
