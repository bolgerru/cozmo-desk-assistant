"""Bedtime and quiet: "go home, it's late", "good night", "stay quiet for an hour", "stay quiet till tomorrow", "good morning".

Part of cozmo_alive.py. Fixed rules on what the mic heard, so nothing here uses Claude (the owner asked for this).
Resting, he stays on his charger and says nothing of his own accord, but timers still go off and "Hey Jarvis" still works.
Late, with the room dark for a few minutes and the owner's phone near, it's night without a word said ("if the lights are off and it's late, he should assume
I'm asleep"). A night ends with "good morning", or once the room has been dark and is then properly lit again. No picture is kept: only how light it is.
Run it alone to see how it understands a list of phrases.
"""

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import jarvis_extras as extras

SAVED = Path(__file__).resolve().parent / "jarvis_rest.json"  # so a restart in the night doesn't wake him
MORNING = 8  # "till tomorrow" and "till the morning" with no light to go by
EARLIEST = 5  # lights before this are somebody up in the night, not the morning
BRIGHT_FOR_S = 120  # and a light must stay on this long
DARK_FOR_S = 60
LATE = 22, 7  # between these hours a dark room means the owner has gone to bed
ASSUME_S = 180  # once it has been dark this long
DARK, LIGHT = 16, 20  # the same as in cozmo_night.py: nine tenths of the picture under this, and three quarters of it over this

POLITE = r"^((hey|jarvis|okay|ok|right|please|now|so|well|can you|could you|will you|just|it's late|it is late|i'm going to (bed|sleep)|i'm off to bed) ?)+"
TAIL = r"( (please|now|jarvis|then|thanks|thank you|buddy|mate|it's late|it is late|i'm going to (bed|sleep)))+$"
TILL = r"(until|till|til)"
TOMORROW = rf"{TILL} (tomorrow|the morning|morning|i('m| am) (up|awake)|i wake up|i get up|it's (bright|light)|the lights? (is|are|go|goes|come|comes) (back )?on)( morning)?"
QUIET = r"(stay|be|keep|go|remain) (quiet|quite|silent)|(stop|no more) (talking|chatting|noise)|(shut up|shush|hush|do not disturb|don't disturb me|quiet|no talking|not a word|don't (talk|speak|say anything|make (a sound|any noise|noise)))|leave me alone|stay on (your|the) charger|(have a |take a )?rest"
NIGHT = (r"(good ?night|night night|nighty night|sleep well|bed ?time|time for bed|sleep time|i'm (heading|away|off|going)( off| up)* to (bed|sleep))( cozmo)?"
         r"|(go|get|head)( back)?( to)? (sleep|bed)( for the night)?|(go|get|head)( back)?( home| to (your|the) charger) (for the night|and (go to )?sleep|and stay there)"
         rf"|((go|get|head)( back)?( home| to (your|the) charger)|stay home|go to (sleep|bed)|sleep)( and stay there)? {TOMORROW}")
MORN = r"(good ?morning|morning|wakey wakey|rise and shine|wake up|(you can )?(get|wake) up( now)?|i'm (up|awake)|time to (get|wake) up)( cozmo)?"
DONE = r"(you can (talk|speak|make noise|come out|move)|stop being quiet|quiet time is over|end quiet( time)?|(you're|you are) (free|allowed out))( again| now)?"


def tidy(heard: str) -> tuple[str, bool]:
    """The words without the politeness, and whether he said it was late or he was off to bed."""
    text = " ".join(re.findall(r"[a-z0-9:']+", heard.lower().replace("\u2019", "'")))
    late = bool(re.search(r"\b(it's|it is) (getting )?late\b|\bi'm (going to|off to) (bed|sleep)\b", text))
    text = text.replace("getting late", "late")
    return re.sub(TAIL, "", re.sub(POLITE, "", text)).strip(), late


def clock(text: str, now: datetime) -> datetime | None:
    """The next time it is this o'clock: "9", "half 9", "9:30", "7 am", "10 pm"."""
    m = re.fullmatch(r"(?:about |around )?(half (?:past )?)?(\d{1,2}|[a-z]+)(?::(\d\d)| (\d\d))?(?: o'?clock)?(?: (am|pm|a m|p m|in the morning|in the evening|at night|tomorrow|tonight))*", text)
    if not m:
        return None
    hour = int(m[2]) if m[2].isdigit() else extras.number(m[2])
    if hour is None or hour != int(hour) or not 0 <= hour <= 23:
        return None
    hour, minute = int(hour), 30 if m[1] else int(m[3] or m[4] or 0)
    if minute > 59:
        return None
    said = m[5] or ""
    if said in ("pm", "p m", "in the evening", "at night", "tonight") and hour < 12:
        hours = [hour + 12]
    elif said in ("am", "a m", "in the morning", "tomorrow") or hour > 12:
        hours = [hour % 24 if hour != 12 or said == "tomorrow" else 0]
    else:
        hours = [hour % 24, (hour + 12) % 24]  # whichever comes first
    times = []
    for h in hours:
        at = now.replace(hour=h, minute=minute, second=0, microsecond=0)
        if at <= now or (said == "tomorrow" and at.date() == now.date()):
            at += timedelta(days=1)
        times.append(at)
    return min(times)


