"""Alarms by voice: "wake me up at half ten", "set an alarm for 8 tomorrow morning", "what alarms do I have", "cancel my alarm", "snooze".

Part of cozmo_listen.py. Fixed rules, no Claude, kept in alarms.json (local only). It rings at his day volume even at night, a little louder each time, until
somebody speaks to him or it has rung RINGS times. It can only ring while his program is running and he is connected, so he says to set a phone as well.

Try:  .venv\\Scripts\\python.exe jarvis_alarms.py "wake me up at half ten"      (only says what it would do, sets nothing)
"""

import json
import math
import re
import struct
import sys
import threading
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

from jarvis_day import at
from jarvis_extras import ONES, TENS, TO_THE_HOUR, length, spoken_length
from jarvis_notes import spoken

SAVED = Path(__file__).resolve().parent / "alarms.json"
RINGS, EVERY_S = 10, 40  # how often it rings before he gives up, and how far apart
SNOOZE_S, SNOOZABLE_S = 600, 1800
LATE_S = 2 * 3600  # missed by more than this (he was off), he only says so
AHEAD = timedelta(days=7)
CHIME = (523, 659, 784, 1047, 784, 1047)  # played before each ring

DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
SMALL = {**{w: n for w, n in ONES.items() if n}, **TENS}
HOUR = r"(?P<hour>\d{1,2}|" + "|".join(w for w, n in ONES.items() if 0 < n <= 12) + ")"
PAST = r"(?P<past>\d{1,2}|quarter|twenty[ -]five|" + "|".join(w for w, n in SMALL.items() if n < 30) + ")"
MINUTE = r"(?P<minute>\d{2}|(?:oh |o )?(?:five)|(?:twenty|thirty|forty|fifty)(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?|ten|fifteen|" + "|".join(
    w for w, n in ONES.items() if 10 < n < 20 and n != 15) + ")"
NOT_LONG = r"(?!\d)(?![ -]*(?:seconds?|minutes?|mins?|hours?|hrs?|days?|weeks?|percent|%|times|people)\b)"
HALF = r"(?: ?(?P<half>am|pm)\b)?"
TIMES = [re.compile(p) for p in (
    r"\b(?P<name>noon|midday|midnight)\b",
    rf"\bhalf (?:past )?{HOUR}\b{NOT_LONG}{HALF}",
    rf"\b{PAST}(?: minutes?)? (?P<way>past|after|to|before|till) {HOUR}\b{NOT_LONG}{HALF}",
    rf"\b{HOUR}[:. ]{MINUTE}\b{NOT_LONG}{HALF}",
    rf"\b{HOUR}\b(?: ?oclock)?{NOT_LONG} ?(?P<half>am|pm)\b",
    rf"\b{HOUR} ?oclock\b",
    rf"\b(?:at|for|by|to) {HOUR}\b{NOT_LONG}",
)]
BARE = re.compile(rf"(?:at |for |the )*({HOUR})(?: one)?(?: please)?")

ABOUT = re.compile(r"\balarms?\b|\bwake me\b|\bwaking me\b|\bget me up\b")
CANCEL = re.compile(r"\b(cancel|delete|clear|remove|forget|(turn|switch) off|get rid of|stop)\b.*\balarms?\b|\bturn (my |the |that )?alarms? off\b|\b(don't|do not) wake me\b|\bno need to wake me\b")
ASK = re.compile(r"\b(what|which|when|any|list|check|have (i|you)|do i have|is (there|my|the)|did (i|you)|are you)\b.*(\balarms?\b|\bwak(e|ing) me\b)|^(my )?alarms?$")
CHANGE = re.compile(r"^(please |can you |could you )*(change|move|make|push|put)\b.*\balarm\b.*\b(to|for|at|back)\b")
SET = re.compile(r"^(hey |okay |ok |so |right |and |now |then |please |can you |could you |will you |would you |i want you to |i need you to |remember to )*"
                 r"(((set|make|create|put|add|start|give|get|i need|i want|i'd like)\b.*\balarms?\b)|((an? |the )?alarm\b)|wake me\b|get me up\b)")
REPEAT = re.compile(r"\b(every|each|daily|weekdays|weekends|(mon|tues|wednes|thurs|fri|satur|sun)days)\b")


def tidy(text: str) -> str:
    text = " ".join(text.lower().replace("\u2019", "'").split())
    text = TO_THE_HOUR.sub(r"\1 to \2", re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text))  # Whisper writes "half-four"
    text = re.sub(r"(?<=\d)(?=[ap]\.? ?m\b)", " ", text)  # "11.30am"
    text = re.sub(r"\b(1[0-2]|[1-9])([0-5]\d)(?= [ap]\.? ?m\b| in the (?:morning|afternoon|evening)\b|[.?!]?$)", r"\1:\2", text)  # "110pm", "1210 in the morning"
    text = re.sub(r"^(?:waking|wakened|waken|weaken|wake) up (?=at\b|in\b)", "wake me up ", text)  # what "wake me up at" can sound like
    text = re.sub(r"\b([ap])\.? ?m\b\.?", r"\1m", text).replace("o'clock", "oclock").replace("o clock", "oclock")
    return re.sub(r"[?!,;]|\.(?!\d)", "", text).strip()


