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
from jarvis_extras import ONES, TENS, TO_THE_HOUR, length, quarters, spoken_length
from jarvis_notes import spoken

SAVED = Path(__file__).resolve().parent / "alarms.json"
RINGS, EVERY_S = 10, 40  # how often it rings before he gives up, and how far apart
SNOOZE_S, SNOOZABLE_S = 600, 1800
LATE_S = 2 * 3600  # missed by more than this (he was off), he only says so
AHEAD = timedelta(days=7)
CHIME = (523, 659, 784, 1047, 784, 1047)  # played before each ring

DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
IN_BED = re.compile(r"\bwake me\b|\bget me up\b|\bwake up at\b")  # asking for that is going to sleep, or having a nap. "Set an alarm for nine" may be for anything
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
CANCEL = re.compile(r"\b(cancel|skip|delete|clear|remove|forget|(turn|switch) off|get rid of|stop)\b.*\balarms?\b|\bturn (my |the |that )?alarms? off\b|\b(don't|do not) wake me\b|\bno need to wake me\b")
ASK = re.compile(r"\b(what|which|when|any|how many|list|check|have (i|you)|do i have|is (there|my|the)|did (i|you)|are you)\b.*(\balarms?\b|\bwak(e|ing) me\b)|^(my )?alarms?$")
POLITE = r"(?:(?:please|can you|could you|will you|actually|no|and|so|oh|okay|ok|just) )*"
CHANGE = re.compile(rf"^{POLITE}(?:change|move|make|push|put|bring|shift|switch|set)\b.*(?:\balarm\b|\b(?:it|that)\b)")
MORE_SLEEP = re.compile(r"(?:(?:please|just|jarvis|let me (?:sleep|lie in|stay in bed)(?: for| in)?|give me|i need|i want|can i have) )*(?=.*\b(?:another|more|longer|sleep|lie in|stay in)\b)(?:another )?(?:(?!how\b|what\b)[\w ]{1,20} )?(?:minutes?|mins|hours?)(?: more| longer)?(?: please)?")
ON_TO = re.compile(r"(?:add|put|take|knock) .+? (?:to|on to|onto|on|off|from) (?:my|the) .*?\balarm\b")
SOONER = re.compile(r"\b(?:earlier|sooner|forwards?|take|knock)\b")
SHIFT = re.compile(rf"^{POLITE}(?:(?:change|move|make|push|put|bring|shift|set)\b.*\b(?:alarm|it|that)\b|wake me(?: up)?\b|get me up\b).*\b(?:later|back|earlier|sooner|forwards?)\b")
DAY_SAID = re.compile(rf"\b(?:today|tonight|tomorrow|{'|'.join(DAYS)})\b")
HALF_SAID = re.compile(r"\b(?:am|pm|morning|afternoon|evening|night|noon|midday|midnight)\b|\b(?:1[3-9]|2[0-3]|0\d)[:. ]?\d\d\b")
BESIDE_TIME = re.compile(rf"\b(?:at|for|on|in|the|this|please|instead|oclock|today|tonight|tomorrow|morning|afternoon|evening|night|{'|'.join(DAYS)})\b")  # what may stand round a time and still leave it only a time
RECENT_S, JUST_SET_S = 120, 600
ANSWER = set("""the my one ones alarm alarms at for on in of it please just that this cancel delete remove turn off get rid yes yeah um uh oh ok okay sorry i mean meant s am pm oclock o clock half quarter past to
    all both every everything them first early earlier earliest next second last late later latest today tonight tomorrow morning afternoon evening night""".split()) | set(DAYS)  # what an answer to "Which one?" is made of
SET = re.compile(r"^(hey |okay |ok |so |right |and |now |then |please |can you |could you |will you |would you |i want you to |i need you to |remember to )*"
                 r"(((set|make|create|put|add|start|give|get|i need|i want|i'd like)\b.*\balarms?\b)|((an? |the )?alarm\b)|wake me\b|get me up\b)")
BEFORE = re.compile(r"(?:(?:please|can you|could you|jarvis|hey) )*(?:wake me(?: up)?|get me up|set (?:an|my) alarm(?: for)?|(?P<remind>remind me)) (?P<long>[a-z0-9 ]+?) before (?:my |the )?(?P<what>[a-z0-9' ]+?)(?: (?P<day>tomorrow|today))?(?: (?:morning|please))*")
REPEAT = re.compile(r"\b(every|each|daily|weekdays|weekends|(mon|tues|wednes|thurs|fri|satur|sun)days)\b")


