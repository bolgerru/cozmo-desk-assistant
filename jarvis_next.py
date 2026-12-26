"""Quick answers about the owner's own day, without Claude: "what's next?", "what's on today?", "what's on tomorrow?", "what's due this week?",
"when am I free tomorrow?", "how long did I sleep?", "how long was I out?"

Part of cozmo_listen.py. Fixed rules on what the mic heard. The calendar is the one jarvis_calendar.py keeps up every half hour, the deadlines are those jarvis_college.py
last read from Blackboard, and sleep and trips go by the owner's phone (jarvis_home.py), of which only the last is known. When what he has isn't recent, or
says there's nothing, he leaves the question to Claude, who looks it up: "nothing" must never be a guess.
Run it alone to try the phrases on a made-up day:  .venv\\Scripts\\python.exe jarvis_next.py
"""

import re
import time
from datetime import datetime, timedelta

import jarvis_day
import jarvis_home
from jarvis_alarms import heard_time, tidy as clock_tidy
from jarvis_calendar import Coming
from jarvis_extras import spoken_length
from jarvis_rest import tidy

DUE_S = 7 * 3600  # Blackboard's answer is good for this long. It is checked at 7, 13 and 19 (jarvis_college.py)
ON = r"(happening|on|in (my|the) (calendar|diary|schedule)|planned|scheduled)"
NEXT = (r"(what's|what is|what do i have|what have i( got)?|do i have anything|anything) (up |on |coming up |coming )?next( (in|on) (my|the) (calendar|diary|schedule))?( today)?"
        r"|when('s| is) my next (thing|event|appointment|meeting)|what's my next (thing|event|appointment|meeting)|what('s| is) coming up")
TODAY = rf"(what's|what is|what have i( got)?|what do i have|is there anything|do i have anything|anything) ({ON} )?(for )?(?P<day>today|tomorrow|this (morning|afternoon|evening)|tonight)( {ON})?" \
        r"|what does (my |the )?(?P<day2>today|tomorrow|day) look like|how('s| is) my (?P<day3>day|tomorrow) looking" \
        r"|(what's|what is|how's|how is) my (?P<day4>day)( look| looking)?( like)?( (?P<day5>today|tomorrow))?"
COUNT = r"how many (deadlines|assignments|things)( do i have| have i got| are)?( left| coming up| due)*( this week| (?P<span>next week))?"
LATE = r"(is|do i have|have i( got)?|is there) (anything|any (assignments?|deadlines?|work)) (overdue|late|past due)|what('s| is) (overdue|late|past due)|am i (late|behind) (with|on) (anything|any (assignments|deadlines))|have i missed (a|any) deadlines?|(is )?anything over ?(to you|do|due)"  # how he hears "overdue"
DUE = r"(what's|what is|what have i( got)?|what do i have|is there anything|do i have anything|anything) due( (?P<span>today|tomorrow|this week|next week|soon|next))?( in college| on blackboard)?" \
      r"|(what|which) (deadlines|assignments)( do i have| have i got| are (due|coming up|there))?( (coming up|due))?( (?P<span2>today|tomorrow|this week|next week|soon))?" \
      r"|(what's|what is|when's|when is) (my |the )?next (deadline|assignment)"
SLEPT = r"how (long|much|many hours|many hours sleep|much sleep) (did i (sleep|get)|have i (slept|been asleep))( for)?( last night)?|how much sleep did i get( last night)?|how (did|well did) i sleep"
GOT_UP = r"(when|what time|at what time) did i (get up|wake up|wake|get out of bed)( today| this morning)?"
WILL = r"how (much|long|many hours|many hours'|many hours of) (sleep )?(will|would|can|could|do) i (get|have|sleep)( (sleep|in bed))?( for)?( tonight| if i (go to (bed|sleep)|sleep|went to (bed|sleep)) now| before (my|the) alarm)?|how long (have i got |do i have |is it )?(until|till|before) (my alarm|i have to (get|be) up)"
OUT = r"how long (was i|have i been|were we) (out|gone|away)( for)?|(when|what time) did i (get|come) (back|home|in)( today| tonight| this evening)?"