class Rest:
    def __init__(self, path: Path | None = SAVED, now=time.time):
        self.path, self.now = path, now
        self.kind, self.until = None, None  # kind: "quiet" or "night". until: when it ends by the clock, if it does
        self.dark_seen, self.since, self.looks_dark, self.told = False, None, None, False
        try:
            kept = json.loads(path.read_text(encoding="utf-8")) if path else {}
            self.kind, self.until, self.dark_seen = kept.get("kind"), kept.get("until"), bool(kept.get("dark_seen"))
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps({"kind": self.kind, "until": self.until, "dark_seen": self.dark_seen}), encoding="utf-8")

    def begin(self, kind: str, until: float | None) -> None:
        self.kind, self.until, self.dark_seen, self.since, self.looks_dark, self.told = kind, until, False, None, None, False
        self.save()

    def end(self) -> None:
        self.begin(None, None)

    def resting(self) -> bool:
        """Whether he should be quiet on his charger. Notices by itself when the time is up."""
        if self.kind and self.until and self.now() >= self.until:
            print("His quiet time is over.", flush=True)
            self.end()
        return bool(self.kind)

    def hear(self, heard: str) -> tuple[str, str] | None:
        """What to do ("rest" or "wake") and what to say, or None if it was about something else."""
        text, late = tidy(extras.quarters(heard))
        now = datetime.fromtimestamp(self.now())
        if re.fullmatch(MORN, text) or (self.kind and re.fullmatch(DONE, text)):
            hello = "Good morning." if now.hour < 12 and "morning" in text else ""
            if self.kind is None:
                return ("wake", hello or "Hello.") if "morning" in text else None
            if self.kind == "night" and self.looks_dark:  # he can't see to drive, and it may not have been the owner
                self.told = True
                return "wait", (hello + " I'll come out when the light's on.").strip()
            self.end()
            return "wake", (hello + " I'm up.").strip()
        if re.fullmatch(NIGHT, text) or (late and re.fullmatch(r"(go|get|head)( back)?( home| to (your|the) charger)|", text)):
            self.begin("night", None)
            return "rest", "Good night. I'll stay put until the lights are on or you say good morning."
        m = re.fullmatch(rf"({QUIET})(?P<rest>( .*)?)", text)
        if not m:
            return None
        rest = m["rest"].strip()
        if re.fullmatch(TOMORROW, rest) or rest == "tonight" or rest == "for the night":
            self.begin("night", None)
            return "rest", "Not a word until the lights are on or you say good morning."
        if not rest:
            if re.fullmatch(r"(have a |take a )?rest|stay on (your|the) charger", text):
                pass  # no end given, so an hour like the others
            self.begin("quiet", self.now() + 3600)
            return "rest", "Okay, quiet for an hour. Say good morning, or you can talk, if you want me sooner."
        if re.fullmatch(r"for (a (little )?(bit|while)|now)", rest):
            rest = "for an hour"
        m = re.fullmatch(r"for (?:about |around |the next )?(.+)", rest)
        if m:
            found = extras.length(m[1])
            if not found:
                return None
            seconds = min(found[0], 24 * 3600)
            self.begin("quiet", self.now() + seconds)
            return "rest", f"Okay, quiet for {extras.spoken_length(seconds)}."
        m = re.fullmatch(rf"{TILL} (.+)", rest)
        at = clock(m[2], now) if m else None
        if at is None:
            return None
        self.begin("quiet", at.timestamp())
        return "rest", f"Okay, quiet until {at:%H:%M}."

    def see(self, p25: float, p90: float, here: bool = True) -> bool:
        """How light his camera says it is. True when that has ended the night: dark first, then lit for a while.

        here: whether the owner may be in bed. Out for the evening, the room is dark too, and then he should still say hello when they're back."""
        now = self.now()
        dark = True if p90 < DARK else False if p25 > LIGHT else None  # None: neither one nor the other, like a phone or a lamp next door
        if dark != self.looks_dark:
            self.looks_dark, self.since = dark, now
        if self.kind is None and dark and here and now - self.since >= ASSUME_S and not LATE[1] <= datetime.fromtimestamp(now).hour < LATE[0]:
            since = self.since
            self.begin("night", None)
            self.looks_dark, self.since = True, since
            print("It's late and the light has been off for a while, so it's night.", flush=True)
        if self.kind != "night":
            return False
        if dark and not self.dark_seen and now - self.since >= DARK_FOR_S:
            self.dark_seen = True
            self.save()
        if dark is False and self.dark_seen and (now - self.since >= 10 if self.told else
                                                 now - self.since >= BRIGHT_FOR_S and datetime.fromtimestamp(now).hour >= EARLIEST):
            self.end()
            return True
        return False


if __name__ == "__main__":
    for phrase in ("go home it's late", "it's late, go to your charger", "Good night Jarvis.", "go to sleep", "stay quiet for an hour", "Stay quite for an hour.",
                   "be quiet for 20 minutes", "stay quiet till tomorrow", "stay on your charger until tomorrow", "go home until I wake up", "be quiet until 9:30",
                   "be quiet until half 9", "stay quiet until 7 am", "be quiet", "good morning", "Morning, Jarvis!", "go home", "remind me to go to sleep",
                   "what time should I go to bed", "is it late", "stay there", "be quiet about my present", "why are you so quiet", "I'm going to sleep"):
        said = Rest(None)
        print(f"{phrase!r:42} {said.hear(phrase)}  {said.kind}", flush=True)
