import json
import random
from pathlib import Path

TEMPLATES = json.loads((Path(__file__).resolve().parent.parent / "data" / "responses.json").read_text(encoding="utf-8"))


def respond(category: str, *, callsign: str = "UNKNOWN", visits: int = 0) -> str:
    # Discord mentions and formatting in untrusted callsigns are neutralized.
    safe = discord_safe(callsign)[:64]
    options = TEMPLATES.get(category, TEMPLATES["fallback"])
    return random.choice(options).format(callsign=safe, visits=visits)


def discord_safe(value: str) -> str:
    return value.replace("@", "＠").replace("`", "'").replace("\n", " ").replace("\r", " ")
