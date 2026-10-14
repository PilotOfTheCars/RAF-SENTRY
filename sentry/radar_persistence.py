"""Production write-throttling for the global radar statistics store.

GeoFS /map can contain roughly a thousand contacts per snapshot. The legacy
statistics function commits once per contact; doing that every ~10 seconds is
unnecessarily expensive on a small Render instance. This extension preserves
immediate writes for callsign/force/aircraft changes and otherwise samples each
pilot at a bounded interval.
"""
import os
import time

from discord.ext import commands

import sentry.radar as radar

SAMPLE_SECONDS = max(30.0, float(os.getenv("SENTRY_STATS_SAMPLE_SECONDS", "120")))

_original_upsert = radar.STORE.upsert_geofs_pilot
_last_write = {}
_last_signature = {}


def _throttled_upsert(pilot_key, acid, callsign, force, aircraft, lat, lon, alt_ft, speed_kt, distance_delta_nm=0.0):
    now = time.monotonic()
    signature = (str(callsign or ""), str(force or ""), str(aircraft))
    previous_signature = _last_signature.get(pilot_key)
    due = now - _last_write.get(pilot_key, 0.0) >= SAMPLE_SECONDS
    changed = previous_signature is not None and previous_signature != signature
    first = pilot_key not in _last_write

    if first or changed or due:
        _last_write[pilot_key] = now
        _last_signature[pilot_key] = signature
        return _original_upsert(
            pilot_key, acid, callsign, force, aircraft, lat, lon,
            alt_ft, speed_kt, distance_delta_nm,
        )
    return None


class RadarPersistence(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        radar.STORE.upsert_geofs_pilot = _throttled_upsert

    def cog_unload(self):
        radar.STORE.upsert_geofs_pilot = _original_upsert


async def setup(bot):
    await bot.add_cog(RadarPersistence(bot))
