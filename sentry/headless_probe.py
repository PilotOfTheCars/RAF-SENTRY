"""RAM-light browserless multiplayer probe framework.

The target URL is supplied by deployment configuration. This module does not
contain login/session handling and is disabled by default.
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
        self.lat = float(os.getenv("GEOFS_LAT", "0"))
        self.lon = float(os.getenv("GEOFS_LON", "0"))
        self.alt_m = float(os.getenv("GEOFS_ALT_M", "0"))
        self.interval = max(0.5, float(os.getenv("GEOFS_POLL_SECONDS", "0.5")))
        self.state = "disabled"
        self.last_error = None
        self.contacts = {}
        self.server_user_count = None
        self.my_id = ""
        self.poll_successes = 0
        self.last_http_status = None
        self.last_response_keys = []
        self.last_response_bytes = 0
        self._task = None
        self._session = None

    async def start(self):
        if not self.enabled:
            self.state = "disabled"
            return
        if not self.url:
            self.state = "awaiting_url"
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

    def payload(self):
        return {
            "id": self.my_id,
            "ac": 2,
            "co": [self.lat, self.lon, self.alt_m, 0, 0, 0],
            "ve": [0, 0, 0, 0, 0, 0],
            "st": {"gr": True, "as": 0},
            "ti": time.time() * 1000,
            "m": "",
            "ci": 0,
        }

    async def _run(self):
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        self.state = "connecting"
        while True:
            try:
                async with self._session.post(self.url, data=_form_pairs(self.payload())) as response:
                    text = await response.text()
                    self.last_http_status = response.status
                    self.last_response_bytes = len(text.encode("utf-8", errors="ignore"))
                    if response.status >= 400:
                        raise RuntimeError(f"HTTP {response.status}: {text[:80]}")
                    data = json.loads(text)
                if not isinstance(data, dict):
                    raise RuntimeError("GeoFS response was not a JSON object")
                self.last_response_keys = sorted(str(k)[:40] for k in data.keys())[:24]
                self._consume(data)
                self.poll_successes += 1
                # Transport success is not the same thing as a complete multiplayer handshake.
                if self.my_id:
                    self.state = "connected"
                elif any(k in data for k in ("myId", "users", "userCount", "serverTime")):
                    self.state = "awaiting_session"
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
        if data.get("myId") is not None:
            self.my_id = str(data["myId"])
        if isinstance(data.get("userCount"), int):
            self.server_user_count = data["userCount"]
        now = time.monotonic()
        users = data.get("users", [])
        if not isinstance(users, list):
            users = []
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
                "callsign": str(user.get("cs") or "UNKNOWN")[:64],
                "aircraft": user.get("ac"),
                "co": co[:6],
                "seen": now,
            }
        for uid in [k for k, v in self.contacts.items() if now - v["seen"] > 30]:
            self.contacts.pop(uid, None)

    def status(self):
        return {
            "enabled": self.enabled,
            "state": self.state,
            "contacts": len(self.contacts),
            "server_user_count": self.server_user_count,
            "my_id_assigned": bool(self.my_id),
            "poll_successes": self.poll_successes,
            "last_http_status": self.last_http_status,
            "last_response_keys": self.last_response_keys,
            "last_response_bytes": self.last_response_bytes,
            "last_error": self.last_error,
        }


headless_probe = HeadlessProbe()
