"""What's worth knowing on the way out: "I'm heading out", "I'm off to training" gets the weather for the next hours, what's next, what's due today, and what the owner asked to be
reminded of on going out, while they can still hear it (as knowing when they come and go should be of more use).

Part of cozmo_listen.py. Fixed rules, no Claude: numbers from Open-Meteo, the calendar jarvis_calendar.py keeps up, and their own words. Never messages or emails.
Try the phrases on a made-up day:  .venv\\Scripts\\python.exe jarvis_leaving.py
"""

import re
from datetime import datetime, timedelta

import jarvis_day
import jarvis_extras as extras
from jarvis_next import short, stop, upcoming
from jarvis_rest import tidy

SHOPS = r"(the )?(shops?|shopping|supermarket|town|tesco|lidl|aldi|dunnes|supervalu|centra|spar)"
GOING = (r"(right |okay |well |anyway )*((i('m| am)|we('re| are)) ((just |now )*(going|heading|popping|nipping|stepping) (out|off)( now| for .{2,30}| to .{2,40})?|(just )?(off|leaving|away)( out)?( now)?( to .{2,40}| for .{2,40})?|(going|heading|popping|nipping) to (?P<shop>" + SHOPS + r"))"
         r"|i('ve| have) (got to|to) (go|head)( now| out)?|see you (later|tonight|this evening|soon|in a (bit|while))|what do i need( to know)? before i (go|leave|head out)|(do i|will i|should i) need (a|my) (coat|jacket|umbrella|raincoat))")
NOT = r"\b(bed|sleep|sleeping|asleep|shower|bath|toilet|kitchen|desk|study|work on|make|get|have a|charger|holidays?|remember|tomorrow|next|monday|tuesday|wednesday|thursday|friday|saturday|sunday|in (a|an|one|two|\d+) \w+)\b"
SOON_H, WET, COLD = 5, 45, 5  # hours ahead that matter, how likely rain has to be, and what counts as cold


def sky(now: datetime, f: dict | None = None) -> str:
    """The temperature, and rain in the next few hours."""
    try:
        f = f or extras.forecast()
        h, cold = f["hourly"], round(float(f["current"]["temperature_2m"]))
        hours = [(datetime.fromisoformat(t), float(p)) for t, p in zip(h["time"], h["precipitation_probability"]) if now - timedelta(hours=1) < datetime.fromisoformat(t) <= now + timedelta(hours=SOON_H)]
        gust = max(float(g) for t, g in zip(h["time"], h["wind_gusts_10m"]) if now - timedelta(hours=1) < datetime.fromisoformat(t) <= now + timedelta(hours=SOON_H))
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return ""
    wet = next((t for t, p in hours if p >= WET), None)
    most = max((p for _, p in hours), default=0)
    rain = "no rain expected for now" if most < 20 else f"a {most:.0f} percent chance of rain" if wet is None else f"rain likely, a {most:.0f} percent chance" if wet <= now else f"rain likely from about {jarvis_day.at(wet)}"
    return stop(f"It's {cold} degrees, with {rain}") + (f" Windy too, gusting {gust:.0f} knots." if gust >= 30 else "")


def hear(heard: str, events=None, when=None, notes=None, now: datetime | None = None, f: dict | None = None) -> str | None:
    """What to say, or None if they aren't going anywhere. The reminders for going out are said here, so they aren't sent to the phone as well."""
    text, _ = tidy(heard)
    m = re.fullmatch(GOING, text)
    if not m or re.search(NOT, text) and "before i" not in text:
        return None
    now = now or datetime.now()
    if re.search(r"\bneed (a|my)\b", text):
        said = sky(now, f)
        return ("Yes. " if "rain likely" in said else "Probably not. " if "no rain" in said else "Maybe. ") + said if said else None
    parts = [sky(now, f)]
    known = events is not None and events.fresh()
    if known and events.events and any(0 < w - now.timestamp() < 12 * 3600 for w, *_ in events.events):
        parts.append(upcoming(events, now))
    parts += [stop("Due today: " + jarvis_day.listed([title for d, title, _ in jarvis_day.due_rows(now, 0) or []])) if jarvis_day.due_rows(now, 0) else ""]
    if when:
        when.arm("out")
        due = when.due("out")
        from jarvis_when import aloud
        parts.append(aloud(due))
        when.said(due)
    items = notes.show()["lists"].get("shopping", []) if notes and re.search(SHOPS, text) else []
    if items:
        parts.append(stop(f"On your shopping list: {jarvis_day.listed(items)}") + " Say, send my shopping list to my phone, if you want it with you.")
    return " ".join(p for p in parts if p) or None


if __name__ == "__main__":
    import time
    from jarvis_calendar import Coming
    today = datetime.now().replace(hour=13, minute=10, second=0, microsecond=0)
    hours = [today.replace(hour=0, minute=0) + timedelta(hours=i) for i in range(48)]
    made_up = {"current": {"temperature_2m": 7.6}, "hourly": {"time": [t.isoformat() for t in hours], "precipitation_probability": [70 if t.hour in (15, 16) else 5 for t in hours], "wind_gusts_10m": [34 if t.hour == 17 else 12 for t in hours]}}
    day = Coming(None)
    day.events, day.read = [(today.replace(hour=18, minute=30).timestamp(), "Training", "a")], time.time()
    jarvis_day.due_rows = lambda now, days, path=None, fresh=0: [(today + timedelta(hours=9), "Lab report", True)]
    class Lists:
        show = lambda self: {"lists": {"shopping": ["milk", "bread"]}}
    for phrase in ("I'm heading out", "I'm off", "I'm off to training", "Right, I'm leaving now.", "I'm going to the shops", "see you later", "do I need a coat?", "what do I need to know before I go",
                   "I'm going out for a run", "I'm going to bed", "I'm off to bed", "I'm going to have a shower", "I'm going to study", "go out", "see you in court", "I'm going to do some work", "I'm off work today"):
        print(f"{phrase!r:42} {hear(phrase, day, None, Lists(), today, made_up)}")