def value(word: str) -> int:
    parts = [p for p in re.split(r"[ -]", word) if p not in ("oh", "o")]
    return int(word) if word.isdigit() else sum(SMALL.get(p, 0) for p in parts)


def when_in(text: str, now: datetime) -> datetime | None:
    """heard_time() for waking up: at bedtime "eleven" isn't an hour away, it's tomorrow's."""
    got = heard_time(text, now, True)
    return got[0] if got else None


def heard_time(text: str, now: datetime, waking: bool = False) -> tuple[datetime, str] | None:
    """The time of day somebody says, as the next moment it could mean, and the words it was in. None if there isn't one, or it makes no sense."""
    text = tidy(text)
    found = next((m for p in TIMES if (m := p.search(text))), None)
    if not found:
        return None
    got = found.groupdict()
    half = got.get("half")
    if got.get("name"):
        hour, minute = (0, 0) if got["name"] == "midnight" else (12, 0)
    else:
        hour, minute = value(got["hour"]), value(got["minute"]) if got.get("minute") else 0
        if got.get("past"):
            away = 15 if got["past"] == "quarter" else value(got["past"])
            hour, minute = (hour, away) if got["way"] in ("past", "after") else ((hour - 1) % 12 or 12, 60 - away)
        elif found.re is TIMES[1]:
            minute = 30
    if hour > 23 or not 0 <= minute < 60:
        return None
    exact = bool(got.get("name")) or hour > 12 or hour == 0
    if not half and not exact:
        half = "am" if re.search(r"\bmorning\b", text) else "pm" if re.search(r"\b(afternoon|evening|tonight|night)\b", text) else None
        if half == "pm" and hour == 12 and not re.search(r"\bafternoon\b", text):
            half = "am"  # twelve at night
    hours = [hour] if exact else [hour % 12 + (12 if half == "pm" else 0)] if half else [hour % 12, hour % 12 + 12]
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    named = next((i for i, d in enumerate(DAYS) if re.search(rf"\b{d}\b", text)), None)
    if named is not None:
        days = [(named - now.weekday()) % 7, (named - now.weekday()) % 7 + 7]
    elif re.search(r"\btomorrow\b", text):
        days = [0, 1] if now.hour < 5 else [1]  # said after midnight, tomorrow is what comes after sleeping
    elif re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", text):
        days = [0, 1] if re.search(r"\btonight\b", text) else [0]
    else:
        days = [0, 1]
    if len(hours) == 2 and (named is not None or re.search(r"\btomorrow\b", text)):
        hours = [hours[0] if 5 <= hours[0] <= 11 else hours[1]]  # 5 to 11 in the morning, 12 to 4 in the day
    could = sorted(t for d in days for h in hours if (t := midnight + timedelta(days=d, hours=h, minutes=minute)) > now)
    if waking and len(hours) == 2 and now.hour >= 20:
        could = [t for t in could if t.date() != now.date()] or could
    return (could[0], found.group(0)) if could else None


def day_of(when: datetime, now: datetime) -> str:
    away = (when.date() - now.date()).days
    return "today" if away == 0 else "tomorrow" if away == 1 else f"on {when:%A}"


