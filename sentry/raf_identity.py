"""Connect the staff-maintained RAF roster to live radar classification.

A [UK] callsign by itself remains a claimed MRP force tag. Only a GeoFS account
ID present in the RAF roster is rendered/filtered as verified RAF traffic.
"""
import sys

from sentry.force_registry import is_verified_raf
from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign
import sentry.radar as radar
import sentry.radar_web as radar_web
from sentry.radar_persistence import RadarPersistence
from sentry.radar_intelligence import analyze
from sentry.live_routes import live_routes
from sentry.persistence import persistence

_BASE_RADAR_PAYLOAD = radar_web.radar_payload


def verified_category(contact):
    classification = classify_callsign(str(contact.get("callsign") or ""))
    tag = str(classification.get("tag") or "").upper()
    status = classification.get("status")
    if tag == "UK":
        return "RAF" if is_verified_raf(contact.get("account_id")) else "FORCE"
    if status == "HOSTILE_BY_RAF_POLICY":
        return "HOSTILE"
    if status == "DIPLOMACY_UNDETERMINED":
        return "FORCE"
    if status == "AMBIGUOUS":
        return "AMBIGUOUS"
    return "UNKNOWN"


def verified_radar_payload():
    payload = _BASE_RADAR_PAYLOAD()
    source_by_session = {
        str(item.get("id") or ""): item
        for item in headless_probe.contacts.values()
        if item.get("id") not in (None, "")
    }
    counts = {"RAF": 0, "HOSTILE": 0, "RECOGNISED": 0, "UNKNOWN": 0}
    for contact in payload.get("contacts", []):
        source = source_by_session.get(str(contact.get("id") or ""), {})
        account_id = source.get("account_id")
        verified = is_verified_raf(account_id)
        contact["raf_verified"] = verified
        contact["account_id"] = str(account_id) if account_id not in (None, "") else None

        tag = str(contact.get("tag") or "").upper()
        if tag == "UK":
            contact["category"] = "RAF" if verified else "RECOGNISED"
            contact["force"] = "Royal Air Force — roster verified" if verified else "United Kingdom tag — unverified"

        category = contact.get("category")
        if category in counts:
            counts[category] += 1
        else:
            counts["UNKNOWN"] += 1
    payload["counts"] = counts
    payload["raf_roster_verification"] = True
    payload["intelligence"] = analyze(payload.get("contacts", []))
    live_routes.update(headless_probe.contacts.values())
    for contact in payload.get("contacts", []):
        contact["observed_route_points"] = len(live_routes.get(contact.get("id")))
    payload["route_retention_minutes"] = 15
    payload["database_persistence"] = persistence.status()
    return payload


async def setup(bot):
    # Discord radar commands resolve this module-global function at execution time.
    radar._category = verified_category
    # HTTP radar API resolves radar_payload from sentry.radar_web at request time.
    radar_web.radar_payload = verified_radar_payload
    # Reduce SQLite churn from ~1000-contact world snapshots on small deployments.
    await bot.add_cog(RadarPersistence(bot))
    # Start periodic durable snapshots after all stores have opened the restored DB.
    await persistence.start()

    # bot.py's existing health/readiness function resolves this global at request
    # time. Replace it with the real persistence manager state without exposing
    # endpoint/keys/secrets.
    main_module = sys.modules.get("__main__")
    if main_module is not None and hasattr(main_module, "_persistent_db_configured"):
        main_module._persistent_db_configured = lambda: persistence.configured
