"""Versioned GMRP territory geofence engine.

Country geometry is loaded from Natural Earth at runtime; split/striped GMRP
territories can be added as custom polygons in data/mrp_territories.json.
Runtime country overrides let staff adapt monitoring without rewriting code.
This module is for GeoFS/GMRP roleplay monitoring only.
"""
import json
import math
import os
from pathlib import Path

import aiohttp

COUNTRIES_URL = os.getenv(
    "SENTRY_COUNTRIES_GEOJSON_URL",
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson",
)
CONFIG_PATH = Path(os.getenv("SENTRY_TERRITORY_CONFIG", "data/mrp_territories.json"))


def _inside_ring(lon, lat, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][:2]
        xj, yj = ring[j][:2]
        if ((yi > lat) != (yj > lat)):
            xcross = (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
            if lon < xcross:
                inside = not inside
        j = i
    return inside


def _inside_polygon(lon, lat, polygon):
    if not polygon or not _inside_ring(lon, lat, polygon[0]):
        return False
    return not any(_inside_ring(lon, lat, hole) for hole in polygon[1:])


def _inside_geometry(lon, lat, geometry):
    if not geometry:
        return False
    typ = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if typ == "Polygon":
        return _inside_polygon(lon, lat, coords)
    if typ == "MultiPolygon":
        return any(_inside_polygon(lon, lat, poly) for poly in coords)
    return False


def _point_segment_nm(lat, lon, lat1, lon1, lat2, lon2):
    mean = math.radians((lat + lat1 + lat2) / 3.0)
    kx = 60.0405 * max(0.05, math.cos(mean))
    ky = 60.0405
    px, py = lon * kx, lat * ky
    ax, ay = lon1 * kx, lat1 * ky
    bx, by = lon2 * kx, lat2 * ky
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    qx, qy = ax + t * dx, ay + t * dy
    return math.hypot(px - qx, py - qy)


def _border_distance_nm(lat, lon, geometry):
    if not geometry:
        return None
    polygons = []
    if geometry.get("type") == "Polygon":
        polygons = [geometry.get("coordinates") or []]
    elif geometry.get("type") == "MultiPolygon":
        polygons = geometry.get("coordinates") or []
    best = None
    for poly in polygons:
        for ring in poly:
            for a, b in zip(ring, ring[1:] + ring[:1]):
                d = _point_segment_nm(lat, lon, a[1], a[0], b[1], b[0])
                best = d if best is None else min(best, d)
    return best


class TerritoryEngine:
    def __init__(self):
        self.config = {}
        self.country_features = {}
        self.ready = False
        self.last_error = None
        self.runtime_additions = {}
        self.runtime_removals = {}

    async def load(self):
        try:
            self.config = json.loads(CONFIG_PATH.read_text("utf-8"))
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(COUNTRIES_URL) as response:
                    response.raise_for_status()
                    data = await response.json(content_type=None)
            self.country_features = {}
            for feature in data.get("features", []):
                props = feature.get("properties") or {}
                name = props.get("ADMIN") or props.get("NAME") or props.get("SOVEREIGNT")
                if name:
                    self.country_features[str(name)] = feature.get("geometry")
            self.ready = True
            self.last_error = None
        except Exception as exc:
            self.ready = False
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]

    @property
    def version(self):
        return self.config.get("version", "unknown")

    @property
    def our_force(self):
        return str(self.config.get("our_force") or "UK").upper()

    def resolve_country(self, query):
        q = str(query or "").strip().casefold()
        exact = [name for name in self.country_features if name.casefold() == q]
        if exact:
            return exact[0]
        partial = [name for name in self.country_features if q and q in name.casefold()]
        return partial[0] if len(partial) == 1 else None

    def add_country(self, country, force=None):
        force = (force or self.our_force).upper()
        resolved = self.resolve_country(country)
        if not resolved:
            return None
        self.runtime_additions.setdefault(force, set()).add(resolved)
        self.runtime_removals.setdefault(force, set()).discard(resolved)
        return resolved

    def remove_country(self, country, force=None):
        force = (force or self.our_force).upper()
        resolved = self.resolve_country(country) or str(country).strip()
        self.runtime_removals.setdefault(force, set()).add(resolved)
        self.runtime_additions.setdefault(force, set()).discard(resolved)
        return resolved

    def _countries_for(self, force):
        item = (self.config.get("territories") or {}).get(force, {})
        countries = set(item.get("countries", []))
        countries.update(self.runtime_additions.get(force, set()))
        countries.difference_update(self.runtime_removals.get(force, set()))
        return sorted(countries)

    def _territory_geometries(self, force):
        item = (self.config.get("territories") or {}).get(force, {})
        for country in self._countries_for(force):
            geometry = self.country_features.get(country)
            if geometry:
                yield country, geometry
        for i, polygon in enumerate(item.get("custom_polygons", []), 1):
            geometry = {"type": "Polygon", "coordinates": [polygon]}
            yield f"custom-{i}", geometry

    def locate(self, lat, lon, force=None):
        force = (force or self.our_force).upper()
        if not self.ready:
            return None
        for label, geometry in self._territory_geometries(force):
            if _inside_geometry(lon, lat, geometry):
                depth = _border_distance_nm(lat, lon, geometry)
                return {
                    "inside": True,
                    "force": force,
                    "zone": label,
                    "penetration_nm": round(depth or 0.0, 1),
                    "map_version": self.version,
                }
        return {"inside": False, "force": force, "zone": None, "penetration_nm": 0.0, "map_version": self.version}

    def geojson(self, force=None):
        force = (force or self.our_force).upper()
        features = []
        if self.ready:
            for label, geometry in self._territory_geometries(force):
                features.append({
                    "type": "Feature",
                    "properties": {"force": force, "zone": label, "map_version": self.version},
                    "geometry": geometry,
                })
        return {"type": "FeatureCollection", "features": features, "force": force, "map_version": self.version}


territory_engine = TerritoryEngine()
