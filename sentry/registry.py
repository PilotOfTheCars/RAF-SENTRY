"""GMRP claimed-force tag recognition; never proof of actual affiliation."""
import re

FORCES = {
    "BAF": "Belgian Air Force",
    "FAF": "French Republic",
    "IAF": "Indian Air Force",
    "PAF": "Polish Air Force",
    "PLAAF": "Chinese Empire",
    "RAAF": "Royal Australian Air Force",
    "RDAF": "Royal Danish Air Force",
    "SAAF": "South African Air Force",
    "SPQR": "Senatus Populusque Romanus",
    "UAE": "United Arab Emirates",
    "UK": "United Kingdom (RAF)",
    "USA": "United States of America",
}
HOSTILE_TAGS = {"U", "UTP"}
KNOWN_TAGS = set(FORCES) | HOSTILE_TAGS

# Recognise complete tags anywhere in a callsign, including [UK], POTC-UK-01,
# and [EVENT] POTC [UK]. Do not match substrings inside words, e.g. USAIR.
_TAG_PATTERN = re.compile(
    r"(?<![A-Z0-9])(" + "|".join(re.escape(tag) for tag in sorted(KNOWN_TAGS, key=lambda x: (-len(x), x))) + r")(?![A-Z0-9])"
)


def classify_callsign(callsign: str) -> dict:
    """Classify claimed tags anywhere in a callsign; multiple forces are ambiguous."""
    raw = str(callsign or "").upper()
    matches = set(_TAG_PATTERN.findall(raw))
    if len(matches) > 1:
        return {
            "tag": ",".join(sorted(matches)),
            "name": "Multiple force tags (unverified)",
            "status": "AMBIGUOUS",
        }
    if matches:
        tag = next(iter(matches))
        if tag in HOSTILE_TAGS:
            return {"tag": tag, "name": "Unaffiliated/Terrorist Pilot", "status": "HOSTILE_BY_RAF_POLICY"}
        return {"tag": tag, "name": FORCES[tag], "status": "DIPLOMACY_UNDETERMINED"}
    return {"tag": "", "name": "Unrecognised tag", "status": "UNKNOWN"}
