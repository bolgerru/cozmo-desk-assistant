"""Reminders and timers set in the app, which come to the owner's phone as an alert (owner asked). Part of jarvis_app.py.

"Remind me at six to ring the bank", "set a timer for ten minutes", "cancel the reminder about the bank", by the same fixed rules as the ones he is told aloud (jarvis_extras.py). Those stay his
and he says them himself. These are for wherever the owner is, so he isn't told of them. Kept in phone_reminders_state.json (private, local only).
"""

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from jarvis_extras import Timers
from jarvis_notes import SECRET, words

SAVED = Path(__file__).resolve().with_name("phone_reminders_state.json")
MOST, MOST_CHARS = 50, 200
LATE_S = 12 * 3600  # one that no phone would take in this time is dropped
AGAIN_S = 60  # between tries


class Reminders:
    def __init__(self, path: Path = SAVED, now=time.time):
        self.path, self.now, self.lock, self.tried = path, now, threading.RLock(), 0.0
        self.items: list[tuple[float, str]] = []
        try:
            self.items = sorted((float(at), str(what)) for at, what in json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            pass

    def change(self, items: list) -> None:
        self.items = sorted(items)
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        new.replace(self.path)

    def show(self) -> list[dict]:
        with self.lock:
            return [{"at": at, "what": what} for at, what in self.items]

    def put(self, at: float, what: str) -> None:
        """Raises ValueError if it can't be kept."""
        what = " ".join(what.split())[:MOST_CHARS]
        if SECRET.search(what) and re.search(r"\d", what):
            raise ValueError("I don't keep codes or passwords.")
        if at < self.now() - 60 or at > self.now() + 400 * 86400:
            raise ValueError("That time has passed, or is over a year away.")
        with self.lock:
            if len(self.items) >= MOST:
                raise ValueError("There are 50 reminders already. Take one off first.")
            self.change(self.items + [(at, what)])

    def drop(self, at: float, what: str) -> None:
        with self.lock:
            self.change([i for i in self.items if not (abs(i[0] - at) < 0.01 and i[1] == what)])

    def hear(self, text: str, reaches: bool = True) -> str | None:
        """What to answer, if this was about one of these. reaches: whether alerts are on, as they come no other way."""
        if re.search(r"\bwake me\b", text, re.IGNORECASE):
            return "An alert is too quiet to wake you. Set an alarm in your phone's Clock, or ask me for one out loud."
        with self.lock:
            if found := re.search(r"\b(?:cancel|stop|clear|delete|remove)\b.*?\b(?:timers?|reminders?)\b(.*)", text, re.IGNORECASE):
                if not self.items:
                    return "You have no reminders set in the app."
                about = [i for i in self.items if words(i[1]) & words(found[1])]
                if not about and len(self.items) > 1 and not re.search(r"\b(all|every|both|timers|reminders)\b", text, re.IGNORECASE):
                    return "You have more than one. Say which, or take it off on the Today page."
                self.change([i for i in self.items if about and i not in about])
                return "Cancelled."
            rules = Timers(None)  # the same rules on a copy, so none of his own are touched
            rules.waiting = list(self.items)
            said = rules.hear(text)
            new = [i for i in rules.waiting if i not in self.items]
            if said is None or not new:
                return said
            if SECRET.search(new[0][1]) and re.search(r"\d", new[0][1]):
                return "Better not. I don't keep codes or passwords."
            if len(self.items) >= MOST:
                return "There are 50 reminders already. Take one off first."
            self.change(rules.waiting)
            return said + (" It comes to your phone." if reaches else " But alerts are off, so it can't reach your phone yet. Turn them on under Robot.")

    def step(self, send) -> None:
        """Called every second. send(title, words, page) says how many phones took it."""
        now = self.now()
        with self.lock:
            due = [i for i in self.items if i[0] <= now]
        if not due or now - self.tried < AGAIN_S and due[-1][0] <= self.tried:
            return
        self.tried = now
        for at, what in due:
            late = f" This was for {datetime.fromtimestamp(at):%H:%M}." if now - at > 300 else ""
            if now - at > LATE_S or send(what[:1].upper() + what[1:] if what else "Time's up", ("Reminder." if what else "Your timer has finished.") + late, "today"):
                self.drop(at, what)
