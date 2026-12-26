"""Reminders for a moment instead of a time: "remind me to put the washing on when I get home", "when I go out, remind me to get milk",
"remind me in the morning to ring the bank", "remind me before bed to lock the door" (for the owner's wish that knowing when they are about and
when they get up should be of more use).

Part of cozmo_listen.py, cozmo_alive.py and jarvis_app.py. Fixed rules on the owner's own words, no Claude. Kept in when_state.json (private, local only), which his
program and the phone app both read. He says them aloud, apart from "when I go out": by the time he notices, they have left, so that one goes to their phone.
What tells him: jarvis_home.py for coming and going (their phone's Bluetooth) and getting up (it comes off its charger), "good night" for bed.

Try:  .venv\\Scripts\\python.exe jarvis_when.py "remind me to hang up the washing when I get home"      (nothing is saved)
"""

import json
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from jarvis_alarms import heard_time
from jarvis_extras import is_timer
from jarvis_notes import MAX_CHARS, POLITE, SECRET, words

SAVED = Path(__file__).resolve().with_name("when_state.json")
MOST = 30
AS_SOON = r"(?:when(?:ever)?|once|as soon as|after|(?:the )?next time|the (?:minute|moment|second))"
LATER = r"(?: (?:home|in|again|later|tonight|today|tomorrow|this (?:morning|afternoon|evening)|from [a-z' ]{2,25}?|to (?:my|the) (?:room|desk|flat|house)|(?:in )?through the door))*"
MOMENTS = {
    "back": rf"{AS_SOON} (?:i|we)(?:'m|'ve| am|'re)?(?: next)?(?: (?:get|got|come|am|arrive|walk))? ?(?:back|home|in)(?: home| in)?{LATER}",
    "out": r"(?:when(?:ever)?|once|as soon as|before|as|(?:the )?next time) i(?:'m| am)?(?: next)? (?:leave|leaving|(?:go|going|head|heading) (?:out|off)|set off|out)(?: the (?:house|room|flat))?"
           r"(?: (?:again|later|tonight|today|tomorrow|this (?:morning|afternoon|evening)|(?:in|out) the door))*",
    "up": rf"(?:{AS_SOON} i(?:'m| am)?(?: next)? (?:wake|waking|get|getting|up|awake)(?: up)?(?: (?:tomorrow|in the morning))*|(?:tomorrow |first thing )?in the morning|tomorrow morning|first thing(?: tomorrow)?)",
    "bed": r"(?:(?:when(?:ever)?|before|as) i(?:'m| am)?(?: (?:go|going|head|heading|off|get))*(?: to| into)? (?:bed|sleep)|before (?:bed|bedtime|sleep)|at bedtime|when i say good ?night|last thing (?:tonight|at night))(?: tonight)?",
}
SAID = {"back": "when you're back", "out": "when you've gone out", "up": "when you're up", "bed": "at bedtime"}
LINK = r"(?P<link>to|that|about|of)"
ASK = POLITE + r"(?:remind me|give me a reminder)"
# What it is for comes last ("remind me when I get home to ..."), or the moment does
SHAPES = [(kind, re.compile(shape, re.IGNORECASE)) for kind, moment in MOMENTS.items() for shape in (
    rf"{ASK},? (?P<moment>{moment}),? {LINK} (?P<what>.+)",
    POLITE + rf"(?P<moment>{moment}),? (?:(?:please|can you|could you|will you) )*remind me {LINK} (?P<what>.+)",
    rf"{ASK} {LINK} (?P<what>.+?),? (?P<moment>{moment})")]
