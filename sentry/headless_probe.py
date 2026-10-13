"""RAM-light browserless GeoFS multiplayer client.

This mirrors only the normal multiplayer update fields needed to join with a
legitimate GeoFS session and converts returned users into lightweight virtual
radar contacts. Account/session values are read only from environment secrets
and are never exposed by status endpoints.
"""
import asyncio
import json
import os
import time
import aiohttp


def _form_pairs(data):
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


class HeadlessProbe:
    def __init__(self):
        self.enabled = os.getenv("GEOFS_HEADLESS_ENABLED", "false").lower() == "true"
        self.url = os.getenv("GEOFS_MULTIPLAYER_URL", "").strip()
        self.account_id = os.getenv("GEOFS_ACCOUNT_ID", "").strip()
        self.session_id = os.getenv("GEOFS_SESSION_ID", "").strip()
        self.lat = float(os.getenv("GEOFS_LAT", "0"))
        self.lon = float(os.getenv("GEOFS_LON", "0"))
        self.alt_m = float(os.getenv("GEOFS_ALT_M", "0"))
        self.aircraft_id = int(os.getenv("GEOFS_AIRCRAFT_ID", "2"))
        self.interval = max(0.5, float(os.getenv("GEOFS_POLL_SECONDS", "0.5")))

        self.state = "disabled"
        self.last_error = None
        self.contacts = {}
        self.server_user_count = None
        self.my_id = ""
        self.chat_message_id = 0
        self.server_time_offset_ms = 0.0
        self.poll_successes = 0
        self.last_http_status = None
        self.last_response_keys = []
        self.last_response_bytes = 0
        self.last_users_in_response = 0
        self.last_contact_update_monotonic = None
        self._task = None
        self._session = None

    @property
    def credentials_configured(self):
        return bool(self.account_id and self.session_id)

    async def start(self):
        if not self.enabled:
            self.state = "disabled"
            return
        if not self.url:
            self.state = "awaiting_url"
            return
        # Do not hammer the multiplayer endpoint with an incomplete pseudo-client.
        if not self.credentials_configured:
            self.state = "awaiting_session_credentials"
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
        # Matches the normal GeoFS multiplayer update shape: the session proves
        # who the client is; id is assigned by the multiplayer server afterward.
        return {
            "acid": self.account_id,
            "sid": self.session_id,
            "id": self.my_id,
            "ac": self.aircraft_id,
            "co": [self.lat, self.lon, self.alt_m, 0, 0, 0],
            "ve": [0, 0, 0, 0, 0, 0],
            "st": {"gr": 1, "as": 0},
            "ti": self.server_time_ms(),
            "m": "",
            "ci": self.chat_message_id,
        }

    async def _run(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        self.state = "connecting"
        while True:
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
                    raise RuntimeError("GeoFS response was not a JSON object")

                self.last_response_keys = sorted(str(k)[:40] for k in data.keys())[:24]
                server_time = data.get("serverTime")
                if isinstance(server_time, (int, float)):
                    midpoint = (request_started + request_finished) / 2
                    self.server_time_offset_ms = float(server_time) - midpoint

                self._consume(data)
                self.poll_successes += 1

                if self.my_id:
                    self.state = "connected"
                elif any(k in data for k in ("myId", "users", "userCount", "serverTime")):
                    self.state = "session_rejected_or_unassigned"
                else:
                    self.state = "protocol_mismatch"
                self.last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.state = "degraded"
                self.last_error = f"{type(exc).__name__}: {exc}"[:160]
            await asyncio.sleep(self.interval)

    def _consume(self, data):
        assigned = data.get("myId")
        if assigned not in (None, ""):
            self.my_id = str(assigned)

        if isinstance(data.get("userCount"), int):
            self.server_user_count = data["userCount"]
        if isinstance(data.get("lastMsgId"), int):
            self.chat_message_id = data["lastMsgId"]

        now = time.monotonic()
        users = data.get("users", [])
        if isinstance(users, dict):
            users = list(users.values())
        if not isinstance(users, list):
            users = []
        self.last_users_in_response = len(users)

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

            # This is the "virtual plane" used by the radar. No GeoFS/Cesium
            # model is required: one compact Python object represents one target.
            self.contacts[uid] = {
                "id": uid,
                "account_id": user.get("acid"),
                "callsign": str(user.get("cs") or "UNKNOWN")[:64],
                "aircraft": user.get("ac"),
                "co": co[:6],
                "ve": (user.get("ve") or [])[:6] if isinstance(user.get("ve"), list) else [],
                "st": user.get("st") if isinstance(user.get("st"), dict) else {},
                "packet_time": user.get("ti"),
                "seen": now,
            }
            updated += 1

        if updated:
            self.last_contact_update_monotonic = now

        # GeoFS ordinary-user lifetime is short; keeping a 30 s local expiry is
        # deliberately conservative and prevents stale aircraft staying forever.
        for uid in [k for k, v in self.contacts.items() if now - v["seen"] > 30]:
            self.contacts.pop(uid, None)

    def status(self):
        return {
            "enabled": self.enabled,
            "state": self.state,
            "credentials_configured": self.credentials_configured,
            "contacts": len(self.contacts),
            "server_user_count": self.server_user_count,
            "my_id_assigned": bool(self.my_id),
            "poll_successes": self.poll_successes,
            "last_http_status": self.last_http_status,
            "last_response_keys": self.last_response_keys,
            "last_response_bytes": self.last_response_bytes,
            "last_users_in_response": self.last_users_in_response,
            "last_error": self.last_error,
        }


headless_probe = HeadlessProbe()