STARTS = r"(when|what time) (do|will|does) (i|my day) (start|begin)( (?P<day>today|tomorrow))?|(when's|when is|what's|what is) my first (thing|event|lecture|class|appointment)( (?P<day2>today|tomorrow))?"
ENDS = r"(when|what time) (do|will|am|does) (i|my day) (finish|finished|end|done|be done|be finished)( (?P<day>today|tomorrow))?|(when's|when is|what's|what is) my last (thing|event|lecture|class|appointment)( (?P<day2>today|tomorrow))?"
HOW_LONG = r"how (long|many (hours|minutes))( is it| is there| are there| have i( got)?| do i have)?( left)? (until|till|til|before|to) (?P<what>.+)"
WHEN_IS = r"(when|what time)('s| is| does) (?P<what>(my|the) .+?)( on| start| starting)?( (?P<day>today|tomorrow))?"
PARTS = {"morning": (8, 12), "afternoon": (12, 18), "evening": (18, 23), "": (8, 23)}  # the hours that count as his day
FREE_AT = r"(am i|will i be|are we) (free|busy|doing anything)( (?P<day>today|tomorrow|now|right now|tonight))?( (at|around|about|by|for) (?P<at>.+?))?( (?P<day2>today|tomorrow|tonight|this evening|this afternoon))?|(have i|do i have) (got )?(anything|something)( on)? (?P<day3>today |tomorrow )?at (?P<at2>.+?)( (?P<day4>today|tomorrow|tonight))?"
FREE = r"(when|what time|what times) (am i|will i be) (next )?free( (?P<day>today|tomorrow|tonight|(this|tomorrow) (morning|afternoon|evening)))?|(am i|will i be) free (?P<day2>(this|tomorrow) (morning|afternoon|evening)|tonight|today|tomorrow)"


def taken(events: Coming, first: datetime, last: datetime) -> list[tuple[datetime, datetime, str]]:
    """What the calendar has between two times, soonest first."""
    got = [(datetime.fromtimestamp(a), datetime.fromtimestamp(b), t) for a, b, t in events.recent.values() if a < last.timestamp() and b > first.timestamp()]
    return sorted(got)


def free_when(events: Coming, day: str, now: datetime) -> str | None:
    """The gaps of an hour or more. With nothing in the calendar for that time he leaves it to Claude, as an invite the owner hasn't answered isn't known here."""
    date = (now + timedelta(days="tomorrow" in day)).replace(minute=0, second=0, microsecond=0)
    begin, end = PARTS["evening" if day == "tonight" else day.split()[-1] if day.split()[-1:] and day.split()[-1] in PARTS else ""]
    first, last = date.replace(hour=begin), date.replace(hour=end)
    at, gaps = first if "tomorrow" in day else max(first, now), []
    busy = taken(events, at, last)
    if at >= last or not busy:
        return None
    for a, b, _ in busy + [(last, last, "")]:
        if (a - at).total_seconds() >= 3600:
            gaps.append(("until" if at == now else "before" if at == first else "", at, a))
        at = max(at, b)
    whole = [t for d, t in events.whole if d == date.date()]
    names = jarvis_day.listed([f"{t} from {jarvis_day.at(a)} to {jarvis_day.at(b)}" for a, b, t in busy])
    said = [f"after {jarvis_day.at(a)}" if b == last else f"{how} {jarvis_day.at(b)}" if how else f"from {jarvis_day.at(a)} to {jarvis_day.at(b)}" for how, a, b in gaps]
    return stop(f"By what you've accepted, you're free {jarvis_day.listed(said)}" if said else "No gap of an hour or more") + " " + stop(f"You have {names}") + (" " + stop(f"All day: {jarvis_day.listed(whole)}") if whole else "")


