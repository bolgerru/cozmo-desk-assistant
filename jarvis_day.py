"""What he reads out when the owner first greets him in the morning: the weather, today's calendar and the to-do list (asked for).

Part of cozmo_listen.py and cozmo_alive.py. Fixed rules, no Claude: the weather is numbers from Open-Meteo, the calendar is jarvis_calendar.py's own
look-up (invites that weren't accepted are left out), and the list is what the owner told him. Never messages or emails, not even how many.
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
HOURS = (5, 17)  # the first hello of the day may come late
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


def tomorrow(events, now: datetime | None = None) -> str:
    """The first thing in the next day's calendar, for "good night". Nothing if the calendar couldn't be read: that can wait for the morning."""
    now = now or datetime.now()
    if events is None or not events.fresh():
        return ""
    late = now.hour < HOURS[0]  # after midnight, the day he's about to have is already today
    date = now.date() if late else (now + timedelta(days=1)).date()
    name = "Today" if late else "Tomorrow"
    first = next(((datetime.fromtimestamp(w), t) for w, t, _ in events.events if w > now.timestamp() and datetime.fromtimestamp(w).date() == date), None)
    whole = [t for day, t in events.whole if day == date]
    if first:
        return f"{name} starts with {first[1]} at {at(first[0])}".rstrip(".") + "."
    return f"{name} is {listed(whole)}." if whole else f"There's nothing in your calendar {name.lower()}."


def day(events=None, notes=None, now: datetime | None = None) -> str:
    now = now or datetime.now()
    parts = [DAYS.get((now.day, now.month), ""), f"It's {now:%A}.", extras.today(), calendar(events, now)]
    todo = notes.show()["lists"].get("to-do", []) if notes else []
    if todo:
        parts.append(f"On your to-do list: {listed(todo)}.")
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
