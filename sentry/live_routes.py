"""Short-lived observed flight tracks shared by web and Discord.

No inferred destinations or real-world identities. Expire observations after
15 minutes, with bounded memory and no persistent non-member location history.
"""
from collections import defaultdict, deque
import math
import time

TTL_SECONDS = 900
MAX_TRACKS = 3000
MAX_POINTS = 90
SAMPLE_SECONDS = 10

class LiveRoutes:
    def __init__(self):
        self.routes = {}
        self.last_sample = {}

    def update(self, contacts):
        now = time.monotonic()
        for c in contacts:
            ident = str(c.get("id") or "")
            if not ident or now - self.last_sample.get(ident, -1e9) < SAMPLE_SECONDS:
                continue
            co = c.get("co") or []
            try:
                lat, lon, alt = map(float, co[:3])
                if not all(map(math.isfinite, (lat, lon, alt))) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    continue
            except (TypeError, ValueError):
                continue
            if ident not in self.routes and len(self.routes) >= MAX_TRACKS:
                self.cleanup(now, force=True)
                if len(self.routes) >= MAX_TRACKS:
                    continue
            route = self.routes.setdefault(ident, deque(maxlen=MAX_POINTS))
            route.append({"lat": round(lat, 5), "lon": round(lon, 5),
                          "alt_ft": round(alt * 3.28084), "t": int(time.time())})
            self.last_sample[ident] = now
        self.cleanup(now)

    def cleanup(self, now=None, force=False):
        now = time.monotonic() if now is None else now
        for ident, t in list(self.last_sample.items()):
            if now - t > TTL_SECONDS:
                self.last_sample.pop(ident, None)
                self.routes.pop(ident, None)
        if force and len(self.routes) >= MAX_TRACKS:
            oldest = sorted(self.last_sample, key=self.last_sample.get)[:max(1, MAX_TRACKS // 10)]
            for ident in oldest:
                self.routes.pop(ident, None)
                self.last_sample.pop(ident, None)

    def get(self, ident):
        self.cleanup()
        return list(self.routes.get(str(ident), ()))

live_routes = LiveRoutes()