def write_chime(path: Path, notes=CHIME * 2, note: float = 0.24, fade: float = 1.5) -> float:
    """The chime, twice over, as a WAV he can play, or other notes (0 is a gap). Returns its length in seconds."""
    rate, samples = 22050, [0] * 3300  # he loses the start of a sound
    for freq in notes:
        n = int(rate * note)
        samples += [int(15000 * min(1.0, i / 200) * (1 - i / n) ** fade * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return len(samples) / rate


class Alarms:
    def __init__(self, path: Path | None = SAVED, now=time.time):
        self.path, self.now, self.lock = path, now, threading.Lock()
        self.waiting: list[float] = []
        self.ringing, self.next_ring, self.rang = 0, 0.0, 0.0  # how many times it has rung just now, when again, and when it was last answered or gave up
        self.chime = False  # for cozmo_listen.say(): play the chime first
        self.asked = self.which = 0.0  # when he last asked "what time?", and which one to cancel
        try:
            self.waiting = sorted(float(w) for w in json.loads(path.read_text(encoding="utf-8"))) if path else []
        except (OSError, ValueError, TypeError):
            pass

    def save(self) -> None:
        if self.path:
            try:
                self.path.write_text(json.dumps(self.waiting), encoding="utf-8")
            except OSError as e:
                print(f"(couldn't keep the alarm: {e})", flush=True)

    def put(self, when: float) -> None:
        with self.lock:
            self.waiting = sorted({*self.waiting, when})
            self.save()

    def told(self, when: float) -> str:
        now = datetime.fromtimestamp(self.now())
        return f"{at(datetime.fromtimestamp(when))} {day_of(datetime.fromtimestamp(when), now)}"

    def list(self) -> str:
        if not self.waiting:
            return "You have no alarm set."
        return f"Your alarm{'s are' if len(self.waiting) > 1 else ' is'} set for {spoken([self.told(w) for w in self.waiting])}."

    def answered(self) -> None:
        """Somebody spoke to him, so it has done its job."""
        if self.ringing:
            self.ringing, self.rang, self.chime = 0, self.now(), False

    def hear(self, heard: str) -> str | None:
        """What to answer, if this was about an alarm. None if it wasn't."""
        text, now = tidy(heard), self.now()
        clock = datetime.fromtimestamp(now)
        if now - self.rang < SNOOZABLE_S and re.search(r"\bsnooze\b|\b(\w+|\d+) more minutes\b|\bwake me again\b", text):
            got = length(text)
            wait = got[0] if got and 60 <= got[0] <= 6 * 3600 else SNOOZE_S
            self.put(now + wait)
            self.rang = 0.0
            return f"Okay, {spoken_length(wait)} more."
        asked, which, self.asked, self.which = now - self.asked < 60, now - self.which < 60, 0.0, 0.0
        when = when_in(text, clock) or (when_in(f"at {m[1]}", clock) if (m := BARE.fullmatch(text)) else None)
        if asked and when:
            return self.set(when.timestamp())
        if which and (when or re.search(r"\b(all|both|every|everything)\b", text)):
            return self.cancel(when)
        if not ABOUT.search(text):
            return None
        if CANCEL.search(text):
            if when is None and len(self.waiting) > 1 and not re.search(r"\balarms\b|\b(all|both|every)\b", text):
                self.which = now
                return f"Which one? {self.list()}"
            return self.cancel(when)
        if CHANGE.search(text) and len(self.waiting) == 1 and when:
            with self.lock:
                self.waiting = []
            return self.set(when.timestamp())
        if ASK.search(text) and not re.search(r"\bset (an|another|a new)\b", text):
            return self.list()
        if not SET.search(text):
            return None
        if REPEAT.search(text):
            return "I can't do repeating alarms, only one at a time."
        got = length(text) if re.search(r"\bin (about |around )?(\d+|[a-z]+)\b", text) else None
        when = datetime.fromtimestamp(now + got[0]) if got else when
        if when is None:
            if re.search(r"\d", text) or re.search(r"\b(today|this (morning|afternoon|evening))\b", text) and any(p.search(text) for p in TIMES):
                return "I didn't get a time I can use. Say something like, half ten tomorrow."
            self.asked = now
            return "For what time?"
        return self.set(when.timestamp())

    def cancel(self, when: datetime | None) -> str:
        """The one at this time of day, or all of them."""
        with self.lock:
            gone = [w for w in self.waiting if when is None or datetime.fromtimestamp(w).time() == when.time()]
            self.waiting = [w for w in self.waiting if w not in gone]
            self.save()
        if not gone:
            return "There's no alarm to cancel." if not self.waiting else f"I have none at that time. {self.list()}"
        left = f" {self.list()}" if self.waiting else ""
        return ("Your alarm is off." if when is None else f"The one at {at(when)} is off.") + left if len(gone) == 1 else f"All {len(gone)} alarms are off.{left}"

    def set(self, when: float) -> str:
        now = self.now()
        if not 30 <= when - now <= AHEAD.total_seconds():
            return "I can only set an alarm up to a week ahead."
        when = when if when - now < 3600 else when // 60 * 60
        self.put(when)
        wait = when - now
        away = spoken_length(max(60, round(wait / 60) * 60)) if wait < 24 * 3600 else ""
        return f"Alarm set for {self.told(when)}{f', {away} from now' if away else ''}." + (" Set your phone too if it really matters." if wait > 2 * 3600 else "")

    def soon(self) -> str:
        """For "good night": the next one, if it's within a day."""
        near = [w for w in self.waiting if 0 < w - self.now() < 24 * 3600]
        return f"Your alarm is set for {at(datetime.fromtimestamp(near[0]))}".rstrip(".") + "." if near else ""

    def due(self) -> str | None:
        """What to say now, if one is going off. While it rings this gives something every EVERY_S seconds."""
        now = self.now()
        with self.lock:
            if self.waiting and self.waiting[0] <= now:
                when = self.waiting.pop(0)
                self.save()
                if now - when > LATE_S:
                    return f"I missed your alarm for {at(datetime.fromtimestamp(when))}, because I was switched off. Sorry."
                self.ringing = 0
                self.next_ring = now
            elif not self.ringing:
                return None
            if now < self.next_ring:
                return None
            if self.ringing >= RINGS:
                self.ringing, self.rang = 0, now
                return None
            self.ringing, self.next_ring, self.chime = self.ringing + 1, now + EVERY_S, True
        clock = datetime.fromtimestamp(now)
        hello = "Good morning." if clock.hour < 12 else "Good afternoon." if clock.hour < 18 else "Good evening."
        if self.ringing == 1:
            return f"{hello} It's {at(clock)}, and this is your alarm. Call me and I'll stop."
        return (f"It's {at(clock)}, time to get up.", f"Still me. It's {at(clock)}, you know.", f"{at(clock)}, and up you get.")[self.ringing % 3]


if __name__ == "__main__":
    print(Alarms(None).hear(" ".join(sys.argv[1:])) or "Nothing about an alarm there.")
