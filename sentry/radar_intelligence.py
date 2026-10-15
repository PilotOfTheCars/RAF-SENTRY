"""Derived GeoFS radar intelligence; observations, not accusations.

Computes proximity and possible formations from *currently observed* tracks.
No claims about intent, combat validation, or complete worldwide coverage.
"""
from bisect import bisect_left, bisect_right
from collections import Counter
import math
import time

EARTH_NM = 3440.065

def distance_nm(a, b):
    lat1, lon1 = math.radians(a["lat"]), math.radians(a["lon"])
    lat2, lon2 = math.radians(b["lat"]), math.radians(b["lon"])
    dlat = lat2 - lat1
    dlon = (lon2 - lon1 + math.pi) % (2 * math.pi) - math.pi
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_NM * math.asin(min(1, math.sqrt(max(0, h))))

def heading_difference(a, b):
    return abs((float(a) - float(b) + 180) % 360 - 180)

def analyze(contacts, *, max_contacts=2500, radius_nm=15):
    """Return bounded, deterministic live snapshot analytics.

    Neighbours are preselected by latitude; final distances are great-circle.
    Only fresh positions are compared. Formation = geometric candidate only.
    """
    tracks = []
    for c in contacts[:max_contacts]:
        try:
            lat, lon = float(c["lat"]), float(c["lon"])
            age = float(c.get("age_s", 0))
            if all(math.isfinite(v) for v in (lat, lon, age)) and -90 <= lat <= 90 and -180 <= lon <= 180 and age <= 35:
                tracks.append(c)
        except (KeyError, ValueError, TypeError):
            continue
    tracks.sort(key=lambda c: (float(c["lat"]), str(c.get("id", ""))))
    latitudes = [float(c["lat"]) for c in tracks]
    neighbours = {}
    formation_pairs = []
    close_pairs = []
    # 1 degree latitude is approximately 60 nautical miles.
    lat_span = radius_nm / 59.5
    for i, a in enumerate(tracks):
        hi = bisect_right(latitudes, float(a["lat"]) + lat_span)
        for j in range(i + 1, hi):
            b = tracks[j]
            d = distance_nm(a, b)
            if d > radius_nm:
                continue
            aid, bid = str(a.get("id", "")), str(b.get("id", ""))
            if not aid or not bid or aid == bid:
                continue
            for x, y in ((aid, bid), (bid, aid)):
                old = neighbours.get(x)
                if old is None or d < old["distance_nm"]:
                    neighbours[x] = {"track_id": y, "distance_nm": round(d, 2)}
            if d <= 3:
                close_pairs.append({"tracks": [aid, bid], "separation_nm": round(d, 2)})
            alt_a, alt_b = a.get("alt_ft"), b.get("alt_ft")
            if alt_a is None or alt_b is None:
                continue
            try:
                alt_delta = abs(float(alt_a) - float(alt_b))
                hdg_delta = heading_difference(a.get("heading", 0), b.get("heading", 0))
            except (TypeError, ValueError):
                continue
            if 0.2 <= d <= 5 and alt_delta <= 1500 and hdg_delta <= 25:
                formation_pairs.append({
                    "tracks": [aid, bid], "separation_nm": round(d, 2),
                    "altitude_difference_ft": round(alt_delta),
                    "heading_difference_deg": round(hdg_delta),
                    "assessment": "POSSIBLE_FORMATION_GEOMETRY",
                })
    for c in contacts:
        c["nearest_contact"] = neighbours.get(str(c.get("id", "")))
    by_force = Counter(str(c.get("tag") or "UNTAGGED") for c in tracks)
    by_aircraft = Counter(str(c.get("aircraft") if c.get("aircraft") is not None else "UNKNOWN") for c in tracks)
    return {
        "generated_at_unix": int(time.time()),
        "observed_tracks": len(tracks),
        "total_tracks_in_snapshot": len(contacts),
        "analysis_limit": max_contacts,
        "analysis_complete": len(contacts) <= max_contacts,
        "proximity_radius_nm": radius_nm,
        "close_encounters": sorted(close_pairs, key=lambda x: x["separation_nm"])[:100],
        "possible_formation_pairs": sorted(formation_pairs, key=lambda x: x["separation_nm"])[:100],
        "force_tag_distribution": dict(by_force.most_common(30)),
        "aircraft_distribution": dict(by_aircraft.most_common(30)),
        "disclaimer": "Derived from observed GeoFS positions only. Coverage may be incomplete. Formation geometry does not prove coordination or intent. Force tags are claims unless roster-verified.",
    }
