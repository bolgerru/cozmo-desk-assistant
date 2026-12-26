"""Reminders and alarms that come round again: "remind me every day at nine to take my tablets", "every Monday evening remind me to put the bins out",
"wake me at eight on weekdays", "stop reminding me about the bins".

Part of cozmo_listen.py. Fixed rules on the owner's own words, no Claude. Kept in repeats_state.json (private, local only). When its time comes, one is handed to his ordinary
timers or alarms, so it rings, repeats, snoozes and reaches the owner's phone just as those do. Nothing here goes in the calendar.
Try the phrases, saving nothing:  .venv\\Scripts\\python.exe jarvis_repeat.py
"""

import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from jarvis_alarms import DAYS, heard_time, tidy
from jarvis_day import at
from jarvis_notes import MAX_CHARS, POLITE, SECRET, spoken, words

SAVED = Path(__file__).resolve().with_name("repeats_state.json")
MOST, LATE_S = 20, 3600  # one missed by more than this, as he was off, is left for its next time
AHEAD_S = 12 * 3600  # an alarm is set this long before, so "what alarms do I have" and "cancel my alarm" work for the coming one alone
USUAL = {"morning": 9, "evening": 19, "night": 22, "afternoon": 14}
NAMES = "|".join(DAYS)
WHICH = rf"(?:day|morning|afternoon|evening|night|weekday|weekend|(?:{NAMES})s?)"
EVERY = re.compile(rf"\b(?:(?:every|each)(?: single)? (?P<a>{WHICH}(?:(?:,? and |,? or |, )(?:every |each |on )?{WHICH})*)(?: (?P<part>morning|afternoon|evening|night)s?\b)?"
                   rf"|(?P<daily>daily|every ?day)|on (?P<b>(?:weekdays|weekends|(?:{NAMES})s)(?:(?:,? and |, )(?:on )?(?:{NAMES})s)*)|(?:at |on )?(?P<c>weekdays|weekends|the weekends))\b", re.IGNORECASE)
ODD = re.compile(r"\b(?:every|each) (?:other|second|third|few|\d+|two|three|hour|minute|month|year|week|half)\b|\b(?:hourly|weekly|monthly|fortnight)", re.IGNORECASE)
REMIND = re.compile(r"\bremind me\b|\bgive me a reminder\b", re.IGNORECASE)
WAKE = re.compile(r"\bwake me\b|\bget me up\b|\bset (?:an?|my) (?:\w+ )?alarm\b|\balarm for\b", re.IGNORECASE)
STOP = re.compile(POLITE + r"(?:(?:stop|quit) reminding me|(?:don't|do not|no need to) remind me)(?: (?:to|about|that|of))?\s*(?P<a>.*?)(?: any ?more| every.*| each.*)?[.!?]*$"
                  r"|" + POLITE + r"(?:cancel|stop|delete|remove|drop|forget)(?: (?:the|my|that))? (?:repeating|daily|regular|recurring|weekday|weekly|every ?day)(?: (?P<kind>reminder|alarm)s?)?(?: (?:to|about|for|that))?\s*(?P<b>.*?)[.!?]*$"
                  r"|" + POLITE + r"(?P<c>(?:stop|quit) waking me(?: up)?)\b.*", re.IGNORECASE)
LIST = re.compile(POLITE + r"(?:what|which|list|read|tell me|do i have|show me)\b[^.?!]*\b(?:repeating|regular|daily|recurring)\b[^.?!]*\W*$", re.IGNORECASE)


def days_in(m: re.Match) -> list[int]:
    said = " ".join(g for g in (m["a"], m["b"], m["c"], m["daily"]) if g).lower()
    days = {i for i, d in enumerate(DAYS) if re.search(rf"\b{d}s?\b", said)}
    days |= set(range(5)) if "weekday" in said else set()
    days |= {5, 6} if "weekend" in said else set()
    return sorted(days) or list(range(7))


def day_words(days: list[int]) -> str:
    return {tuple(range(7)): "every day", tuple(range(5)): "on weekdays", (5, 6): "at weekends"}.get(tuple(days)) or "every " + spoken([DAYS[d].capitalize() for d in days])


