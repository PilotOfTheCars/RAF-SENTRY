"""RAM-light GeoFS traffic + chat collector for RAF SENTRY.

The global radar uses GeoFS's slower ``/map`` snapshot.  Authenticated
``/update`` polling is retained for the local/session stream and is also the
source of GeoFS chat: responses can contain ``chatMessages`` and ``lastMsgId``.
When the bot-only chat archive is enabled, those messages are persisted through
``sentry.chat_store`` before the cursor advances.

Account/session values are read only from environment secrets and are never
returned by status endpoints.
"""
import asyncio
import json
import os
import time
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from sentry.chat_store import chat_archive


def _form_pairs(data):
    """Encode nested values the same way jQuery-style form posts do."""
    out = []

    def walk(key, value):
        if isinstance(value, dict):
            for sub_key, sub_value in value.items():
                walk(f"{key}[{sub_key}]", sub_value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(f"{key}[]", item)
        elif isinstance(value, bool):
            out.append((key, "true" if value else "false"))
        elif value is None:
            out.append((key, ""))
        else:
            out.append((key, str(value)))

    for key, value in data.items():
        walk(key, value)
    return out


def _derive_map_url(update_url):
    """Turn e.g. https://mps.geo-fs.com/update?l=4 into .../map."""
    try:
        parsed = urlsplit(update_url)
        if not parsed.scheme or not parsed.netloc:
            return "https://mps.geo-fs.com/map"
        return urlunsplit((parsed.scheme, parsed.netloc, "/map", "", ""))
    except Exception:
        return "https://mps.geo-fs.com/map"


def _chat_feed_present(data):
    """Return True when a GeoFS /update response exposes the chat protocol."""
    return isinstance(data, dict) and (
        isinstance(data.get("chatMessages"), list)
        or isinstance(data.get("lastMsgId"), int)
    )


class HeadlessProbe:
    def __init__(self):
        self.enabled = os.getenv("GEOFS_HEADLESS_ENABLED", "false").lower() == "true"
        self.url = os.getenv("GEOFS_MULTIPLAYER_URL", "").strip()
        self.map_url = os.getenv("GEOFS_MAP_URL", "").strip() or _derive_map_url(self.url)
        self.account_id = os.getenv("GEOFS_ACCOUNT_ID", "").strip()
        self.session_id = os.getenv("GEOFS_SESSION_ID", "").strip()
        self.lat = float(os.getenv("GEOFS_LAT", "0"))
        self.lon = float(os.getenv("GEOFS_LON", "0"))
        self.alt_m = float(os.getenv("GEOFS_ALT_M", "0"))
        self.aircraft_id = int(os.getenv("GEOFS_AIRCRAFT_ID", "2"))
        self.interval = max(0.5, float(os.getenv("GEOFS_POLL_SECONDS", "0.5")))
        self.map_interval = max(5.0, float(os.getenv("GEOFS_MAP_SECONDS", "10")))

        self.state = "disabled"
        self.last_error = None
        self.contacts = {}
        self.server_user_count = None
        self.local_user_count = None
        self.map_user_count = None
        self.my_id = ""
        self.chat_message_id = 0
        self.server_time_offset_ms = 0.0

        self.poll_successes = 0
        self.last_http_status = None
        self.last_response_keys = []
        self.last_response_bytes = 0
        self.last_users_in_response = 0

        self.map_state = "disabled"
        self.map_poll_successes = 0
        self.map_last_http_status = None
        self.map_last_response_keys = []
        self.map_last_response_bytes = 0
        self.map_last_users_in_response = 0
        self.map_last_error = None
        self.map_last_success_monotonic = None

        # Chat-pipeline diagnostics.  These expose counts/status only, never
        # message text or session credentials.
        self.chat_feed_seen = False
        self.chat_last_batch_count = 0
        self.chat_messages_ingested = 0
        self.chat_last_archive_error = None

        self.local_update_suspended = False
        self._rejected_update_count = 0
        self.last_contact_update_monotonic = None
        self._task = None
        self._session = None

    @property
    def credentials_configured(self):
        return bool(self.account_id and self.session_id)

    async def start(self):
        if not self.enabled:
            self.state = "disabled"
            self.map_state = "disabled"
            return
        if not self.url:
            self.state = "awaiting_url"
            self.map_state = "awaiting_url"
            return
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._session and not self._session.closed:
            await self._session.close()

    def server_time_ms(self):
        return time.time() * 1000 + self.server_time_offset_ms

    def payload(self):
        # GeoFS uses ``ci`` as the last chat message ID already consumed.  It is
        # advanced only after the response has first been offered to ChatArchive.
        return {
            "acid": self.account_id,
            "sid": self.session_id,
            "id": self.my_id,
            "ac": self.aircraft_id,
            "co": [self.lat, self.lon, self.alt_m, 0, 0, 0],
            "ve": [0, 0, 0, 0, 0, 0],
            "st": {"gr": True, "as": 0},
            "ti": self.server_time_ms() if self.poll_successes else None,
            "m": "",
            "ci": self.chat_message_id,
        }

    async def _run(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        self.state = "connecting" if self.credentials_configured else "map_only"
        self.map_state = "connecting"
        next_map_at = 0.0

        while True:
            try:
                # /update is required for GeoFS chat.  Suspend only if GeoFS is
                # neither assigning the detached client nor exposing chat fields.
                if self.credentials_configured and not self.local_update_suspended:
                    await self._poll_update()

                now = time.monotonic()
                if now >= next_map_at:
                    await self._poll_map()
                    delay = 30.0 if self.map_last_http_status == 429 else self.map_interval
                    next_map_at = time.monotonic() + delay

                self._expire_contacts()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:160]

            await asyncio.sleep(self.interval)

    async def _archive_chat(self, data):
        """Persist any chat batch from a GeoFS /update response off-loop."""
        if not _chat_feed_present(data):
            return 0
        self.chat_feed_seen = True
        messages = data.get("chatMessages")
        self.chat_last_batch_count = len(messages) if isinstance(messages, list) else 0
        inserted = await asyncio.to_thread(chat_archive.ingest_response, data)
        self.chat_messages_ingested += max(0, int(inserted or 0))
        self.chat_last_archive_error = chat_archive.last_error
        return inserted

    async def _poll_update(self):
        try:
            request_started = time.time() * 1000
            async with self._session.post(self.url, data=_form_pairs(self.payload())) as response:
                text = await response.text()
                self.last_http_status = response.status
                self.last_response_bytes = len(text.encode("utf-8", errors="ignore"))
                if response.status >= 400:
                    raise RuntimeError(f"HTTP {response.status}: {text[:80]}")
                data = json.loads(text)
            request_finished = time.time() * 1000

            if not isinstance(data, dict):
                raise RuntimeError("GeoFS /update response was not a JSON object")

            self.last_response_keys = sorted(str(k)[:40] for k in data.keys())[:24]
            server_time = data.get("serverTime")
            if isinstance(server_time, (int, float)):
                midpoint = (request_started + request_finished) / 2
                self.server_time_offset_ms = float(server_time) - midpoint

            # IMPORTANT: archive before _consume advances chat_message_id/ci.
            await self._archive_chat(data)
            chat_present = _chat_feed_present(data)
            self._consume(data, source="update")
            self.poll_successes += 1
            self.last_error = None

            if self.my_id:
                self._rejected_update_count = 0
                self.state = "connected"
            elif chat_present:
                # A detached collector can still be useful if GeoFS is serving
                # the chat cursor/messages.  Do not disable /update in that case.
                self._rejected_update_count = 0
                self.state = "chat_feed_connected"
            elif any(k in data for k in ("myId", "users", "userCount", "serverTime")):
                self._rejected_update_count += 1
                self.state = "session_rejected_or_unassigned"
                if self._rejected_update_count >= 3:
                    self.local_update_suspended = True
                    self.state = "global_map_mode"
            else:
                self.state = "protocol_mismatch"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.state = "degraded"
            self.last_error = f"{type(exc).__name__}: {exc}"[:160]

    async def _poll_map(self):
        """Fetch GeoFS's broad/global multiplayer snapshot."""
        try:
            async with self._session.get(
                self.map_url,
                headers={"Accept": "application/json"},
            ) as response:
                text = await response.text()
                self.map_last_http_status = response.status
                self.map_last_response_bytes = len(text.encode("utf-8", errors="ignore"))
                if response.status >= 400:
                    raise RuntimeError(f"HTTP {response.status}: {text[:80]}")
                data = json.loads(text)

            if not isinstance(data, dict):
                raise RuntimeError("GeoFS /map response was not a JSON object")

            self.map_last_response_keys = sorted(str(k)[:40] for k in data.keys())[:24]
            self._consume(data, source="map")
            self.map_poll_successes += 1
            self.map_last_success_monotonic = time.monotonic()
            self.map_last_error = None
            self.map_state = "connected"

            if not self.my_id and not self.chat_feed_seen:
                self.state = "global_map_connected"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.map_state = "degraded"
            self.map_last_error = f"{type(exc).__name__}: {exc}"[:160]

    def _consume(self, data, source):
        if source == "update":
            assigned = data.get("myId")
            if assigned not in (None, ""):
                self.my_id = str(assigned)

            if isinstance(data.get("userCount"), int):
                self.local_user_count = data["userCount"]
            if isinstance(data.get("lastMsgId"), int):
                self.chat_message_id = data["lastMsgId"]
        elif source == "map" and isinstance(data.get("userCount"), int):
            self.map_user_count = data["userCount"]

        users = data.get("users", [])
        if isinstance(users, dict):
            users = list(users.values())
        if not isinstance(users, list):
            users = []

        if source == "map":
            self.map_last_users_in_response = len(users)
            self.server_user_count = self.map_user_count
            self.last_http_status = self.map_last_http_status
            self.last_response_keys = self.map_last_response_keys
            self.last_response_bytes = self.map_last_response_bytes
            self.last_users_in_response = len(users)
        elif self.map_poll_successes == 0:
            self.server_user_count = self.local_user_count
            self.last_users_in_response = len(users)

        now = time.monotonic()
        updated = 0
        for user in users:
            if not isinstance(user, dict) or not isinstance(user.get("co"), list):
                continue
            uid = str(user.get("id") or "")
            if not uid or uid == self.my_id:
                continue
            co = user["co"]
            if len(co) < 3:
                continue

            self.contacts[uid] = {
                "id": uid,
                "account_id": user.get("acid"),
                "callsign": str(user.get("cs") or "UNKNOWN")[:64],
                "aircraft": user.get("ac"),
                "co": co[:6],
                "ve": (user.get("ve") or [])[:6] if isinstance(user.get("ve"), list) else [],
                "st": user.get("st") if isinstance(user.get("st"), dict) else {},
                "packet_time": user.get("ti"),
                "source": source,
                "seen": now,
            }
            updated += 1

        if updated:
            self.last_contact_update_monotonic = now

        self._expire_contacts(now)

    def _expire_contacts(self, now=None):
        now = time.monotonic() if now is None else now
        lifetime = max(30.0, self.map_interval * 3.0)
        for uid in [k for k, v in self.contacts.items() if now - v["seen"] > lifetime]:
            self.contacts.pop(uid, None)

    def status(self):
        return {
            "enabled": self.enabled,
            "state": self.state,
            "credentials_configured": self.credentials_configured,
            "contacts": len(self.contacts),
            "server_user_count": self.map_user_count if self.map_user_count is not None else self.local_user_count,
            "my_id_assigned": bool(self.my_id),
            "local_update_suspended": self.local_update_suspended,
            "poll_successes": self.poll_successes,
            "last_http_status": self.last_http_status,
            "last_response_keys": self.last_response_keys,
            "last_response_bytes": self.last_response_bytes,
            "last_users_in_response": self.last_users_in_response,
            "last_error": self.last_error,
            "chat_feed_seen": self.chat_feed_seen,
            "chat_cursor": self.chat_message_id,
            "chat_last_batch_count": self.chat_last_batch_count,
            "chat_messages_ingested_this_process": self.chat_messages_ingested,
            "chat_archive_enabled": chat_archive.enabled,
            "chat_archive_last_error": self.chat_last_archive_error,
            "map_state": self.map_state,
            "map_poll_successes": self.map_poll_successes,
            "map_last_http_status": self.map_last_http_status,
            "map_last_response_keys": self.map_last_response_keys,
            "map_last_response_bytes": self.map_last_response_bytes,
            "map_last_users_in_response": self.map_last_users_in_response,
            "map_user_count": self.map_user_count,
            "map_last_error": self.map_last_error,
        }


headless_probe = HeadlessProbe()
