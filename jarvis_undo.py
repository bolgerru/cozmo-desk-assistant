"""Takes back a mistake: "cancel that", "undo that", "no, that's wrong". It undoes what the last thing the owner said changed, as he may have misheard it.

Part of cozmo_listen.py. Timers, reminders of every kind, alarms, notes and lists, by fixed rules. It looks at what is different since just before that sentence: what was added comes off, and what was taken off
goes back, unless its time has gone by. Only the last sentence, and only for two minutes. Anything sent or booked isn't touched: that takes a yes of its own.
"""

import re
import time
from datetime import datetime

from jarvis_day import at
from jarvis_extras import is_timer
from jarvis_when import turned

SAID = re.compile(r"\W*(?:(?:no|oh|wait|sorry|jarvis|actually|oops|hang on)\W+)*(?:(?:please |can you )?(?:cancel(?:led|ed)?|undo|scratch|delete|remove|forget|take back|reverse) (?:that|it|that one|the last one|the last thing)"
                  r"|not that|that's (?:wrong|not right|not what i (?:said|meant|asked(?: for)?))|i didn't (?:say|mean) (?:that|it)|you misheard(?: me| that)?)(?:\W+(?:please|jarvis|sorry|thanks))*\W*", re.IGNORECASE)
GOOD_S = 120


class Undo:
    def __init__(self, timers, alarms, when, repeats, notes, now=time.time):
        self.timers, self.alarms, self.when, self.repeats, self.notes, self.now = timers, alarms, when, repeats, notes, now
        self.was, self.at = None, 0.0

    def look(self) -> dict:
        return {"timers": list(self.timers.waiting), "alarms": list(self.alarms.waiting), "when": self.when.show(), "repeats": [{k: v for k, v in i.items() if k != "last"} for i in self.repeats.items]}

    def mark(self) -> None:
        """Just before he acts on something said."""
        self.was, self.at = self.look(), self.now()
        self.notes.mine = []

    def hear(self, text: str) -> str | None:
        """What to say, or None if it's about something else or the last sentence changed nothing here."""
        if not SAID.fullmatch(text.replace("\u2019", "'")) or self.was is None or self.now() - self.at > GOOD_S:
            return None
        was, is_, now = self.was, self.look(), self.now()
        self.was = None
        new = {k: [i for i in is_[k] if i not in was[k]] for k in ("timers", "alarms", "when", "repeats")}
        gone = {k: [i for i in was[k] if i not in is_[k]] for k in new}
        gone["timers"], gone["alarms"] = [t for t in gone["timers"] if t[0] > now], [t for t in gone["alarms"] if t > now]
        gone["when"] = [i for i in gone["when"] if not i["due"]]  # one whose moment came has been said
        if new["timers"] or gone["timers"]:
            with self.timers.lock:
                self.timers.waiting = sorted([t for t in self.timers.waiting if t not in new["timers"]] + gone["timers"])
                self.timers.save()
        if new["alarms"] or gone["alarms"]:
            with self.alarms.lock:
                self.alarms.waiting = sorted([t for t in self.alarms.waiting if t not in new["alarms"]] + gone["alarms"])
                self.alarms.save()
        if new["when"] or gone["when"]:
            with self.when.lock:
                self.when.change([i for i in self.when.show() if i not in new["when"]] + gone["when"])
        if new["repeats"]:
            self.repeats.drop(lambda i: {k: v for k, v in i.items() if k != "last"} in new["repeats"])
        if gone["repeats"]:
            with self.repeats.lock:
                self.repeats.change(self.repeats.items + [i | {"last": f"{datetime.fromtimestamp(now):%Y-%m-%d}"} for i in gone["repeats"]])  # from tomorrow, so nothing rings twice today
        off, back = ([*(f"the reminder {'' if re.match(r'(about|that) ', w) else 'to '}{w}" if not is_timer(w) else f"the {w or 'timer'}" for _, w in lot["timers"]), *(f"the alarm for {at(datetime.fromtimestamp(t))}" for t in lot["alarms"]),
                      *(f"the reminder {i['link']} {turned(i['what'])}" for i in lot["when"]), *(f"the {'repeating alarm' if i['kind'] == 'alarm' else 'reminder'} {self.repeats.told(i).split(' you ', 1)[1]}" for i in lot["repeats"])] for lot in (new, gone))
        noted = self.notes.take_back()
        said = [f"{', '.join(lot)} {'is' if len(lot) == 1 else 'are'} {word}" for lot, word in ((off, "off"), (back, "back on")) if lot]
        said += ["your list or note is as it was"] if noted else []
        return f"Okay, {', and '.join(said)}.".replace("..", ".") if said else None
