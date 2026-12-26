"""Things the voice helper does without giving Claude any tool: spoken timers, and fixed read-only status checks.

The checks are the ones in owner.json. Which check runs is
decided here from his spoken words, never by Claude, and only the check's own numbers are passed on.

Try:  .venv\\Scripts\\python.exe jarvis_extras.py "will it rain tomorrow"
"""

import json
import math
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from owner import CHECKS, CITY, COLLEGE, LATITUDE, LONGITUDE, NAME, TIMEZONE, results

PLACED = results()  # looks up how the owner did at an event, if they have such a program
SAVED = Path(__file__).resolve().with_name("timers.json")  # so a restart doesn't lose them
KEEP_S = 300  # how long a server check stays good
SNOOZE_S = 1800  # how long after one went off he can still snooze it
RINGS, EVERY_S = 4, 12  # "easy to miss" (the owner): it beeps and says it this often, until he's called
BEEPS = (2093, 0, 2093, 0, 2093, 0, 0, 0) * 2  # high, so it carries over his motors
LATE_S = 12 * 3600  # a reminder missed by more than this is dropped

# The forecast for where the owner lives, from a free service that needs no account. It is asked the same thing every time: nothing he said goes to it.
FORECAST = (f"https://api.open-meteo.com/v1/forecast?latitude={LATITUDE}&longitude={LONGITUDE}&wind_speed_unit=kn&timezone={quote(TIMEZONE, safe='')}&forecast_days=7"
            "&current=temperature_2m,weather_code,wind_speed_10m,wind_gusts_10m,wind_direction_10m"
            "&hourly=temperature_2m,precipitation_probability,weather_code,wind_speed_10m,wind_gusts_10m,wind_direction_10m"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max,"
            "wind_direction_10m_dominant,sunrise,sunset")
WEATHER = re.compile(r"\b(weather|forecast|rain(ing|y)?|umbrella|sunny|snow(ing)?|windy?|gusts?|how (cold|warm|hot)|temperature|(need|bring) a (coat|jacket)|"
                     r"sun(rise|set)|good (day|weather) (for|to)( an?)? \w+)\b", re.IGNORECASE)
SKY = {0: "clear", 1: "mostly clear", 2: "some cloud", 3: "cloudy", 45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
       56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow", 80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers",
       86: "heavy snow showers", 95: "thunder", 96: "thunder and hail", 99: "thunder and hail"}

STUDIES = re.compile(r"\b(college|uni|university|where (do|did|am|was) i study(ing)?)\b", re.IGNORECASE)

ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                   "sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
UNITS = {"second": 1, "minute": 60, "hour": 3600}
_health = {}  # each check's last answer: (when, words)
_forecast = (-math.inf, None)


def health(script: str) -> str:
    """A check script's own lines. It must only read."""
    when, words = _health.get(script, (0.0, ""))
    if time.monotonic() - when > KEEP_S or not words:
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            words = done.stdout.strip()[:3000]
            _health[script] = time.monotonic(), words
        except (OSError, subprocess.TimeoutExpired):
            return "The check didn't finish."
    return words or "The check gave no answer."


def forecast() -> dict:
    """Open-Meteo's answer, kept for half an hour."""
    global _forecast
    if time.monotonic() - _forecast[0] > 1800:
        with urllib.request.urlopen(FORECAST, timeout=8) as got:
            _forecast = time.monotonic(), json.loads(got.read(200_000))
    return _forecast[1]


def wind(speed, gust, way) -> str:
    point = "north,north-east,east,south-east,south,south-west,west,north-west".split(",")[round(float(way) / 45) % 8]
    return f"wind {float(speed):.0f} knots from the {point}, gusting {float(gust):.0f}"


def today() -> str:
    """The weather in two sentences fit to say aloud, for the morning."""
    try:
        f = forecast()
        c, d = f["current"], f["daily"]
        now, high, rain = float(c["temperature_2m"]), float(d["temperature_2m_max"][0]), float(d["precipitation_probability_max"][0])
        up = f", going up to {high:.0f}" if high - now >= 1.5 else ""
        wet = "no rain expected" if rain < 15 else f"a {rain:.0f} percent chance of rain"
        return (f"It's {now:.0f} degrees and {SKY.get(int(c['weather_code']), 'mixed')}{up}, with {wet}. "
                + wind(c["wind_speed_10m"], c["wind_gusts_10m"], c["wind_direction_10m"]).capitalize() + ".")
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return "I can't reach the forecast."


