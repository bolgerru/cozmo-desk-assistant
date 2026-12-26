"""What goes to the owner's phone because they aren't there to hear it: a timer or an alarm that goes off while they are out of the room, "remind me when I go out to...",
"find my phone", "send that to my phone", and the day in a few lines once the phone comes off its charger (for the owner's wish that
knowing when they are about and when they get up should be of more use).

Not a script. His program (cozmo_listen.py) writes here with put(), and jarvis_app.py, which has the keys to the phone, sends it with Nudge.step(). In between it waits in
nudge.jsonl (private, local only). Nothing here comes from emails or messages, unless the owner asks for his last answer to be sent.
"""

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import jarvis_day
import jarvis_extras as extras
import jarvis_home
from jarvis_notes import spoken
from jarvis_rest import tidy
from jarvis_when import When, aloud

HERE = Path(__file__).resolve().parent
OUTBOX, CHOICES = HERE / "nudge.jsonl", HERE / "nudge_state.json"
SERVED, SERVED_S = HERE / "nudge_served_state.json", 180  # touched while jarvis_app.py is sending. Without it a promise to alert the phone would be lost without a word
TIMERS, ALARMS = HERE / "timers.json", HERE / "alarms.json"
KINDS = {"timer": "Timers and alarms while I'm out of the room", "out": "Reminders when I go out", "morning": "The day, when I get up"}  # what can be switched off
OLD_S = 3600  # one that no phone would take for this long is dropped
AGAIN_S = 30  # between tries
UNSAID_S = 20  # his program takes a timer off its list as it goes off, so one still there after this was never said
PART = 290  # the most one alert holds
FIND = (r"(where('s| is)|find|ring|call|buzz|look for|locate|i('ve| have)? lost|i can't find|can you (find|ring|see)|make) (my |the )(phone|mobile|iphone)( (ring|buzz|make a (noise|sound)|for me))?"
        r"|where did i (leave|put) (my |the )(phone|mobile|iphone)|is my (phone|mobile|iphone) (here|in the room|near|nearby|around)")
SEND = r"(send|put|text|push) (?P<what>that|this|it|(my |the )?(?P<list>[a-z -]+?) list)( (over|across))? (to|on|onto) (my |the )(phone|mobile|iphone)"
lock = threading.Lock()


def put(title: str, words: str, kind: str = "asked", page: str = "today", at: float | None = None) -> None:
    """Leave something for the phone. Never raises: an alert isn't worth his program."""
    try:
        with lock, OUTBOX.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"at": time.time() if at is None else at, "title": title, "words": words, "kind": kind, "page": page}, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"(nothing sent to the phone: {e})", flush=True)


def served() -> bool:
    """Whether something is there to send them."""
    try:
        return time.time() - SERVED.stat().st_mtime < SERVED_S
    except OSError:
        return False


def off() -> set:
    """The kinds the owner has switched off."""
    try:
        return set(json.loads(CHOICES.read_text(encoding="utf-8"))["off"]) & set(KINDS)
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def choose(kind: str, on: bool) -> None:
    """For the app's switches. Raises KeyError for a kind there isn't."""
    KINDS[kind]
    new = CHOICES.with_suffix(".new")
    new.write_text(json.dumps({"off": sorted(off() - {kind} if on else off() | {kind})}), encoding="utf-8")
    new.replace(CHOICES)


def in_parts(words: str) -> list[str]:
    """Cut between words into what fits, three at most."""
    parts, left = [], " ".join(words.split())
    while left and len(parts) < 3:
        cut = len(left) if len(left) <= PART else left.rfind(" ", 0, PART) if " " in left[:PART] else PART
        parts, left = parts + [left[:cut]], left[cut:].strip()
    if left:
        parts[-1] = parts[-1][:PART - 3] + "..."
    return parts


def hear(heard: str, last_said: str, notes, home, reaches: bool) -> str | None:
    """"Find my phone", "send that to my phone", "send my shopping list to my phone": what to answer, or None. reaches: whether alerts are on."""
    text = tidy(heard)[0]
    if re.fullmatch(FIND, text):
        near = "It's in Bluetooth range, so it's in or near the room." if home.here else \
            f"It's been out of Bluetooth range since {jarvis_day.at(datetime.fromtimestamp(home.since))}".rstrip(".") + "." if home.here is False else "I can't tell whether it's near."
        if jarvis_home.charging():
            near += " It's on its charger."
        if not reaches:
            return near + " I can't make it ring: its alerts are off, or the app isn't running on the PC."
        now = time.time()
        for wait in (0, 4, 8, 12):
            put("Here I am", "Jarvis is looking for this phone.", at=now + wait)
        return near + " I'm sending it alerts now. On silent it only buzzes."
    m = re.fullmatch(SEND, text)
    if not m:
        return None
    if m["list"]:
        lists = notes.show()["lists"]
        name = next((n for n in lists if n.replace("-", " ") == m["list"].replace("-", " ").strip()), None)
        if not name:
            return f"There's nothing on your {m['list']} list."
        title, words, page = f"{name[:1].upper()}{name[1:]} list", ", ".join(lists[name]), "today"
    elif last_said:
        title, words, page = "From Jarvis", last_said, "talk"
    else:
        return "I haven't said anything yet."
    if not reaches:
        return "I can't reach it: its alerts are off, or the app isn't running on the PC."
    now = time.time()
    for i, part in enumerate(in_parts(words)):
        put(title, part, page=page, at=now + i)
    return "Sent."