def understood(text: str) -> dict | None:
    """{"kind", "days", "hour", "minute", "link", "what"}, or None if it's about anything else."""
    text = " ".join(text.replace("\u2019", "'").split())
    wake = bool(WAKE.search(text))
    if not (wake or REMIND.search(text)) or ODD.search(text) or not (m := EVERY.search(text)):
        return None
    if not re.match(POLITE + r"(?:remind me|give me a reminder|wake me|get me up|set |every|each|on |daily|weekdays|at )", text, re.IGNORECASE):
        return None  # "why does he remind me every day"
    plain = tidy(text)
    part = (m["part"] or next((p for p in USUAL if re.search(rf"\b(?:every|each) {p}\b", plain)), "")).lower()
    without = " ".join((text[:m.start()] + " " + text[m.end():]).split())
    got = heard_time(without, datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1))
    if got:
        hour, minute = got[0].hour, got[0].minute
        clear = re.search(r"\d ?[ap]\.? ?m\b|\b(?:in the|this) (?:morning|afternoon|evening)|\bat night\b|\bmidnight\b", plain) or re.search(r"\b(?:0\d|1[3-9]|2[0-3])[:.]", text)
        if not clear and hour < 12 and (part in ("evening", "afternoon", "night") or not part and not wake and 1 <= hour <= 6):
            hour += 12  # "every day at six" is the evening
        gone = r"\W*".join(re.escape(w) for w in got[1].split()).replace("oclock", r"o\W*clock")
        gone = re.sub(r"([ap])m\b", r"\1\\W*m", gone)  # he hears "3 p.m."
        without = re.sub(rf"\b(?:(?:at|by|for|around|about)\W+)*{gone}(?:\W*[ap]\.?\W?m\b\.?)?(?:\W+(?:in the (?:morning|afternoon|evening)|at night|o'?clock))*", " ", without, count=1, flags=re.IGNORECASE)
    elif part and not wake:
        hour, minute = USUAL[part], 0
    else:
        return {"kind": "alarm" if wake else "timer", "ask": True}
    kept = {"days": days_in(m), "hour": hour, "minute": minute}
    if wake:
        return kept | {"kind": "alarm", "link": "", "what": ""}
    what = REMIND.split(without, maxsplit=1)
    what = what[1] if words(what[1]) else ""
    link = re.match(r"\W*(to|that|about|of)\b", what, re.IGNORECASE)
    what = re.sub(r"^\W*(?:to|that|about|of)\b|\bplease\b", " ", what, flags=re.IGNORECASE)
    what = " ".join(what.split()).strip(" ,.!?")[:MAX_CHARS]
    if not words(what):
        return None
    return kept | {"kind": "timer", "link": link[1].lower().replace("of", "about") if link else "to", "what": what}