def weather() -> str:
    """The weather now, over the next day, and for the week. Only numbers and SKY's words are passed on."""
    try:
        f = forecast()
        c, h, d = f["current"], f["hourly"], f["daily"]
        sky = lambda code: SKY.get(int(code), "mixed")
        lines = [f"Now: {sky(c['weather_code'])}, {float(c['temperature_2m']):.0f} degrees, "
                 + wind(c["wind_speed_10m"], c["wind_gusts_10m"], c["wind_direction_10m"])]
        first = next(i for i, t in enumerate(h["time"]) if datetime.fromisoformat(t) >= datetime.now())
        for i in range(first, first + 36, 3):
            lines.append(f"{datetime.fromisoformat(h['time'][i]):%A %H:%M}: {sky(h['weather_code'][i])}, {float(h['temperature_2m'][i]):.0f} degrees, "
                         f"{float(h['precipitation_probability'][i]):.0f}% chance of rain, "
                         + wind(h["wind_speed_10m"][i], h["wind_gusts_10m"][i], h["wind_direction_10m"][i]))
        for i, day in enumerate(d["time"]):
            up, down = (datetime.fromisoformat(d[k][i]) for k in ("sunrise", "sunset"))
            lines.append(f"{datetime.fromisoformat(day):%A %d %B}, whole day: {sky(d['weather_code'][i])}, {float(d['temperature_2m_min'][i]):.0f} to "
                         f"{float(d['temperature_2m_max'][i]):.0f} degrees, {float(d['precipitation_probability_max'][i]):.0f}% chance of rain, "
                         + wind(d["wind_speed_10m_max"][i], d["wind_gusts_10m_max"][i], d["wind_direction_10m_dominant"][i])
                         + f" at most, light from {up:%H:%M} to {down:%H:%M}")
        return "\n".join(lines)
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration):
        return "The forecast can't be reached just now."


def training(status: str) -> str:
    """How an AI training run is getting on, from the status file it writes."""
    try:
        s = json.loads(Path(status).read_text(encoding="utf-8"))
        ago = time.time() - float(s["heartbeat"])
        going = "running" if s["state"] == "running" and ago < 300 else f"not running (last seen {ago / 60:.0f} minutes ago, {s['state']})"
        return f"{going}, {s['envs']} of up to {s['envs_max']} practice races at once, {float(s['train_sec']) / 3600:.0f} hours trained in all"
    except (OSError, ValueError, KeyError, TypeError):
        return "its status can't be read"


def facts(question: str) -> str:
    """What to tell Claude along with the question, if it needs one of these checks."""
    told = []
    for check in CHECKS:
        if re.search(check["words"], question, re.IGNORECASE):
            told.append(check["say"] + (health if check["kind"] == "script" else training)(check["path"]))
    if COLLEGE and STUDIES.search(question):  # he didn't know it, though he has its deadlines (the owner)
        told.append(f"{NAME}'s college is {COLLEGE}, and the Blackboard deadlines are from there. Which college it is needs no look-up and no WEB.")
    placed = PLACED.lately(question) if PLACED else ""
    if placed:
        told.append(placed)
    if WEATHER.search(question):
        told.append(f"{CITY} forecast, looked up just now (for anywhere else, reply WEB):\n" + weather())
    return "\n".join(told)


def number(words: str) -> float | None:
    """"25", "twenty five", "a", "half an", "one and a half"."""
    text = words.lower().replace("-", " ").strip()
    half = 0.5 if re.search(r"\band a half\b", text) else 0.0
    text = re.sub(r"\band a half\b", "", text).strip()
    if text in ("half a", "half an"):
        return 0.5
    if text in ("a", "an"):
        return 1 + half
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text) + half
    total = 0
    for w in text.split():
        if w not in ONES and w not in TENS:
            return None
        total += ONES.get(w, 0) + TENS.get(w, 0)
    return total + half if text else None