def read_list(path: Path) -> list:
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        return kept if isinstance(kept, list) else []
    except (OSError, ValueError):
        return []


def unsaid(now: float) -> list[tuple[str, str, str]]:
    """(key, title, words) for each timer and alarm whose time has passed while his program wasn't there to say it."""
    found = []
    for row in read_list(TIMERS):
        try:
            at, what = float(row[0]), str(row[1])
        except (IndexError, TypeError, ValueError):
            continue
        if UNSAID_S < now - at < OLD_S:
            found.append((f"timer {at}", what[:1].upper() + what[1:] if what else "Time's up", f"{'Reminder' if not extras.is_timer(what) else 'Timer'} for {time.strftime('%H:%M', time.localtime(at))}. Jarvis is off, so he couldn't say it."))
    for at in read_list(ALARMS):
        if isinstance(at, (int, float)) and UNSAID_S < now - at < OLD_S:
            found.append((f"alarm {at}", f"Alarm: {time.strftime('%H:%M', time.localtime(at))}", "Jarvis is off, so he couldn't ring it."))
    return found


def day(now: datetime, events: list[dict] | None, reminders: str = "") -> str:
    """The day in a few lines. events: rows of the app's calendar, {"title", "start"}, or None if it hasn't been read."""
    from jarvis_alerts import when
    lines = [extras.today().split(". ")[0].rstrip(".") + "."]
    todays = []
    for e in events or []:
        try:
            at, timed = when(e["start"], 0), len(e["start"]) > 10
            if at.date() == now.date() and (at > now or not timed):
                todays.append((at, f"{e['title']} {at:%H:%M}" if timed else str(e["title"])))
        except (KeyError, TypeError, ValueError):
            continue
    if todays:
        lines.append("Today: " + spoken([t for _, t in sorted(todays)][:4]) + (f" and {len(todays) - 4} more" if len(todays) > 4 else "") + ".")
    elif events is not None:
        lines.append("Nothing in your calendar today.")
    lines += [jarvis_day.deadlines(now), reminders]
    return "\n".join(line for line in lines if line)


class Nudge:
    """For jarvis_app.py. send(title, words, page) says how many phones took it."""

    def __init__(self, send, events=lambda: None, refresh=lambda: None):
        self.send, self.events, self.refresh = send, events, refresh  # events(): the calendar's rows as last read, or None. refresh(): read it again, behind
        self.waiting, self.told, self.morning, self.remind = [], {}, 0.0, ""
        self.shown = 0.0  # when he last left word that they're being sent

    def add(self, at: float, title: str, words: str, kind: str, page: str = "today") -> None:
        self.waiting.append({"at": at, "next": at, "title": title, "words": words, "kind": kind, "page": page})

    def collect(self) -> None:
        with lock:  # his program is another one, so the file is moved aside before it is read. Should he have it open just then, next time will do
            taken = OUTBOX.with_suffix(".new")
            try:
                if not taken.exists():
                    OUTBOX.replace(taken)
                rows = taken.read_text(encoding="utf-8").splitlines()
                taken.unlink()
            except OSError:
                return
        for row in rows:
            try:
                got = json.loads(row)
                self.add(float(got["at"]), str(got["title"]), str(got["words"]), str(got["kind"]), str(got["page"]))
            except (KeyError, TypeError, ValueError):
                continue

    def step(self, now: float | None = None) -> None:
        """Call it every second or so."""
        now = time.time() if now is None else now
        if not 0 <= now - self.shown < SERVED_S / 3:
            self.shown = now
            try:
                SERVED.write_text("{}", encoding="utf-8")
            except OSError:
                pass
        self.collect()
        self.told = {k: t for k, t in self.told.items() if now - t < 2 * OLD_S}
        for key, title, words in unsaid(now):
            if key not in self.told:
                self.told[key] = now
                self.add(now, title, words, "timer")
        self.up(now)
        for item in sorted((w for w in self.waiting if w["next"] <= now), key=lambda w: w["at"]):
            item["next"] = now + AGAIN_S
            if item["kind"] in off() or now - item["at"] > OLD_S or self.send(item["title"], item["words"], item["page"]):
                self.waiting.remove(item)

    def up(self, now: float) -> None:
        """They have just got up: the day, with the calendar read again first, or as last read if that takes over a minute."""
        if jarvis_home.just_up(now) and "morning" not in off() and time.localtime(now).tm_hour < 17 and (jarvis_home.slept() or not jarvis_day.greeted()):
            self.refresh()
            self.remind = aloud([i for i in When().show() if i["kind"] == "up"])  # he says them too, if he's on
            self.morning = now + 60
        if self.morning and now >= self.morning:
            self.morning = 0.0
            clock = datetime.fromtimestamp(now)
            self.add(now, "Good morning" if clock.hour < 12 else "Good afternoon", day(clock, self.events(), self.remind), "morning")