class Repeats:
    def __init__(self, path: Path | None = SAVED, now=time.time):
        self.path, self.now, self.lock = path, now, threading.RLock()
        self.gone: list[tuple[int, int]] = []  # alarms just stopped, whose next ring may be set already
        self.items: list[dict] = []  # understood()'s, with "last": the last day it was handed over, as 
        try:
            kept = json.loads(path.read_text(encoding="utf-8")) if path else []
            self.items = [{"kind": str(i["kind"]), "days": [int(d) for d in i["days"]], "hour": int(i["hour"]), "minute": int(i["minute"]), "link": str(i["link"]), "what": str(i["what"]), "last": str(i["last"])} for i in kept]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def change(self, items: list[dict]) -> None:
        self.items = items
        if self.path:
            new = self.path.with_suffix(".new")
            new.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            new.replace(self.path)

    @staticmethod
    def told(item: dict) -> str:
        when = f"{day_words(item['days'])} at {at(datetime(2000, 1, 1, item['hour'], item['minute']))}"
        return f"wake you {when}" if item["kind"] == "alarm" else f"remind you {when} {item['link']} {turned(item['what'])}"

    def reminders(self) -> list[str]:
        """The reminders in words, without the alarms, for "what reminders do I have?"."""
        return [f"{day_words(i['days'])} at {at(datetime(2000, 1, 1, i['hour'], i['minute']))}, {turned(i['what'])}" for i in self.items if i["kind"] == "timer"]

    def hear(self, text: str) -> str | None:
        with self.lock:
            if LIST.match(text):
                return "Nothing that repeats." if not self.items else stop("I " + "; I ".join(self.told(i) for i in self.items[:6]))
            if m := STOP.match(text.replace("\u2019", "'")):
                return self.stop(m)
            got = understood(text)
            if not got:
                return None
            if got.get("ask"):
                return "At what time? Say it all again with the time in it."
            if SECRET.search(got["what"]) and re.search(r"\d", got["what"]):
                return "Better not. I don't keep codes or passwords."
            if len(self.items) >= MOST:
                return "I have too many of those already. Cancel one first."
            clock = datetime.fromtimestamp(self.now())
            passed = (clock.hour, clock.minute) >= (got["hour"], got["minute"])
            self.change([i for i in self.items if (i["kind"], i["days"], i["hour"], i["minute"], i["what"]) != (got["kind"], got["days"], got["hour"], got["minute"], got["what"])]
                        + [got | {"last": f"{clock:%Y-%m-%d}" if passed else ""}])
            return stop(f"Okay. I'll {self.told(self.items[-1])}") + (" Set your phone too if it really matters." if got["kind"] == "alarm" else "")

    def stop(self, m: re.Match) -> str | None:
        kind = "alarm" if m["c"] or (m["kind"] or "").lower() == "alarm" else "timer" if m["a"] is not None or (m["kind"] or "").lower() == "reminder" else None
        what = words(EVERY.sub(" ", m["a"] or m["b"] or ""))
        could = [i for i in self.items if kind in (None, i["kind"])]
        if what:
            most = max((len(words(i["what"]) & what) for i in could), default=0)
            could = [i for i in could if most and len(words(i["what"]) & what) == most]  # the best match, not any that shares a word
        if len(could) > 1 and (days := EVERY.search(m[0])):
            could = [i for i in could if i["days"] == days_in(days)] or could
        if not could:
            return None if m["kind"] is None or not self.items else "There's none like that."
        if len(could) > 1:
            return stop("Which one? I " + "; I ".join(self.told(i) for i in could[:4]))
        self.drop(lambda i: i is could[0])
        return f"Okay, I won't {self.told(could[0])} any more."

    def drop(self, which) -> bool:
        """Take off those which(item) is true for."""
        with self.lock:
            off = [i for i in self.items if which(i)]
            if off:
                self.change([i for i in self.items if i not in off])
                self.gone += [(i["hour"], i["minute"]) for i in off if i["kind"] == "alarm"]
            return bool(off)

    def step(self, timers, alarms) -> None:
        """Hand over what is due. Called every second or so."""
        while self.gone:
            hour, minute = self.gone.pop()
            with alarms.lock:
                alarms.waiting = [w for w in alarms.waiting if not (w - self.now() < AHEAD_S and (at_ := datetime.fromtimestamp(w)).hour == hour and at_.minute == minute)]
                alarms.save()
        if not self.items:
            return
        with self.lock:
            now, items, new = self.now(), self.items, []
            clock = datetime.fromtimestamp(now)
            for i in items:
                for ahead in (0, 1) if i["kind"] == "alarm" else (0,):
                    when = (clock + timedelta(days=ahead)).replace(hour=i["hour"], minute=i["minute"], second=0, microsecond=0)
                    day, left = f"{when:%Y-%m-%d}", when.timestamp() - now
                    if when.weekday() not in i["days"] or i["last"] >= day:
                        continue
                    if i["kind"] == "alarm" and 0 < left < AHEAD_S:
                        alarms.put(when.timestamp())
                    elif i["kind"] == "timer" and -LATE_S < left <= 0:
                        with timers.lock:
                            timers.waiting = sorted(timers.waiting + [(now, f"{'' if i['link'] == 'to' else i['link'] + ' '}{turned(i['what'])}")])
                            timers.save()
                    elif left > -LATE_S:
                        continue  # still to come
                    i = i | {"last": day}
                new.append(i)
            if new != items:
                self.change(new)


def stop(words: str) -> str:
    return words if words.endswith(".") else words + "."


def turned(text: str) -> str:
    return re.sub(r"\bmy\b", "your", re.sub(r"\bi'm\b", "you're", text, flags=re.IGNORECASE), flags=re.IGNORECASE)


if __name__ == "__main__":
    mine = Repeats(None)
    for phrase in ("Remind me every day at 9 to take my tablets.", "every Monday evening remind me to put the bins out", "Remind me to ring my mother every Sunday at six", "remind me every weekday at half eight about the bus",
                   "Remind me at 10 pm every night to charge my watch", "wake me at 8 on weekdays", "Wake me up every morning at half seven", "Set an alarm for 9:30 every Saturday and Sunday", "remind me on Tuesdays and Thursdays at 5 pm to pack my kit",
                   "every morning remind me to stretch", "remind me daily at noon to drink water", "remind me every day to stretch", "remind me every day at 18:00 that dinner is on",
                   "what are my repeating reminders", "stop reminding me about the bins", "stop waking me on weekdays", "cancel the daily reminder to take my tablets",
                   # and these are for something else
                   "remind me every other day at 9 to water the plants", "why do you remind me every day", "remind me at 9 to take my tablets", "wake me up at 8", "what's on every Monday", "I train every day at 9", "stop reminding me", "cancel my alarm", "every day is the same"):
        print(f"{phrase!r:70} {mine.hear(phrase)}")