def quarters(text: str) -> str:
    """"Quarter of an hour" in minutes. "A timer for quarter of an hour" was one called Quarter, for a whole hour."""
    whole = lambda m: f"{60 * (1 if m['n'].lower() in ('a', 'an') else ONES.get(m['n'].lower()) or int(m['n'])) + (45 if 'three' in m['q'].lower() or '3' in m['q'] else 15)} minutes"
    text = re.sub(r"\b(?P<n>an?|one|two|three|four|five|six|\d{1,2}) hours? and (?P<q>(?:a )?quarter|(?:three|3) quarters)\b(?! (?:past|to|after|before) (?:\d|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b)", whole, text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?P<n>one|two|three|four|five|six|\d{1,2}) and (?P<q>(?:a )?quarter|(?:three|3) quarters) hours?\b", whole, text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:three|3)[ -]quarters? of an hour\b", "45 minutes", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(in|for|by) a half[ -]hour\b", r"\1 30 minutes", text, flags=re.IGNORECASE)
    text = re.sub(r"\bhalf[ -]hour\b", "30 minute", text, flags=re.IGNORECASE)
    return re.sub(r"\b(?:a )?quarter (?:of )?an hour\b", "15 minutes", text, flags=re.IGNORECASE)


PART = {"tonight": "pm", "this evening": "pm", "this afternoon": "pm", "this morning": "am"}
USUAL = {"this evening": "7 pm", "tonight": "8 pm", "this afternoon": "3 pm", "at lunchtime": "1 pm", "at lunch time": "1 pm", "at lunch": "1 pm"}
O_CLOCK = r"(?P<at>\b(?:at|by|for) (?:(?:about|around) )?(?:(?:half|quarter|ten|five|twenty|\d{1,2})(?: past| to)? )?(?:\d{1,2}(?:[:.]\d{2})?|" + "|".join(w for w, n in ONES.items() if 0 < n <= 12) + r")(?: o'?clock)?)"


def later_today(text: str) -> str:
    """"At 8 tonight" as "at 8 pm", and "this evening" with no time as seven, which he reads back. These all went to the calendar. Only for reminders."""
    said = "|".join(PART)
    m = re.search(rf"{O_CLOCK}(?P<mid>,? )(?P<part>{said})\b", text, re.IGNORECASE) or re.search(rf"\b(?P<part>{said})(?P<mid>,? ){O_CLOCK}(?! ?(?:minutes?|hours?|[ap]\W?m)\b)", text, re.IGNORECASE)
    if m:
        last = re.sub(r" o'?clock$", "", m["at"].lower()).split()[-1]
        hour = ONES[last] if last in ONES else int(re.split(r"[:.]", last)[0])
        if hour > 12 or hour in (12, 1, 2, 3) and m["part"].lower() in ("tonight", "this evening"):
            return text.replace(m[0], m["at"], 1) if hour > 12 else text  # "at 1 tonight" may be either
        return text.replace(m[0], f"{m['at']} {PART[m['part'].lower()]}", 1)
    m = re.search(rf"\b(?P<part>{'|'.join(USUAL)})\b", text, re.IGNORECASE)
    if m and not re.search(r"\bat (?!lunch)", text, re.IGNORECASE) and not re.search(r"\btomorrow\b|day\b", text, re.IGNORECASE) and not length(text):
        when = datetime.strptime(USUAL[m["part"].lower()], "%I %p").hour
        if datetime.now().hour < when:
            return f"{text[:m.start()]}at {USUAL[m['part'].lower()]}{text[m.end():]}"
    return text


AMOUNT = r"(\d+(?:\.\d+)?|half an?|an?|(?:[a-z]+[ -]){0,1}?[a-z]+)( and a half)?[ -](second|minute|hour)s?( and a half)?"
LENGTH = re.compile(AMOUNT + r"(?:(?: and)? " + AMOUNT + ")?", re.IGNORECASE)
CLOCK = re.compile(r"\bat (\d{1,2})(?:[:. ](\d{2}))?\W*(a\W?m|p\W?m|o'?clock)?(?!\w)(?!\W*(?:to|past|before|after) (?:\d{1,2}|"
                   + "|".join(w for w, n in ONES.items() if 0 < n <= 12) + r")\b)", re.IGNORECASE)  # "at 5 to call home" is five, "at 5 to 9" isn't