A_TIME = re.compile(r"\b(?:at|by|for|from|around|about) (?:half |quarter |a quarter )?[\w:. ]{1,14}$", re.IGNORECASE)  # "ring the bank at nine", in the morning: that's a time
LIST = re.compile(POLITE + r"(?:what|which|any|list|read(?: me)?|tell me|do i have|have i(?: got)?|show me)\b[^.?!]*\breminders?\b[^.?!]*\W*$", re.IGNORECASE)
DROP = re.compile(POLITE + r"(?:cancel|forget|delete|remove|drop)(?: (?:the|my|that))? reminder (?:to|about|for|that)?\s*(.+)", re.IGNORECASE)


def turned(text: str) -> str:
    """"My bike" to "your bike", to say back to them. The same as the timers do."""
    return re.sub(r"\bmy\b", "your", re.sub(r"\bi'm\b", "you're", text, flags=re.IGNORECASE), flags=re.IGNORECASE)


def understood(text: str) -> tuple[str, str, str] | None:
    """(which moment, "to", what), or None if it's about anything else, a time of day included: that is for the timers or the calendar."""
    text = " ".join(text.replace("\u2019", "'").split()).rstrip(" .!?")
    for kind, shape in SHAPES:
        found = shape.fullmatch(text)
        if not found:
            continue
        what = re.sub(r"\W*\bplease\W*$", "", found["what"], flags=re.IGNORECASE).strip(" ,.")
        if not words(what) or kind == "up" and found.start("what") < found.start("moment") and (m := A_TIME.search(what)) and heard_time(re.sub(r"^\w+", "at", m[0]), datetime.now()):  # not "for half an hour", nor "for the weekend"
            return None
        if found["link"].lower() == "to" and what[0].isupper() and not re.match(r"I\b", what):  # "when I get back to Galway to ..." is another place
            return None
        return kind, "about" if found["link"].lower() == "of" else found["link"].lower(), what[:MAX_CHARS]
    return None


def aloud(items: list[dict]) -> str:
    """The reminders that are due, as one sentence."""
    if not items:
        return ""
    parts = [f"{i['link']} {turned(i['what'])}" for i in items]
    return "You asked me to remind you " + (parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]) + "."


