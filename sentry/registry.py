"""Initial GMRP force registry supplied by RAF command; not diplomatic policy."""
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


def classify_callsign(callsign: str) -> dict:
    """Classify a claimed tag; not proof of pilot affiliation."""
    raw = callsign.strip().upper()
    tag = raw.split("-", 1)[0].split(" ", 1)[0].strip("[]")
    if tag in {"U", "UTP"}:
        return {"tag": tag, "name": "Unaffiliated/Terrorist Pilot", "status": "HOSTILE_BY_RAF_POLICY"}
    if tag in FORCES:
        return {"tag": tag, "name": FORCES[tag], "status": "DIPLOMACY_UNDETERMINED"}
    return {"tag": tag, "name": "Unrecognised tag", "status": "UNKNOWN"}