TO_THE_HOUR = re.compile(r"\b(5|10|20|25)-(1[0-2]|[1-9])\b(?![-\d])")  # Whisper writes "ten to nine" as 10-9


def length(text: str) -> tuple[float, str] | None:
    """How many seconds the words ask for, and the words themselves."""
    found = LENGTH.search(text)
    if not found:
        return None
    g, total = found.groups(), 0.0
    for amount, half_before, unit, half_after in (g[:4], g[4:]):
        if amount:
            n = number(amount) if number(amount) is not None else number(amount.split()[-1])
            if n is None:
                return None
            total += (n + (0.5 if half_before or half_after else 0)) * UNITS[unit.lower()]
    return total, found.group(0)


def spoken_length(seconds: float) -> str:
    seconds = round(seconds)
    parts = [(seconds // 3600, "hour"), (seconds % 3600 // 60, "minute"), (seconds % 60 if seconds < 600 else 0, "second")]
    return " and ".join(f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in parts if n) or "no time"


NAMED = re.compile(r"^\W*(?P<lead>(?!(?:set|start|make|put|new|quick|short|long|second|other|kitchen|countdown|stop|cancel|and|then|also|please|the|a|an|my|another)\b)[a-z]+) timer\b|\b(?:a|an|another|the|my) (?P<name>(?!(?:new|quick|short|long|second|other|repeating|reminder|kitchen|countdown)\b)[a-z]+(?: [a-z]+)?) timer\b|\btimer\b.*\bfor (?:the |my )?(?P<after>(?!(?:me|us|now|this|that|it|a|an)\b)[a-z]+(?: [a-z]+)?)\W*$", re.IGNORECASE)
LESS = re.compile(r"\b(take|knock|remove|less|shorter)\b", re.IGNORECASE)
MORE = re.compile(r"(?:\b(?:to|on|onto|off|from) (?:the |my |that )?(?P<name>(?!(?:a|an|another|the|my)\b)[a-z]+ )?timer\b|\bextend (?:the |my )?(?P<name2>[a-z]+ )?timer\b.*)", re.IGNORECASE)
WHICH_ON = re.compile(r"\W*(?:(?:please|can you|could you|and)\W+)*(?:(?:what|which|how many) (?:timers|time is|time's|times) (?:do i have|have i(?: got)?|i have)(?: on| running| set| left| going)*|(?:what|which) timers are (?:on|running|set|going)|"  # "timers" is often heard as "time is"
                      r"(?:list|show me|tell me|read out) (?:all )?(?:my |the )?timers|(?:do i have|have i got|are there|is there) (?:a|any) timers?(?: on| running| set| going)*|what's (?:left )?on (?:my |the )timers?)\W*", re.IGNORECASE)
MORE_FOR = re.compile(r"\W*(?:(?:please|can you|could you|actually|and)\W+)*(?:give|make) (?:the |my |that )?(?P<name>(?!(?:a|an|another|the|my|new)\b)[a-z]+ )?timer (?:another (?P<more>[\w -]+?)|(?P<long>[\w -]+?) (?P<way>more|longer|extra|less|shorter))(?: please)?\W*", re.IGNORECASE)
MORE_IT = re.compile(r"\W*(?:(?:please|can you|could you|jarvis|actually|and)\W+)*(?:(?:add|put|take|knock) (?:another )?[\w -]+? (?:to|on|onto|off|from) (?:it|that)|(?:give|make) it [\w -]+? (?:more|longer|less|shorter)(?: (?:minutes?|seconds?|hours?))?|extend it by [\w -]+)(?: please)?\W*|\W*(?:(?:please|can you|could you|actually|and)\W+)*(?:add|another) (?:(?:\d+|an?|half|and|of|quarters?|more|another|" + "|".join(ONES) + r"|(?:twen|thir|for|fif|six|seven|eigh|nine)ty)[ -])+(?:minutes?|seconds?|hours?)(?: more)?\W*", re.IGNORECASE)


def is_timer(what: str) -> bool:
    """A plain one, or one with a name ("pasta timer"), and not a reminder."""
    return not what or bool(re.fullmatch(r"(?:(?!(?:the|a|an|my|your|start|set|stop|check|reset|cancel|buy|get|use|find|fix|turn)\b)[a-z]+ ){1,2}timer", what))


class Timers:
    """Timers and reminders he says aloud himself. They are his own, so they need no yes and touch nothing else."""

    def __init__(self, path: Path | None = SAVED):
        self.path, self.lock, self.waiting = path, threading.Lock(), []  # (when, what)
        self.late = None  # (what to say, when to try again)
        self.last = None  # (what the last one was for, when it went off), for snoozing it
        self.ringing, self.next_ring, self.words, self.chime = 0, 0.0, "", False  # how often it has rung, when again, and what he says with it
        try:
            self.waiting = sorted((float(when), str(what)) for when, what in json.loads(path.read_text(encoding="utf-8")))
        except (AttributeError, OSError, ValueError, TypeError):
            pass

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps(self.waiting), encoding="utf-8")

    def hear(self, text: str) -> str | None:
        """What to answer, if this was about a timer or a spoken reminder. None if it wasn't, or if it needs the calendar."""
        text = quarters(TO_THE_HOUR.sub(r"\1 to \2", " ".join(text.split())))
        if re.search(r"\bremind me\b", text, re.IGNORECASE):
            text = later_today(text)
        if m := re.search(r"\b(?:cancel|stop|clear|delete|remove|scrap|get rid of|(?:turn|switch) off|(?:turn|switch)(?= .*\btimers? off\b))\b(.*)\b(timers?|reminders?)\b(.*)", text, re.IGNORECASE):
            from jarvis_notes import words
            with self.lock:
                named = words(re.sub(r"\b(all|every|both|the|my|other|off|for|of|to|about)\b", " ", f"{m[1]} {m[3]}", flags=re.IGNORECASE))
                sort = lambda w: is_timer(w[1]) != m[2].lower().startswith("reminder")
                about = [w for w in self.waiting if words(w[1]) & named]
                about = [w for w in about if sort(w)] or about  # the reminder about the oven, not the oven timer too  # "cancel the reminder about the oven" used to take off everything
                kind = [w for w in self.waiting if sort(w)]
                off = about or ([] if named and len(self.waiting) > 1 else kind or ([] if "all" in m[1].lower() else self.waiting))
                left, had = [w for w in self.waiting if w not in off], len(self.waiting)
                self.waiting = left
                self.save()
            if not off:
                return "There's nothing to cancel." if not had else "I have none like that. Say what it's for, or cancel all timers, or all reminders."
            return "Cancelled." if len(off) == 1 else f"Cancelled {len(off)}."
        if WHICH_ON.fullmatch(text):
            on = [f"{spoken_length(max(0, when - time.time()))} left" + (f" on the {what}" if what else "") for when, what in self.waiting if is_timer(what)]
            return "No timers running." if not on else f"{', '.join(on[:-1])} and {on[-1]}." if len(on) > 1 else f"{on[0]}."
        if re.search(r"\bhow (long|much time)\b.*\b(left|timers?|remaining)\b|\bwhat timers\b", text, re.IGNORECASE):
            if not self.waiting:
                return "No timers running."
            from jarvis_notes import words
            asked = words(re.sub(r"\b(how|long|much|time|is|left|timers?|remaining|what|there|are|running)\b", " ", text, flags=re.IGNORECASE))
            when, what = next((w for w in self.waiting if words(w[1]) & asked), self.waiting[0])
            return f"{spoken_length(max(0, when - time.time()))} left" + (f" on the {what}." if is_timer(what) and what else f" until I remind you to {what}." if what else ".")
        if self.last and time.time() - self.last[1] < SNOOZE_S and re.search(r"\bsnooze\b|\b(remind|tell) me again\b", text, re.IGNORECASE):
            got = length(text)
            wait = got[0] if got and 5 <= got[0] <= 24 * 3600 else 600.0
            with self.lock:
                self.waiting = sorted(self.waiting + [(time.time() + wait, self.last[0])])
                self.save()
            return f"Okay, again in {spoken_length(wait)}."
        if changed := self.longer(text):
            return changed
        remind = re.search(r"\bremind me\b", text, re.IGNORECASE)
        if not remind and not re.search(r"\btimer\b|\bwake me\b", text, re.IGNORECASE):
            return None
        if re.search(r"\b(tomorrow|tonight|(mon|tues|wednes|thurs|fri|satur|sun)day|next week|calendar)\b|\b(?:on|to|by|via|through|over|with|in) (?:my |a )?(?:phone|whatsapp)\b(?!\W+(?:charg|charge))", text, re.IGNORECASE):
            return None  # one for the calendar, or his phone. "To put my phone on charge" is only about it
        got, now = length(text), time.time()
        if got and re.search(rf"(?<!\bin ){re.escape(got[1])} before (my|the)\b", text, re.IGNORECASE):
            return None  # "an hour before my exam" isn't an hour from now: one for the calendar
        if got:
            when, used = now + got[0], r"\b(in|for)?\W*" + re.escape(got[1])
        else:
            clock = CLOCK.search(text)
            if not clock:  # "at half four", "at ten to nine"
                return self.at_clock(text, remind)
            hour, minute, half = int(clock[1]), int(clock[2] or 0), re.sub(r"\W", "", (clock[3] or "").lower())
            if hour > 23 or minute > 59:
                return None
            hour = hour % 12 + (12 if half == "pm" else 0) if half in ("am", "pm") else hour
            hour = 0 if hour == 12 and not half and datetime.now().hour < 12 else hour  # just after midnight, 12:45 is the one coming
            at = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
            while at <= datetime.now():  # "at five" said at four in the afternoon means five this afternoon
                at += timedelta(hours=12 if hour <= 12 and half not in ("am", "pm") else 24)
            when, used = at.timestamp(), re.escape(clock[0])
        if not 5 <= when - now <= 24 * 3600:
            return "I can only do timers from five seconds to a day."
        return self.set(text, remind, when, used, bool(got))

    def longer(self, text: str) -> str | None:
        """"Add five minutes to the timer", "take a minute off the pasta timer". It used to start a second one."""
        if MORE_IT.fullmatch(text) and any(is_timer(w[1]) for w in self.waiting):
            text = re.sub(r"\bmore (minutes?|seconds?|hours?)\b", r"\1", re.sub(r"\b(?:it|that)\b", "the timer", text, count=1, flags=re.IGNORECASE), flags=re.IGNORECASE)
            text = text if MORE.search(text) else f"{text.rstrip(' .!?')} on the timer"
        if m := MORE_FOR.fullmatch(text):
            less = bool(m["way"] and LESS.search(m["way"]))
            text = f"{'take' if less else 'add'} {m['long'] or m['more']} {'off' if less else 'to'} the {m['name'] or ''}timer"
        if not re.search(r"\b(add|give|make|put|extend|take|knock|remove)\b", text, re.IGNORECASE) or re.search(r"\bremind me\b", text, re.IGNORECASE) or not (m := MORE.search(text)) or not (got := length(text)):
            return None
        with self.lock:
            name = (m["name"] or m["name2"] or "").strip().lower()
            mine = [w for w in self.waiting if is_timer(w[1])]
            could = [w for w in mine if name and w[1].startswith(name)] or (mine if not name or len(mine) == 1 else [])  # its name may have been misheard when it was set
            if not could:
                return None if re.search(r"\bput\b", text, re.IGNORECASE) else "There's no timer running to change."
            when = could[0][0] + (-got[0] if LESS.search(text) else got[0])
            if when - time.time() < 5:
                return "There isn't that much left on it."
            self.waiting = sorted([w for w in self.waiting if w is not could[0]] + [(when, could[0][1])])
            self.save()
        return f"Okay, {spoken_length(when - time.time())} left on {f'the {could[0][1]}' if could[0][1] else 'it'}."

    def at_clock(self, text: str, remind) -> str | None:
        from jarvis_alarms import heard_time  # that one needs this one
        got = heard_time(text, datetime.now())
        if not got:
            return None
        words = r"\W*".join(re.escape(w) for w in got[1].split()).replace("oclock", r"o\W*clock")  # tidied, "o'clock" has lost its mark
        words = re.sub(r"([ap])m\b", r"\1\\W*m", words)
        return self.set(text, remind, got[0].timestamp(), r"\b(?:(?:at|by|for)\W+)?" + words + r"(?:\W+(?:this|in the)\W+(?:morning|afternoon|evening))?\b", False)

    def set(self, text: str, remind, when: float, used: str, got: bool) -> str:
        now, what, link = time.time(), "", "to"
        if remind:
            what = re.sub(used, " ", text[remind.end():], flags=re.IGNORECASE)
            link = (re.match(r"\W*(to|that|about)\b", what, re.IGNORECASE) or [0, "to"])[1].lower()
            what = " ".join(re.sub(r"^\W*(to|that|about)\b|\bplease\b|[.?!]+\s*$", " ", what, flags=re.IGNORECASE).split()).strip(" ,.")[:120]
            what = re.sub(r"\bmy\b", "your", re.sub(r"\bi'm\b", "you're", what, flags=re.IGNORECASE), flags=re.IGNORECASE)
            what = "" if what.lower() in ("again", "then", "later") else what
        elif (m := NAMED.search(" ".join(re.sub(used, " ", text, flags=re.IGNORECASE).split()))):
            what = f"{(m['lead'] or m['name'] or m['after']).lower()} timer"
        with self.lock:
            self.waiting = sorted(self.waiting + [(when, what)])
            self.save()
        ending = f"in {spoken_length(when - now)}" if got else f"at {datetime.fromtimestamp(when):%H:%M}"
        return f"Okay. I'll remind you {ending}" + (f" {link} {what}." if what else ".") if remind else f"{what[:1].upper()}{what[1:] or 'Timer'} set for {spoken_length(when - now)}."

    def again(self, text: str) -> None:
        """He couldn't say it, so try again in half a minute."""
        with self.lock:
            self.late = text, time.time() + 30

    def answered(self) -> None:
        """He was called, so it has been heard."""
        with self.lock:
            self.ringing, self.chime = 0, False

    def ready(self) -> bool:
        """Whether due() has something to say. He stops what he is doing for it: one was 12 s late, as he finished a drive first."""
        now = time.time()
        with self.lock:
            return bool(self.ringing and now >= self.next_ring or self.waiting and self.waiting[0][0] <= now or self.late and self.late[1] < now)

    def due(self) -> str | None:
        """What to say now, if one has gone off. It gives the same again every EVERY_S seconds until answered() or RINGS times."""
        with self.lock:
            if self.ringing and time.time() >= self.next_ring and not (self.waiting and self.waiting[0][0] <= time.time()):
                if self.ringing >= RINGS:
                    self.ringing = 0
                    return None
                self.ringing, self.next_ring, self.chime = self.ringing + 1, time.time() + EVERY_S, True
                return self.words
            if self.late and self.late[1] < time.time():
                text, self.late = self.late[0], None
                return text
            if not self.waiting or self.waiting[0][0] > time.time():
                return None
            when, what = self.waiting.pop(0)
            self.last = what, time.time()
            self.save()
        if time.time() - when > LATE_S:
            return None
        late = time.time() - when
        words = "Time's up." if not what else f"Time's up on the {what}." if is_timer(what) else f"Reminder: {what}."
        with self.lock:
            self.ringing, self.next_ring, self.words, self.chime = 1, time.time() + EVERY_S, words, True
        return words + (f" That was due {spoken_length(late // 60 * 60)} ago." if late > 120 else "")


if __name__ == "__main__":
    asked = " ".join(sys.argv[1:])
    print(Timers(None).hear(asked) or facts(asked) or "Nothing here for that.")