class When:
    def __init__(self, path: Path | None = SAVED, now=time.time):
        self.path, self.now, self.lock = path, now, threading.RLock()
        self.items: list[dict] = []  # {"kind", "link", "what", "at": when it was asked, "due": when its moment came, or 0}
        self.read_at = None
        self.fresh()

    def fresh(self) -> None:
        """Read the file again if the other program has changed it."""
        try:
            stamp = self.path.stat().st_mtime_ns if self.path else None
        except OSError:
            return
        if stamp == self.read_at:
            return
        self.read_at = stamp
        try:
            self.items = [{"kind": i["kind"], "link": str(i["link"]), "what": str(i["what"]), "at": float(i["at"]), "due": float(i["due"])}
                          for i in json.loads(self.path.read_text(encoding="utf-8")) if i["kind"] in MOMENTS]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def change(self, items: list[dict]) -> None:
        self.items = items
        if self.path:
            fresh = self.path.with_suffix(".new")
            fresh.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            fresh.replace(self.path)
            self.read_at = self.path.stat().st_mtime_ns

    def show(self) -> list[dict]:
        with self.lock:
            self.fresh()
            return [dict(i) for i in self.items]

    def hear(self, text: str, phone: bool = True) -> str | None:
        """What to answer, if this was one of these. phone: whether alerts reach the owner's phone, which "when I go out" needs."""
        with self.lock:
            self.fresh()
            if got := understood(text):
                kind, link, what = got
                if SECRET.search(what) and re.search(r"\d", what):
                    return "Better not. I don't keep codes or passwords."
                if len(self.items) >= MOST:
                    return "I have too many of those already. Cancel one first."
                self.change(self.items + [{"kind": kind, "link": link, "what": what, "at": self.now(), "due": 0.0}])
                if kind == "out":
                    return f"Okay. I only notice a minute or two after you've gone, so it comes to your phone: {turned(what)}." if phone else \
                        "Okay, but I can't reach your phone now: its alerts are off, or the app isn't running on the PC. Tell me when you're heading out and I'll say it then."
                return f"Okay. I'll remind you {link} {turned(what)} {SAID[kind]}."
            if found := DROP.match(text.replace("\u2019", "'")):
                return self.drop_named(found[1])
        return None

    def drop_named(self, what: str) -> str | None:
        best = max(self.items, key=lambda i: len(words(i["what"]) & words(what)), default=None)
        if best is None or not words(best["what"]) & words(what):
            return None  # one of the timers, perhaps
        self.change([i for i in self.items if i is not best])
        return f"Okay, I won't remind you {best['link']} {turned(best['what'])}."

    def drop(self, at: float) -> None:
        """For the phone app: the one asked for at that time."""
        with self.lock:
            self.fresh()
            self.change([i for i in self.items if abs(i["at"] - at) > 0.001])

    def arm(self, kind: str, since: float | None = None) -> bool:
        """Its moment has come. since: when that was. Those asked for after it wait for the next time."""
        with self.lock:
            self.fresh()
            now = self.now()
            due = [i for i in self.items if i["kind"] == kind and not i["due"] and i["at"] < (now if since is None else since)]
            if due:
                self.change([{**i, "due": now} if i in due else i for i in self.items])
            return bool(due)

    def due(self, kind: str) -> list[dict]:
        """Those whose moment has come and that haven't been said."""
        return [i for i in self.show() if i["kind"] == kind and i["due"]]

    def said(self, items: list[dict]) -> None:
        with self.lock:
            self.fresh()
            gone = {i["at"] for i in items}
            if any(i["at"] in gone for i in self.items):
                self.change([i for i in self.items if i["at"] not in gone])

    def listed(self, text: str, timers: list, again: list = ()) -> str | None:
        """"What reminders do I have?": these and the ones at a time. timers: (when, what) from jarvis_extras.Timers. again: those that repeat, in words, from jarvis_repeat.py."""
        if not LIST.match(text.replace("\u2019", "'")):
            return None
        parts = [f"at {time.strftime('%H:%M', time.localtime(when))}, {what}" for when, what in timers if not is_timer(what)] + \
                [f"{SAID[i['kind']]}, {turned(i['what'])}" for i in self.show()] + list(again)
        if not parts:
            return "No reminders, apart from what's in your calendar."
        return f"{len(parts)} reminder{'' if len(parts) == 1 else 's'}. " + ". ".join(p[0].upper() + p[1:] for p in parts[:6]) + "." + (f" And {len(parts) - 6} more." if len(parts) > 6 else "")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(When(None).hear(" ".join(sys.argv[1:])) or "Nothing here for that.")
        raise SystemExit
    for phrase in ("Remind me to hang up the washing when I get home.", "When I get back, remind me to ring the bank", "remind me when I'm back to charge my watch", "Jarvis, can you remind me when I get in to feed the cat?",
                   "Remind me to buy milk when I go out", "Before I leave, remind me to take my keys", "remind me to post the letter next time I'm out", "Remind me in the morning to ring the dentist",
                   "remind me to check my email when I wake up", "remind me tomorrow morning about the parcel", "Remind me to lock the door before bed", "remind me before I go to bed to take my tablets",
                   "remind me that the oven is on when I come back from the shops", "remind me when I get home from training to stretch",
                   # and these are for something else
                   "remind me to ring the bank at nine in the morning", "remind me at 9 in the morning to ring the bank", "remind me tomorrow morning at 9 to ring the bank", "remind me in 10 minutes to check the oven",
                   "when I get home I'll have dinner", "when do I get home", "remind me when my exam is", "remind me when I get back to Galway to ring Tom", "remind me what's on in the morning", "when I'm in the shop remind me to get milk",
                   "what time do I get up in the morning", "remind me about the meeting", "wake me up in the morning"):
        print(f"{phrase!r:76} {understood(phrase)}")
