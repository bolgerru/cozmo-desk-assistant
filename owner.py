"""Who he belongs to: a name, a place, and anything private he should know or check. It all comes from owner.json, which stays on this PC.

Copy owner.example.json to owner.json and fill it in. Without it he calls you "the owner" and gives London's weather.
"""

import importlib
import json
from pathlib import Path

_FILE = Path(__file__).resolve().with_name("owner.json")
_own = json.loads(_FILE.read_text(encoding="utf-8")) if _FILE.exists() else {}

NAME = _own.get("name", "the owner")
FULL_NAME = _own.get("full_name", "")  # as results pages write it. Compared on this PC only, never sent
CITY = _own.get("city", "London")
LATITUDE, LONGITUDE = _own.get("latitude", 51.51), _own.get("longitude", -0.13)
TIMEZONE, TIMES = _own.get("timezone", "Europe/London"), _own.get("times", "UK time")
COLLEGE = _own.get("college", "")  # before "Blackboard" in what Claude is told
ABOUT = _own.get("about", "")  # a sentence or two for the Claude that answers questions
NOTES = _own.get("notes", [])  # more lines of advice for it
CHECKS = _own.get("checks", [])  # fixed read-only look-ups: {"kind": "script" or "status", "path", "words" (a regular expression), "say"}
RESULTS = _own.get("results", {})  # {"module": a program of your own that looks up how you did at something, and whatever else that needs}. See results()


def results():
    """The owner's own program for results pages, or nothing. It has News(), lately(question), for_claude(found, today) and aloud(result)."""
    return importlib.import_module(RESULTS["module"]) if RESULTS.get("module") else None


def fill(text: str) -> str:
    """Put these in the instructions Claude is given."""
    for word, value in (("OWNER_ABOUT", ABOUT), ("OWNER_NOTES", "".join(f"- {n}\n" for n in NOTES)), ("OWNER_CITY", CITY), ("OWNER_ZONE", TIMEZONE),
                        ("OWNER_TIMES", TIMES), ("OWNER_COLLEGE ", f"{COLLEGE} " if COLLEGE else ""), ("OWNER", NAME)):
        text = text.replace(word, value)
    return text