def tidy(text: str) -> str:
    text = quarters(" ".join(text.lower().replace("\u2019", "'").split()))
    text = re.sub(r"^\W*(?:(?:(?:hey|hi|ok|okay|so|and|please)\W+)*jarvis\W+)+(?=\w)", "", text)  # called and asked in one breath, "Hey Jarvis, set an alarm for nine" set none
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


def only_time(words: str, now: datetime) -> bool:
    """Whether these words are a time of day, with at most its day or "please", and nothing else."""
    got = heard_time(f"at {words}", now)
    return bool(got) and not BESIDE_TIME.sub("", f"at {tidy(words)}".replace(got[1], " ", 1)).strip()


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
        self.bed, self.bedded = None, 0.0  # the alarm they are asleep until, and when they were last known to be going to sleep, or still asleep
        self.chime = False  # for cozmo_listen.say(): play the chime first
        self.asked_bed = 0.0
        self.last, self.last_at, self.spoke = 0.0, 0.0, 0.0  # the alarm set last and when, and when alarms were last talked about: "make it 8 instead"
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
        had, text, waking = list(self.waiting), tidy(heard), time.time() - self.asked_bed < 60
        snoozed = self.now() - self.rang < SNOOZABLE_S
        said = self.heard(heard)
        if said:
            self.spoke = self.now()
        self.asked_bed = time.time() if said == "For what time?" and IN_BED.search(text) else 0.0
        if new := [w for w in self.waiting if w not in had]:
            if IN_BED.search(text) or waking or snoozed and "snooze" in text or "more minutes" in text:
                self.to_bed(new[0])
        return said

    def to_bed(self, until: float) -> None:
        """They asked to be woken then. Late, in the morning, or if it's soon, they are off to sleep, and until it rings nothing of his own may wake them (he took being asked for being up)."""
        now = self.now()
        if until - now <= 4 * 3600 or until - now <= 13 * 3600 and not 15 <= datetime.fromtimestamp(now).hour < 21:
            self.bed, self.bedded = until, now

    def in_bed(self, up_at: float = 0.0) -> bool:
        """Whether they are asleep until an alarm that hasn't rung yet. up_at: when their phone last came off its charger."""
        if self.bed is not None and (self.bed not in self.waiting or up_at > self.bedded):
            self.bed = None
        return self.bed is not None

    def heard(self, heard: str) -> str | None:
        text, now = tidy(heard), self.now()
        clock = datetime.fromtimestamp(now)
        if now - self.rang < SNOOZABLE_S and (re.search(r"\bsnooze\b|\b(\w+|\d+) more minutes\b|\bwake me again\b", text) or MORE_SLEEP.fullmatch(text)):
            got = length(re.sub(r"\b(?:more|another)\b ?", "", text.replace("another hour", "an hour")))  # "five more minutes" gave ten
            wait = got[0] if got and 60 <= got[0] <= 6 * 3600 else SNOOZE_S
            self.put(now + wait)
            self.rang = 0.0
            return f"Okay, {spoken_length(wait)} more."
        asked, which, self.asked, self.which = now - self.asked < 60, now - self.which < 60, 0.0, 0.0
        when = when_in(text, clock) or (when_in(f"at {m[1]}", clock) if (m := BARE.fullmatch(text)) else None)
        if asked and (got := length(text)) and re.fullmatch(r"(?:in |about |around |make it |say |let's say |another )*", (text.replace(got[1], "").replace("please", "").strip() + " ").lstrip()):  # "in twenty minutes"
            return self.set(now + got[0])
        if asked and when is None and (bare := BARE.fullmatch(re.sub(r"^(?:(?:um|uh|oh|just|make it|make that|let's say|say|let's go with|go with|set it|about|around|maybe|by|before|for|at) )+", "", text))):  # "make it 8"
            when = when_in(f"at {bare[1]}", clock)
            return self.set(when.timestamp()) if when else None
        rest = re.sub(r"\W+", " ", f"at {text}".replace(got[1], " ", 1) if (got := heard_time(f"at {text}", clock)) else text).split()
        asked = asked and all(w in ANSWER or w.isdigit() or w in ("wake", "me", "up", "set", "make", "an", "a", "in", "say", "about", "around", "maybe", "before", "by", "let's", "lets", "let", "go", "with") for w in rest)
        which = which and all(w in ANSWER or w.removesuffix("s") in ANSWER or w.isdigit() for w in rest)  # "what's the weather tomorrow", asked straight after, is no answer
        if asked and when:
            return self.set(when.timestamp())
        if which and re.search(r"\b(all|both|every|everything)\b", text):
            return self.cancel(None)
        if which and (these := self.meant(f"at {m[1]}" if (m := BARE.fullmatch(text)) else text, clock)) is not None:
            if len(these) > 1:
                self.which = now
                return f"Which one? {self.list()}"
            return self.cancel(these)
        if moved := self.move(text, clock):
            return moved
        if not ABOUT.search(text):
            return None
        if CANCEL.search(text):
            if re.search(r"\band\b.* (?:set|make|wake|put|have|add|change|move)\b", text):  # jarvis_several.py couldn't cut it: with only half of it done, nothing would ring
                return "I didn't follow all of that, so I changed nothing. " + self.list()
            every, these = re.search(r"\balarms\b|\b(all|both|every)\b", text), self.meant(text, clock)
            if len(self.waiting if these is None else these) > 1 and not every:
                self.which = now
                return f"Which one? {self.list()}"
            return self.cancel(these)
        if SET.search(text) and re.search(r"\b(?:unless|only if|if) (?!i'm\b|i am\b|i've\b|i haven't\b|i'm not\b)", text):
            return "I can only go by a time, so I haven't set one. Say, wake me at, and the time."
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
        first, _, rest = text.partition(" and ")  # "at 7 and 7:15" was only one of them
        if rest and heard_time(first, clock, True) and (more := heard_time(f"at {rest}", when)) and re.fullmatch(rf"(?:at |for |another (?:one )?(?:at |for ))?{re.escape(more[1].removeprefix('at '))}(?: ?[ap]m)?(?: (?:tomorrow|in the morning))?", rest):
            second, when = more[0], heard_time(first + (" tomorrow" if "tomorrow" in rest else ""), clock, True)[0]
            second = heard_time(f"at {rest.replace('tomorrow', '')}", when)[0]
            if second - when < timedelta(hours=12) and second.timestamp() - now < AHEAD.total_seconds():
                self.put(when.timestamp()); self.put(second.timestamp())
                return f"Alarms set for {self.told(when.timestamp())} and {self.told(second.timestamp())}." + (" Set your phone too if it really matters." if when.timestamp() - now > 2 * 3600 else "")
        return self.set(when.timestamp())

    def before(self, heard: str, events, timers) -> str | None:
        """"Wake me an hour before my first lecture", "remind me ten minutes before the dentist": from the calendar he keeps up, which holds today and tomorrow. None if that isn't what it is."""
        m = BEFORE.fullmatch(tidy(heard))
        got = length(m["long"]) if m else None
        if not got or events is None or not events.fresh():
            return None
        now, wake = self.now(), m["remind"] is None
        clock = datetime.fromtimestamp(now)
        what = [w for w in re.findall(r"[a-z]+", m["what"]) if w not in ("first", "next", "thing", "event", "my", "the")]
        day = None if not m["day"] else clock.date() + timedelta(days=m["day"] == "tomorrow" and clock.hour >= 5)  # said after midnight, tomorrow is what comes after sleeping
        found = [(w, t) for w, t, _ in events.events if w - got[0] > now + 30 and day in (None, datetime.fromtimestamp(w).date()) and all(x in t.lower() for x in what)]
        if not found:
            return "I can't find that in your calendar for today or tomorrow." if wake else None
        when, title = found[0]
        start = f"{title} is at {at(datetime.fromtimestamp(when))}".rstrip(".") + "."
        if wake:
            said = self.set(when - got[0])
            if self.waiting and IN_BED.search(tidy(heard)):
                self.to_bed((when - got[0]) if when - got[0] in self.waiting else (when - got[0]) // 60 * 60)
            return said + " " + start
        with timers.lock:
            timers.waiting = sorted(timers.waiting + [(when - got[0], f"{title} at {at(datetime.fromtimestamp(when))}".rstrip("."))])
            timers.save()
        return f"Okay. I'll remind you {spoken_length(got[0])} before, at {at(datetime.fromtimestamp(when - got[0]))}".rstrip(".") + ". " + start

    def cancel(self, these: list[float] | None) -> str:
        """These, or all of them."""
        with self.lock:
            gone = [w for w in self.waiting if these is None or w in these]
            self.waiting = [w for w in self.waiting if w not in gone]
            self.save()
        if not gone:
            return "There's no alarm to cancel." if not self.waiting else f"I have none for then. {self.list()}"
        left = f" {self.list()}" if self.waiting else ""
        return ("Your alarm is off." if these is None else f"The one at {at(datetime.fromtimestamp(gone[0]))} is off.") + left if len(gone) == 1 else f"{'Both' if len(gone) == 2 else f'All {len(gone)}'} alarms are off.{left}"

    def meant(self, text: str, clock: datetime) -> list[float] | None:
        """The alarms these words pick out: by their time, day, part of the day or place in the row. None if they don't say. "My 7 o'clock alarm", said in the morning, may be this evening's
        ("I have none at that time")."""
        for said in (re.sub(r"\b(?:my|the|that|alarms?)\b", " at ", text), text):
            if heard_time(said, clock):
                return self.at_time(said)
        day, part = DAY_SAID.search(text), re.search(r"\b(?:morning|afternoon|evening|night|tonight)\b", text)
        these = [(w, datetime.fromtimestamp(w)) for w in self.waiting]
        if day:
            away = {"today": 0, "tonight": 0, "tomorrow": int(clock.hour >= 5)}.get(day[0])  # past midnight, tomorrow is what comes after sleeping
            these = [(w, t) for w, t in these if ((t.date() - clock.date()).days == away if away is not None else f"{t:%A}".lower() == day[0])]
        if part:
            first, last = {"morning": (0, 12), "afternoon": (12, 18)}.get(part[0], (17, 24))
            these = [(w, t) for w, t in these if first <= t.hour < last]
        if not day and not part and not re.search(r"\b(?:first|earl(?:y|ier|iest)|next|second|last|late(?:r|st)?) (?:one|alarm)\b", text):
            return None
        these = [w for w, _ in these]
        if m := re.search(r"\b(first|early|earlier|earliest|next|second|last|late|later|latest) (?:one|alarm)\b", text):
            these = these[1:2] if m[1] == "second" else these[-1:] if m[1].startswith("la") else these[:1]
        return these

    def at_time(self, words: str) -> list[float]:
        """The alarms waiting at the time of day in these words, morning or evening unless they say which."""
        got = heard_time(words, datetime.fromtimestamp(self.now()))
        if not got:
            return []
        same = [w for w in self.waiting if (t := datetime.fromtimestamp(w)).minute == got[0].minute and (t.hour - got[0].hour) % (24 if HALF_SAID.search(words) else 12) == 0]
        return [w for w in same if datetime.fromtimestamp(w).date() == got[0].date()] if DAY_SAID.search(words) else same

    def move(self, text: str, clock: datetime) -> str | None:
        """"Move my alarm to 8", "make my 7 o'clock alarm ten minutes later", "wake me at 8 instead". None if it isn't that. The old one never stays, and with no day said the new one is
        on the old one's day: at one in the afternoon, tomorrow's 7 moved "to 8" became this evening's."""
        named, shift = re.search(r"\balarm\b", text), None
        if not self.waiting and named and re.match(rf"{POLITE}(?:change|move|push|bring|shift)\b", text):
            return "You have no alarm set."
        if not self.waiting or REPEAT.search(text) or re.search(r"\b(?:another|new)\b", text) or not (named or IN_BED.search(text) or self.now() - self.spoke < RECENT_S):
            return None
        instead, change = re.search(r"\binstead\b", text), CHANGE.search(text)
        if (SHIFT.search(text) or ON_TO.search(text)) and (got := length(text)) and not re.search(r"\bthan\b", text):
            shift, old = -got[0] if SOONER.search(text) else got[0], text.replace(got[1], " ")
        elif instead and (named or change or IN_BED.search(text)):
            new, _, old = text.partition(" instead")
            new = re.sub(r"^.*?\b(?:it|that)\b", "", new) if not named else new
        elif change:  # "to" is also in "quarter to eight", so the right one is where what follows is a time and nothing else
            cuts = [m for m in re.finditer(r" (?:to|till|until|for|at) ", text)] + ([m] if not named and (m := re.search(r" (?:it|that) (?=\w)", text)) else [])
            cut = next((m for m in cuts if only_time(text[m.end():], clock) and (" from " not in text[:m.start()] or heard_time("at " + text[:m.start()].partition(" from ")[2], clock))), None)
            if not cut or re.match(rf"{POLITE}(?:set|put|make)\b", text) and cut[0].strip() in ("for", "at") and named:
                return None  # "set my alarm for 8" is a new one
            old, new = text[:cut.start()].replace(" from ", " at "), text[cut.end():]
        else:
            return None
        said = re.sub(r"\b(?:my|the|that|alarm)\b", " at ", old)
        which = self.at_time(said) if heard_time(said, clock) else None
        if which == []:
            return f"I have none at that time. {self.list()}"
        which = which or self.waiting
        if len(which) > 1 and self.last in which and self.now() - self.last_at < JUST_SET_S:
            which = [self.last]
        if len(which) > 1:
            return f"{self.list()} Say which one, like, move my {at(datetime.fromtimestamp(which[0]))} alarm."
        was = which[0]
        when = was + shift if shift else self.moved(new, was, clock)
        if when is None:
            return None
        if when - self.now() < 30:
            return f"That time has gone, so I left it. {self.list()}"
        if when - self.now() > AHEAD.total_seconds():
            return "I can only set an alarm up to a week ahead."
        with self.lock:
            self.waiting = [w for w in self.waiting if w != was]
        slept = self.bed == was
        answer = self.set(when)
        if slept:
            self.bed = self.last  # still in bed, till the new one
        return answer.replace("Alarm set for", "Alarm moved to", 1)

    def moved(self, words: str, was: float, clock: datetime) -> float | None:
        """The new time for an alarm that was set for was."""
        words = f"at {words.strip()}"
        if DAY_SAID.search(words):
            got = heard_time(words, clock, True)
            return got[0].timestamp() if got else None
        old = datetime.fromtimestamp(was)
        got = heard_time(words, old.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1))
        if not got:
            return None
        could = [got[0]] if HALF_SAID.search(words) else [got[0], got[0] + timedelta(hours=12)]
        could = [t for t in could if t > clock] or [t + timedelta(days=1) for t in could]
        return min(could, key=lambda t: abs((t - old).total_seconds())).timestamp()

    def set(self, when: float) -> str:
        now = self.now()
        if when - now < 30:
            return "That's less than a minute away, so I haven't set one."
        if when - now > AHEAD.total_seconds():
            return "I can only set an alarm up to a week ahead."
        when = when if when - now < 3600 else when // 60 * 60
        self.put(when)
        self.last, self.last_at = when, now
        wait = when - now
        away = spoken_length(max(60, round(wait / 60) * 60)) if wait < 24 * 3600 else ""
        return f"Alarm set for {self.told(when)}{f', {away} from now' if away else ''}." + (" Set your phone too if it really matters." if wait > 2 * 3600 else "")

    def soon(self) -> str:
        """For "good night": the next one, if it's within a day."""
        near = [w for w in self.waiting if 0 < w - self.now() < 24 * 3600]
        return f"Your alarm is set for {at(datetime.fromtimestamp(near[0]))}".rstrip(".") + "." if near else ""

    def still(self) -> str:
        """For "good morning", up before it: the next one if it's within 12 hours, so it doesn't ring in an empty room."""
        near = [w for w in self.waiting if 0 < w - self.now() < 12 * 3600]
        return f"Your alarm for {at(datetime.fromtimestamp(near[0]))}" + " is still on." if near else ""

    def due(self) -> str | None:
        """What to say now, if one is going off. While it rings this gives something every EVERY_S seconds."""
        now = self.now()
        with self.lock:
            if self.waiting and self.waiting[0] <= now:
                when = self.waiting.pop(0)
                if when == self.bed:
                    self.bed, self.bedded = None, now  # slept through, it isn't being up either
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
