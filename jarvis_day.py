"""What he reads out when the owner first greets him in the morning: the weather, today's calendar and the to-do list (asked for).

Part of cozmo_listen.py and cozmo_alive.py. Fixed rules, no Claude: the weather is numbers from Open-Meteo, the calendar is jarvis_calendar.py's own
look-up (invites that weren't accepted are left out), the deadlines are Blackboard's as last read for the phone app, and the list is what the owner told him.
Never messages or emails, not even how many.
Run it alone to see what he would say now, without the calendar:  .venv\\Scripts\\python.exe jarvis_day.py     (--calendar: one real look-up too)
"""

import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import jarvis_extras as extras
from jarvis_notes import spoken

TOLD = Path(__file__).resolve().parent / "jarvis_day.json"  # the last day he read it out, so a second "morning" gets only a hello
PLAN = TOLD.with_name("jarvis_plan.json")  # the calendar and Blackboard as jarvis_app.py last read them
PLAN_S = 24 * 3600  # older than that, he leaves the deadlines out
EARLY_H = 13  # something before this tomorrow is worth an alarm
HOURS = (5, 17)  # the first hello of the day may come late
NEW_DAY_H = 12  # "good night" before this is about the day they're going to wake up in: at 6:44 he told of the day after
QUIET_UNTIL = 15  # and until then he makes no sound of his own accord if nobody has spoken to him yet
MOST = 4  # things from the calendar or the list. More than that nobody remembers
HELLO = re.compile(r"\W*((hey|hi|hello|alright|all right|well|good ?morning|morning|good ?afternoon|afternoon|okay|ok|jarvis|cozmo|there|again|buddy|mate|my friend|happy christmas|merry christmas|happy new year|i'm (up|awake))\W*)+", re.IGNORECASE)
DAYS = {(25, 12): "Happy Christmas.", (1, 1): "Happy New Year.", (17, 3): "Happy Saint Patrick's Day."}


def greeting(heard: str) -> bool:
    """Whether that was hello and nothing else."""
    heard = heard.replace("\u2019", "'")
    return bool(HELLO.fullmatch(heard)) and bool(re.search(r"hi\b|hello|morning|afternoon|christmas|new year|i'm (up|awake)", heard, re.IGNORECASE))


def at(when: datetime) -> str:
    hour, minute = (when.hour - 1) % 12 + 1, when.minute
    if (when.hour, minute) == (12, 0):
        return "noon"
    return f"{hour}{f':{minute:02d}' if minute else ''} {'a.m.' if when.hour < 12 else 'p.m.'}"


def listed(items: list[str]) -> str:
    more = len(items) - MOST
    return spoken(items[:MOST] + ([f"{more} more"] if more > 0 else []))


def calendar(events, now: datetime) -> str:
    """events: jarvis_calendar.Coming, or None if it hasn't been started."""
    if events is None or not events.fresh():
        return "I couldn't read your calendar just now."
    left = [(datetime.fromtimestamp(w), t) for w, t, _ in events.events if w > now.timestamp() and datetime.fromtimestamp(w).date() == now.date()]
    whole = [t for day, t in events.whole if day == now.date()]
    parts = []
    if whole:
        parts.append(f"All day today: {listed(whole)}.")
    if left:
        parts.append("In your calendar: " + listed([f"{title} at {at(when)}" for when, title in left]).rstrip(".") + ".")
    return " ".join(parts) or "There's nothing in your calendar today."