def free_at(events: Coming, at: str, day: str, now: datetime) -> str | None:
    """What is on at that time. If nothing is, Claude looks."""
    if at:
        got = heard_time(f"at {at} {day}", now)
        if not got or not day and got[0].date() != now.date():
            return None  # past already, or he can't tell which is meant
        when = got[0]
    else:
        when = now
    on = taken(events, when, when + timedelta(minutes=1))
    return stop(f"You have {on[0][2]} from {jarvis_day.at(on[0][0])} to {jarvis_day.at(on[0][1])}") if on else None


WORK = r"what (should|do|can|could|will) i (need to |have to )?(work on|study|do|focus on|start with|revise)( (next|now|first|today|tonight|this (morning|afternoon|evening)))*( for college)?|what('s| is) (the )?most (urgent|important)( thing)?( (now|today|to do))?|where (should|do) i start"


def to_work_on(events: Coming | None, now: datetime) -> str | None:
    """What is due soonest, what is late, and how long is free for it. By dates alone: he doesn't judge what matters more."""
    rows = jarvis_day.due_rows(now, 60, fresh=DUE_S)
    if not rows:
        return None
    named = lambda when, title, timed: f"{title}, " + ("today" if when.date() == now.date() else "tomorrow" if (when.date() - now.date()).days == 1 else f"on {when:%A}" if (when.date() - now.date()).days < 7
                                                      else f"on the {when.day}{jarvis_ordinal(when.day)} of {when:%B}") + (f" at {jarvis_day.at(when)}" if timed and (when.date() - now.date()).days < 2 else "")
    late = jarvis_day.late_titles(now)
    parts = [stop(f"Late already: {jarvis_day.listed(late)}")] if late else []
    parts.append(stop(f"Soonest is {named(*rows[0])}") + (" " + stop(f"After that, {named(*rows[1])}") if len(rows) > 1 else ""))
    left = None
    if events is not None and events.fresh() and (ahead := [(w, t) for w, t, _ in events.events if 0 < w - now.timestamp() < 6 * 3600]):
        left = ahead[0][0] - now.timestamp()
        parts.append(stop(f"You have {short(left)} until {ahead[0][1]}"))
    minutes = 50 if left is None else min(50, int(left / 60 - 10) // 5 * 5)
    if minutes >= 20:
        parts.append(f"Say, help me focus for {minutes} minutes, to start.")
    return " ".join(parts)


def short(seconds: float) -> str:
    """To five minutes, once it's over a quarter of an hour."""
    minutes = seconds / 60
    return spoken_length(60 * (max(1, round(minutes)) if minutes < 15 else 5 * round(minutes / 5)))


def stop(words: str) -> str:
    return words if words.endswith(".") else words + "."


def upcoming(events: Coming, now: datetime) -> str | None:
    left = [(datetime.fromtimestamp(w), title) for w, title, _ in events.events if w > now.timestamp()]
    if not left:
        return None
    when, title = left[0]
    away = (when - now).total_seconds()
    day = "" if when.date() == now.date() else " tomorrow"
    going = [t for a, b, t in events.recent.values() if a <= now.timestamp() < b]
    return (f"You're in {going[0]} now, by the calendar. Then " if going else "") + stop(f"{title} at {jarvis_day.at(when)}{day}" + (f", in {short(away)}" if away < 12 * 3600 else ""))


def named(events: Coming | None, what: str, now: datetime, day: str | None = None) -> tuple[datetime, str] | None:
    """The next thing in the calendar with all of these words in its name. Only today's and tomorrow's are known here, so finding none proves nothing."""
    if events is None or not events.fresh():
        return None
    asked = [w for w in re.findall(r"[a-z]+", re.sub(r"\b(my|the|next|first|a|an)\b", " ", what)) if w not in ("event", "thing", "appointment")]
    if not asked and not re.search(r"\b(event|thing|appointment)\b", what):
        return None
    on = now.date() + timedelta(days=day == "tomorrow") if day else None
    return next(((datetime.fromtimestamp(w), title) for w, title, _ in events.events if w > now.timestamp() and on in (None, datetime.fromtimestamp(w).date()) and all(a in re.findall(r"[a-z]+", title.lower()) for a in asked)), None)


def how_long(events: Coming | None, what: str, now: datetime) -> str | None:
    """"How long until six", or until something in the calendar."""
    what = re.sub(r"^at ", "", what)
    got = heard_time(f"at {what}", now)
    if got and got[1].removeprefix("at ") == clock_tidy(what):
        return stop(short((got[0] - now).total_seconds()).capitalize())
    if found := named(events, what, now):
        return f"{short((found[0] - now).total_seconds())}. ".capitalize() + starts(found, now)
    return None


def starts(found: tuple[datetime, str], now: datetime) -> str:
    return stop(f"{found[1]} is at {jarvis_day.at(found[0])}{'' if found[0].date() == now.date() else ' tomorrow'}")


def on_day(events: Coming, day: str, now: datetime) -> str | None:
    tomorrow = day == "tomorrow"
    date = now.date() + timedelta(days=tomorrow)
    left = [(datetime.fromtimestamp(w), title) for w, title, _ in events.events if w > now.timestamp() and datetime.fromtimestamp(w).date() == date]
    first, last = {"this morning": (0, 12), "this afternoon": (12, 18), "this evening": (17, 24), "tonight": (17, 24)}.get(day, (0, 24))
    left = [(when, title) for when, title in left if first <= when.hour < last]
    whole = [title for d, title in events.whole if d == date] if (first, last) == (0, 24) else []
    if not left and not whole:
        return None
    parts = [f"All day: {jarvis_day.listed(whole)}."] if whole else []
    if left:
        parts.append(stop(f"{'Tomorrow' if tomorrow else 'Still to come'}: " + jarvis_day.listed([f"{title} at {jarvis_day.at(when)}" for when, title in left])))
    return " ".join(parts)


def edge_of_day(events: Coming, last: bool, day: str | None, kind: str, now: datetime) -> str | None:
    """"What time do I start tomorrow?", "when am I finished today?", by the first or last thing in the calendar. None if nothing is, as he can't be sure of that."""
    if not day:
        day = "today" if last and now.hour < 20 else "tomorrow" if now.hour >= 12 else "today"
    begin = (now + timedelta(days=day == "tomorrow")).replace(hour=5, minute=0, second=0, microsecond=0)
    busy = [b for b in taken(events, begin, begin + timedelta(hours=19)) if kind not in ("lecture", "class") or kind in b[2].lower()]
    if not busy or not last and busy[0][0] < now:
        return None
    a, b, title = max(busy, key=lambda x: x[1]) if last else busy[0]
    return stop(f"{day.capitalize()} {'ends' if last else 'starts'} with {title}, {f'which finishes at {jarvis_day.at(b)}' if last else f'at {jarvis_day.at(a)}'}")


def due(span: str, now: datetime) -> str | None:
    rows = jarvis_day.due_rows(now, 60, fresh=DUE_S)
    if not rows:
        return None
    named = lambda when, title: f"{title} " + ("today" if when.date() == now.date() else "tomorrow" if (when.date() - now.date()).days == 1 else f"on {when:%A}" if (when.date() - now.date()).days < 7
                                               else f"on the {when.day}{jarvis_ordinal(when.day)} of {when:%B}")
    if span == "next":
        return named(*rows[0][:2])[:1].upper() + named(*rows[0][:2])[1:] + "."
    days = {"today": 0, "tomorrow": 1, "next week": 13 - now.weekday(), "this week": 6 - now.weekday()}.get(span, 7)
    first = {"tomorrow": 1, "next week": 7 - now.weekday()}.get(span, 0)
    those = [r for r in rows if first <= (r[0].date() - now.date()).days <= days]
    if those:
        return f"{len(those)} thing{'' if len(those) == 1 else 's'} due: {jarvis_day.listed([named(*r[:2]) for r in those])}."
    return f"Nothing {span or 'in the next week'}. The next is {named(*rows[0][:2])}."


def count(now: datetime, week) -> str | None:
    rows = jarvis_day.due_rows(now, 60, fresh=DUE_S)
    if not rows:
        return None
    if week:
        return due(week[0], now)
    title = due("next", now)
    return f"{len(rows)} in the next two months. " + (f"The next is {title}" if len(rows) > 1 else f"It's {title}")


def overdue(now: datetime) -> str | None:
    """What is late, or that nothing is, but only when Blackboard was read lately."""
    if late := jarvis_day.late_titles(now):
        return stop(f"Late from the last week: {jarvis_day.listed(late)}")
    return None if jarvis_day.due_rows(now, 60, fresh=DUE_S) is None else "Nothing from the last week, by Blackboard."


def jarvis_ordinal(n: int) -> str:
    return "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def sleep(power: dict | None, now: datetime) -> str | None:
    """Only the last night, and only if the phone was on its charger for a proper sleep. It says so, as a phone isn't a person."""
    if jarvis_home.charging(now.timestamp()) and now.timestamp() - power["at"] > 3600:
        return stop(f"I can't tell yet. I go by your phone, and it has been on its charger since {jarvis_day.at(datetime.fromtimestamp(power['at']))}")
    if not power or power["plugged"] or power["charged"] < jarvis_home.SLEPT_S or now.timestamp() - power["at"] > 20 * 3600:
        return None
    down, up = (datetime.fromtimestamp(t) for t in (power["at"] - power["charged"], power["at"]))
    return stop(f"About {short(power['charged'])}, going by your phone: on its charger from {jarvis_day.at(down)} to {jarvis_day.at(up)}")


def will_sleep(events: Coming | None, alarms: list, now: datetime) -> str | None:
    """From now until the alarm, or else the first thing in the morning."""
    first = min((w for w in alarms if 0 < w - now.timestamp() < 16 * 3600), default=None)
    if first:
        return stop(f"{short(first - now.timestamp())[:1].upper()}{short(first - now.timestamp())[1:]} until your alarm at {jarvis_day.at(datetime.fromtimestamp(first))}")
    start = jarvis_day.starts(events, now)
    if not start or start.hour >= jarvis_day.EARLY_H:
        return "You have no alarm set here."  # only asked about the alarm, or at night
    title = next(t for w, t, _ in events.events if w == start.timestamp())
    return f"You have no alarm set here. {title} is at {jarvis_day.at(start)}, {short((start - now).total_seconds())} from now."


def hear(heard: str, events: Coming | None = None, home=None, now: datetime | None = None, alarms: list = ()) -> str | None:
    """What to say at once, or None if it's one for Claude."""
    now, text = now or datetime.now(), tidy(heard)[0]
    if re.fullmatch(SLEPT, text):
        return sleep(jarvis_home.kept_power(), now)
    if re.fullmatch(WILL, text) and ("tonight" in text or "now" in text or "alarm" in text or "up" in text or not 6 <= now.hour < 20):
        return will_sleep(events, alarms, now)
    if re.fullmatch(GOT_UP, text):
        power = jarvis_home.kept_power()
        return stop(f"Your phone came off its charger at {jarvis_day.at(datetime.fromtimestamp(power['at']))}") if power and jarvis_home.up(now.timestamp()) else None
    if re.fullmatch(OUT, text):
        trip = getattr(home, "trip", None)
        if not trip or now.timestamp() - trip[1] > 12 * 3600:
            return None
        return stop(f"About {short(trip[1] - trip[0])}, going by your phone. You were back at {jarvis_day.at(datetime.fromtimestamp(trip[1]))}")
    if m := re.fullmatch(DUE, text):
        return due("next" if "next deadline" in text or "next assignment" in text else m["span"] or m["span2"] or "", now)
    if (m := re.fullmatch(COUNT, text)) and ("things" not in text or "due" in text):
        return count(now, re.search(r"\b(this|next) week\b", text))
    if re.fullmatch(LATE, text):
        return overdue(now)
    if re.fullmatch(WORK, text) and (re.search(r"work on|study|focus|revise|college|urgent|start", text)):
        return to_work_on(events, now)
    if m := re.fullmatch(HOW_LONG, text):
        return how_long(events, m["what"], now)
    if (m := re.fullmatch(WHEN_IS, text)) and (found := named(events, m["what"], now, m["day"])):
        return starts(found, now)
    if events is None or not events.fresh():
        return None
    if m := re.fullmatch(FREE, text):
        return free_when(events, m["day"] or m["day2"] or "today", now)
    if m := re.fullmatch(FREE_AT, text):
        return free_at(events, m["at"] or m["at2"] or "", " ".join(d for d in (m["day"], m["day2"], m["day3"], m["day4"]) if d), now)
    if (first := re.fullmatch(STARTS, text)) or (last := re.fullmatch(ENDS, text)):
        m = first or last
        kind = re.search(r"\b(lecture|class)\b", text)
        return edge_of_day(events, not first, m["day"] or m["day2"], kind[1] if kind else "", now)
    if re.fullmatch(NEXT, text):
        return upcoming(events, now)
    if m := re.fullmatch(TODAY, text):
        day = m["day"] or m["day2"] or m["day3"] or m["day5"] or m["day4"]
        return on_day(events, "today" if day == "day" else day, now)
    return None


if __name__ == "__main__":
    today = datetime.now().replace(hour=9, minute=10, second=0, microsecond=0)
    stamp = lambda day, h, m=0: (today + timedelta(days=day)).replace(hour=h, minute=m).timestamp()
    made_up = Coming(None)
    made_up.events = [(stamp(0, 11), "Statistics lecture", "a"), (stamp(0, 19, 30), "Dinner with Aoife", "b"), (stamp(1, 10), "Dentist", "c")]
    made_up.recent = {k: (w, w + 5400, t) for w, t, k in made_up.events}
    made_up.whole, made_up.read = [((today + timedelta(days=1)).date(), "Bank holiday")], time.time()
    class Phone:
        trip = stamp(0, 7), stamp(0, 8, 42)
    jarvis_day.due_rows = lambda now, days, path=None, fresh=0: [(today + timedelta(days=d, hours=8), title, True) for d, title in ((1, "Lab report"), (4, "Essay"), (17, "Project"))]
    jarvis_home.kept_power = lambda: {"plugged": False, "at": stamp(0, 8, 3), "charged": 7.4 * 3600}
    jarvis_home.up = lambda now=None: True
    for phrase in ("What's next?", "What's on today?", "what's on tomorrow", "What do I have on this evening?", "do I have anything tomorrow", "what's happening tonight", "What's coming up?", "how's my day looking",
                   "when am I free today?", "when am I free tomorrow", "am I free this evening", "am I free at 8", "am I free at half ten tomorrow", "do I have anything on at 11", "am I free at three", "am I free tomorrow afternoon", "am I free on Friday", "when is the pool free",
                   "what should I work on?", "what should I study next", "what's most urgent", "what should I do today", "what should I work on the car with",
                   "What's due this week?", "what's due", "Do I have anything due tomorrow?", "what deadlines do I have", "when's my next deadline", "what assignments are due next week", "what's due today",
                   "How long did I sleep?", "how much sleep did I get last night", "when did I get up", "how long was I out", "when did I get home",
                   "what's next on the telly", "what's on television tonight", "what's on at the cinema tomorrow", "what's due to happen in the news", "how long did the dog sleep", "what's on my shopping list", "what's on",
                   "How long until 6 o'clock?", "how long till half past five", "how many hours until midnight", "how long until my next lecture", "how long do I have until the dentist", "when's my next lecture", "what time is dinner with Sam",
                   "what time is my dentist tomorrow", "how long until my exam", "how long until I have to leave", "when's my next thing", "how long to boil an egg", "how long until the end of term", "what time do I start tomorrow", "when do I finish today", "when's my first lecture tomorrow", "when's my first lecture today", "what's my last thing today", "when is the match on"):
        print(f"{phrase!r:44} {hear(phrase, made_up, Phone, today)}")