def due_rows(now: datetime, days: int, path: Path | None = None, fresh: float = PLAN_S) -> list[tuple[datetime, str, bool]] | None:
    """(when, title, whether it has a time of day) for each deadline and exam from now to the end of the day that many days on. None if they haven't been read lately."""
    from jarvis_alerts import when
    try:
        kept = json.loads((path or PLAN).read_text(encoding="utf-8"))
        if now.timestamp() - float(kept["due"]["at"]) > fresh:
            return None
        rows = [r for r in kept["due"]["rows"] if not r.get("done") and not r.get("late")]
        rows += [{**e, "due": e["start"]} for e in (kept.get("events") or {}).get("rows") or [] if e.get("exam")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    found = []
    for r in rows:
        try:
            at_ = when(r["due"])
            if at_ > now and (at_.date() - now.date()).days <= days:
                found.append((at_, str(r["title"]), len(r["due"]) > 10))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(found)


def late_titles(now: datetime, path: Path | None = None) -> list[str]:
    """What was due in the last week and isn't in."""
    from jarvis_alerts import when
    try:
        rows = json.loads((path or PLAN).read_text(encoding="utf-8"))["due"]["rows"]
        return [str(r["title"]) for r in rows if r.get("late") and not r.get("done") and now - timedelta(days=7) < when(r["due"]) <= now][:3]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def deadlines(now: datetime, path: Path | None = None) -> str:
    """What is due today and tomorrow, for the morning and for "good night". Nothing if there is nothing, or if it hasn't been read lately."""
    late, parts = now.hour < HOURS[0], []  # after midnight, today is the day they're about to have
    for name, ahead in ((("today", 0),) if late else (("today", 0), ("tomorrow", 1))):
        those = [f"{title}{f' by {at(when)}' if timed and (when.hour, when.minute) != (23, 59) else ''}" for when, title, timed in due_rows(now, 1, path) or [] if (when.date() - now.date()).days == ahead]
        if those:
            parts.append(f"Due {name}: {listed(those)}".rstrip(".") + ".")
    return " ".join(parts)


def starts(events, now: datetime | None = None) -> datetime | None:
    """When the first thing with a time is, on the day after this night."""
    now = now or datetime.now()
    if events is None or not events.fresh():
        return None
    date = now.date() if now.hour < NEW_DAY_H else (now + timedelta(days=1)).date()
    return next((when for w, *_ in events.events if w > now.timestamp() and (when := datetime.fromtimestamp(w)).date() == date), None)


def tomorrow(events, now: datetime | None = None) -> str:
    """The first thing in the next day's calendar, for "good night". Nothing if the calendar couldn't be read: that can wait for the morning."""
    now = now or datetime.now()
    if events is None or not events.fresh():
        return ""
    late = now.hour < NEW_DAY_H  # after midnight, the day he's about to have is already today
    date = now.date() if late else (now + timedelta(days=1)).date()
    name = "Today" if late else "Tomorrow"
    first = next(((datetime.fromtimestamp(w), t) for w, t, _ in events.events if w > now.timestamp() and datetime.fromtimestamp(w).date() == date), None)
    whole = [t for day, t in events.whole if day == date]
    if first:
        return f"{name} starts with {first[1]} at {at(first[0])}".rstrip(".") + "."
    return f"{name} is {listed(whole)}." if whole else f"There's nothing in your calendar {name.lower()}."


def day(events=None, notes=None, now: datetime | None = None, reminders: str = "") -> str:
    """reminders: what they asked to be reminded of in the morning, from jarvis_when.py."""
    now = now or datetime.now()
    parts = [DAYS.get((now.day, now.month), ""), f"It's {now:%A}.", extras.today(), calendar(events, now), deadlines(now)]
    todo = notes.show()["lists"].get("to-do", []) if notes else []
    if todo:
        parts.append(f"On your to-do list: {listed(todo)}.")
    parts.append(reminders)
    return " ".join(p for p in parts if p)


def due(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    return HOURS[0] <= now.hour < HOURS[1] and not greeted(now)


def greeted(now: datetime | None = None) -> bool:
    """Whether he has read the day out already today."""
    try:
        return json.loads(TOLD.read_text(encoding="utf-8"))["day"] == f"{now or datetime.now():%Y-%m-%d}"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def told(now: datetime | None = None) -> None:
    try:
        TOLD.write_text(json.dumps({"day": f"{now or datetime.now():%Y-%m-%d}"}), encoding="utf-8")
    except OSError:
        pass


if __name__ == "__main__":
    from jarvis_notes import Notes
    found = None
    if "--calendar" in sys.argv:
        from cozmo_listen import find_claude
        from jarvis_calendar import Coming
        found = Coming(find_claude)
        found.refresh()
    began = time.monotonic()
    print("Good morning.", day(found, Notes()))
    print(f"({time.monotonic() - began:.1f} s)")
    for phrase in ("Hello Jarvis", "Good morning.", "Morning!", "hi there", "Hey Jarvis", "hello, what's on today", "I'm awake", "Happy Christmas Jarvis", "good night", "okay"):
        print(f"  {phrase!r:28} {'greeting' if greeting(phrase) else 'no'}")
