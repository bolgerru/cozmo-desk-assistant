"""Everyday questions answered on the spot, without Claude: the time, the date, his battery, the weather, days until something, sums, a coin, dice, sunrise
and sunset, what day a date is, units, splitting a bill, a stopwatch, and what he can do.

Part of cozmo_listen.py. Fixed rules on what the mic heard. A question has to match all the way through, so anything longer or stranger still goes to Claude.
Run it alone to try some:  .venv\\Scripts\\python.exe jarvis_quick.py
"""

import math
import random
import re
import time
from datetime import date, datetime, timedelta

import jarvis_extras as extras
from jarvis_rest import tidy
from owner import CITY, COLLEGE, LATITUDE, LONGITUDE

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
FEASTS = {"christmas": (25, 12), "christmas day": (25, 12), "christmas eve": (24, 12), "new year's": (1, 1), "new year's day": (1, 1), "new year": (1, 1), "the new year": (1, 1),
          "new year's eve": (31, 12), "halloween": (31, 10), "saint patrick's day": (17, 3), "st patrick's day": (17, 3), "paddy's day": (17, 3), "valentine's day": (14, 2)}
TIME = r"(what|what's|what is)( the)? time( is it)?( now)?|(have you|do you have|got|have you got|do you know) the time|time|the time( please)?"
DATE = r"(what's|what is|what)( the)? (date|day)( is it| is today)?( today)?|what's today( date|'s da(te|y))?"
BATTERY = r"(how's|how is|what's|what is|how much|how full is) (your |the |my )?battery( level| life)?( doing| like| at| looking| (do|have) you( got| have)?( left)?)?|are you (charged|charging|full|fully charged)|do you need (to charge|charging)|how charged are you"
WEATHER = (rf"(how's|how is|what's|what is|what) (the )?weather( like| looking| going to be( like)?| gonna be( like)?| for)?( today| now| outside| in {CITY.lower()})*|(is it|will it|is it going to|is it gonna)( be)? (raining|rain|cold|windy|warm|sunny|dry)( outside| today| now)*|(do|will|should) i (need|bring|take|wear) (a |an |my )?(coat|jacket|umbrella|raincoat)( today)?"
           rf"|(what's|what is) the (temperature|temp)( like)?( outside| today| now| in {CITY.lower()})*|how (hot|cold|warm|windy) is it( outside| today| now| out)*")
DAY = rf"(?P<day>tomorrow|(?:on |this )?(?:{'|'.join(WEEKDAYS)})|(?:(?:this|at the|over the|for the|on the|the) )?weekend|this (?:morning|afternoon|evening)|tonight|later(?: today| on)?|tomorrow (?:morning|afternoon|evening|night))"
SKIES = (rf"(?:(?:how's|how is|what's|what is|what will) (?:the )?(?:weather|forecast)(?: going to be| gonna be| looking| be| like)*(?: for| in {CITY.lower()})?"
         r"|(?P<rain>(?:will it|is it (?:going to|gonna)|is there)(?: be)? (?:rain|raining|wet|any rain)|(?:do|will|should) i (?:need|bring|take) (?:a |an |my )?(?:umbrella|raincoat))"
         r"|(?:do|will|should) i (?:need|bring|take|wear) (?:a |an |my )?(?:coat|jacket)"
         rf"|(?:will it|is it (?:going to|gonna))(?: be)? (?:cold|warm|sunny|hot|windy|nice|dry)|how (?:cold|warm|hot|windy) (?:will it be|is it (?:going to|gonna) be)) {DAY}(?: in {CITY.lower()})?")
RAIN_ENDS = r"when(?: will| does| is|'s) (?:it|the rain)(?: going to| gonna)? (?:stop|stops|end|clear up)(?: raining)?|how long (?:will|is) (?:it|the rain)(?: going to| gonna)? (?:rain|last|keep raining)(?: for)?"
RAIN_STARTS = r"when(?: will| does| is|'s) (?:it|the rain)(?: going to| gonna)? (?:start(?: raining)?|rain|next rain|come|start again)"
WET = 40  # percent, from which he says rain is likely
ROOT = r"(what's|what is) (the )?(?:(?P<root>square root|cube root) of (?P<a>.+)|(?P<b>.+) (?P<power>squared|cubed))"
UNTIL = r"how (many (?P<unit>days|weeks)|long|many days is it|many weeks is it|long is it)( are there| left| is there)? (until|till|til|to|before) (?P<what>.+)"
COIN = r"(flip|toss) (a|me a|the) coin|heads or tails"
DIE = r"(roll|throw) (a|the|me a|some|two|2) (die|dice)"
PICK = r"(pick|give me|choose|think of) (a |any )?(random )?number (between|from) (?P<a>.+?) (and|to) (?P<b>.+)"
ASKS = r"^(what's|what is|how much is|calculate|work out) "
SUN = (r"(when|what time)( is|'s| does| will)?( the)?( sun)? ?(?P<which>sunrise|sunset|rises?|sets?|go down|come up|goes down|comes up|(it )?gets? dark|(it )?gets? bright|(it )?be dark|(it )?be bright)"
       r"( at)?( today| tonight| tomorrow| in the morning)?")
WHICH_DAY = r"(what day( of the week)?|when)( is|'s| will)( the)? (?P<what>.+?)( be)?( on| fall on| this year| next year)?|what day does (?P<what2>.+) fall( on)?"
WHAT_DATE = r"(what's|what is|what)( the)? date( is)?( it)?( on| is)? (?P<what>tomorrow|(next |this |on )?[a-z]+day)"
SPLIT = (r"(split|divide|share) (?P<a>.+?) ?(?P<coin>euros?|pounds?|dollars?|quid)?( evenly| equally)? (between|by|among|with) (?P<b>[a-z0-9 ]+?)( people| of us| ways| friends)?"
         r"|(what's |what is )?(?P<a2>.+?) ?(?P<coin2>euros?|pounds?|dollars?|quid)? (split|divided|shared) (between )?(?P<b2>[a-z0-9 ]+?)( people| of us| ways| friends)")
WATCH = (r"(start|begin|restart|reset)( a| the| my)? stop ?watch", r"(stop|end|finish)( the| my)? stop ?watch",
         r"(how's|how is|check|what's on|what is on|how long is on|how much is on|read)( the| my)? stop ?watch|how long( has it been| is it)( now| so far)?|what's the stop ?watch (at|on|say)|what does the stop ?watch say")
HELP = r"what (else )?can you do( for me)?|what (else )?can (i|you) (ask|help)( you| me)?( with| for| about| to do)?|what are you (able to do|good for|good at)|(what do you do|how can you help( me)?)|help|what can i say( to you)?"
MY_COLLEGE = (r"(do you know )?(what|which) (college|uni|university) ((do|did) i (go to|attend|study (at|in))|(am|was) i (at|in|going to|attending)|i (go to|went to|attend|attended|(am|was) (at|in)|study at))|(what's|what is) my (college|uni|university)( called)?"
              r"|(do you know )?where (do|did) i (go to (college|uni|university)|study)")
BILL = (r"(?:(?:can|could|would) you )?(?:please )?(?:split|divide|share) (?:(?:a|the|this) )?(?:bill (?:of|for) )?(?P<a>[\w. -]+?) ?(?P<coin>euros?|pounds?|dollars?|quid)? "
        r"(?:between|among|by) (?P<b>\w+)(?: people| of us| ways| friends)?(?: (?:with|plus|and|including) (?:an? )?(?P<tip>[\w.]+) ?% (?:tip|service)(?: charge)?)?(?: please)?")
CAN_DO = ("I can check your mail, messages, calendar and Blackboard, and send or book things once you say yes. I set alarms and timers, keep your lists, and look things up on the web. "
          "I can remind you at a time, every day, or when you get home, go out, get up or go to bed. Tell me you're heading out, or ask me to find your phone. "
          "Say help me focus, stay quiet, or good night. Out on the desk, I can stack my blocks, tidy one away, or look at something for you.")
# what one of each is worth, in the first unit of its row
UNITS = ({"millimetre": 1, "centimetre": 10, "metre": 1000, "kilometre": 1e6, "inch": 25.4, "foot": 304.8, "yard": 914.4, "mile": 1609344, "nautical mile": 1852000},
         {"gram": 1, "kilo": 1000, "ounce": 28.349523, "pound": 453.59237, "stone": 6350.29318, "tonne": 1e6},
         {"millilitre": 1, "litre": 1000, "pint": 568.26125, "teaspoon": 5, "tablespoon": 15, "gallon": 4546.09},
         {"knot": 1.852, "kilometre an hour": 1, "mile an hour": 1.609344, "metre a second": 3.6},
         {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800})
SHORT = {"mm": "millimetre", "cm": "centimetre", "m": "metre", "km": "kilometre", "in": "inch", "ft": "foot", "g": "gram", "kg": "kilo", "oz": "ounce", "lb": "pound", "lbs": "pound", "ml": "millilitre", "l": "litre",
         "inches": "inch", "feet": "foot", "kilogram": "kilo", "kilograms": "kilo", "meter": "metre", "meters": "metre", "liter": "litre", "liters": "litre", "ton": "tonne", "tons": "tonne",
         "kilometer": "kilometre", "kilometers": "kilometre", "centimeter": "centimetre", "centimeters": "centimetre", "millimeter": "millimetre", "millimeters": "millimetre",
         "kph": "kilometre an hour", "km/h": "kilometre an hour", "kmh": "kilometre an hour", "mph": "mile an hour", "m/s": "metre a second"}
DEGREES = {"celsius": "C", "centigrade": "C", "degrees celsius": "C", "degrees c": "C", "c": "C", "fahrenheit": "F", "degrees fahrenheit": "F", "degrees f": "F", "f": "F"}
SIGNS = (r"percent of|per cent of|% of", r"plus|add|\+", r"minus|take away|less|-", r"times|multiplied by|x|\*", r"divided by|over|/", r"and")  # "and" last: it's also inside numbers


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def number(words: str) -> float | None:
    """Digits, or number words up to thousands."""
    words = words.replace(",", "").strip()
    sign = -1 if words.startswith("minus ") else 1
    words = re.sub(r"^minus ", "", words)
    total = 0.0
    for part, size in ((r"^(.+?) thousand\b(?: and)?", 1000), (r"^(.+?) hundred\b(?: and)?", 100)):
        if m := re.match(part, words):
            many = extras.number(m[1])
            if many is None:
                return None
            total, words = total + many * size, words[m.end():].strip()
    if not words:
        return sign * total
    rest = extras.number(words)
    return None if rest is None else sign * (total + rest)


def day_named(what: str, today: date) -> tuple[date, str] | None:
    """The next Christmas, Friday, or 14th of March."""
    what = re.sub(r"^(next|the) (?=[a-z]+day$)", "", what)
    if what in FEASTS:
        day, month, name = *FEASTS[what], what.title().replace("'S", "'s").replace("The New Year", "the new year")
    elif what in WEEKDAYS:
        ahead = (WEEKDAYS.index(what) - today.weekday()) % 7 or 7
        return date.fromordinal(today.toordinal() + ahead), what.title()
    elif m := re.fullmatch(rf"(the )?(?P<d>\d{{1,2}})(st|nd|rd|th)?( of)? (?P<m>{'|'.join(MONTHS)})|(?P<m2>{'|'.join(MONTHS)})( the)? (?P<d2>\d{{1,2}})(st|nd|rd|th)?", what):
        day, month = int(m["d"] or m["d2"]), MONTHS.index(m["m"] or m["m2"]) + 1
        name = f"the {ordinal(day)} of {MONTHS[month - 1].title()}"
    else:
        return None
    for year in (today.year, today.year + 1):
        try:
            when = date(year, month, day)
        except ValueError:
            return None
        if when >= today:
            return when, name
    return None


def sun_times(day: date) -> tuple[datetime, datetime]:
    """Sunrise and sunset where the owner lives, worked out here (good to a minute or two)."""
    north, west = math.radians(LATITUDE), -LONGITUDE
    turn = math.tau * (day.timetuple().tm_yday - 1) / 365
    lag = 229.18 * (0.000075 + 0.001868 * math.cos(turn) - 0.032077 * math.sin(turn) - 0.014615 * math.cos(2 * turn) - 0.040849 * math.sin(2 * turn))
    tilt = (0.006918 - 0.399912 * math.cos(turn) + 0.070257 * math.sin(turn) - 0.006758 * math.cos(2 * turn) + 0.000907 * math.sin(2 * turn)
            - 0.002697 * math.cos(3 * turn) + 0.00148 * math.sin(3 * turn))
    half = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(north) * math.cos(tilt)) - math.tan(north) * math.tan(tilt)))
    noon = 720 + 4 * west - lag  # minutes past midnight, Greenwich time
    ahead = datetime(day.year, day.month, day.day, 12).astimezone().utcoffset()  # summer time
    start = datetime(day.year, day.month, day.day) + ahead
    return start + timedelta(minutes=noon - 4 * half), start + timedelta(minutes=noon + 4 * half)


def unit(words: str) -> str:
    words = re.sub(r"^(kilometre|kilometer|mile|metre|meter)(s?) per (hour|second)$", lambda m: f"{m[1]}{m[2]} a{'n' if m[3] == 'hour' else ''} {m[3]}", words.strip())
    if words in SHORT:
        return SHORT[words]
    first, _, rest = words.partition(" a")  # kilometres an hour
    first = SHORT.get(first, SHORT.get(first.removesuffix("s"), first.removesuffix("s")))
    return f"{first} a{rest}" if rest else first


def many(value: float, name: str) -> str:
    if abs(value) == 1:
        return f"{neat(value)} {name}"
    first, _, rest = name.partition(" a")
    first = {"inch": "inches", "foot": "feet", "stone": "stone"}.get(first, first + "s")
    return f"{neat(value)} {first}" + (f" a{rest}" if rest else "")


def convert(text: str) -> str | None:
    """How many grams in an ounce, 5 miles in kilometres, 20 celsius in fahrenheit."""
    m = (re.fullmatch(r"how many (?P<to>.+?)( are there| are| is| 's)?( in| to)? (?P<n>[\d.,]+|[a-z ]+?(?= )) ?(?P<of>[a-z/ ]+)", text)
         or re.fullmatch(r"(convert |what's |what is |how much is )?(?P<n>[\d.,]+|[a-z ]+?(?= )) ?(?P<of>[a-z/ ]+?) (in|to|into) (?P<to>[a-z/ ]+)", text))
    if not m:
        return None
    # the split between the number and its unit may fall in more than one place: "two nautical miles"
    words, to = f"{m['n']} {m['of']}".split(), m["to"].strip()
    for cut in range(len(words) - 1, 0, -1):
        n, of = " ".join(words[:cut]), " ".join(words[cut:])
        half = re.fullmatch(r"half an?|a half", n)
        value = 0.5 if half else number(n)
        if value is None:
            continue
        if of in DEGREES and to in DEGREES and DEGREES[of] != DEGREES[to]:
            return f"{neat(round(value * 1.8 + 32 if DEGREES[to] == 'F' else (value - 32) / 1.8, 1))} degrees {'Fahrenheit' if DEGREES[to] == 'F' else 'Celsius'}."
        a, b = unit(of), unit(to)
        for row in UNITS:
            if a in row and b in row and a != b:
                out = value * row[a] / row[b]
                near = round(out, 0 if out >= 100 else 1 if out >= 10 else 2)  # nobody wants to hear two decimals of 12,152 feet
                return f"{'About ' if abs(out - near) > 1e-6 * out else ''}{many(near, b)}." if near else None
    return None


def split_bill(heard: str) -> str | None:
    """"Split a bill of 96.50 between three with a ten percent tip". Goes by the words as heard, as tidy() drops the point and the percent sign."""
    m = re.fullmatch(BILL, re.sub(r"[€£$,?!]|\.(?!\d)", "", heard.lower().replace("percent", "%").replace("per cent", "%")).strip())
    a, b, tip = (m and m[k] and number(m[k]) for k in ("a", "b", "tip"))
    if not a or not b or b != int(b) or (m["tip"] and tip is None):
        return None
    whole = a * (1 + (tip or 0) / 100)
    money = lambda v: f"{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{v:,.2f}"
    coin = {"euro": " euro", "euros": " euro"}.get(m["coin"], f" {m['coin']}" if m["coin"] else "")
    return (f"{money(whole)}{coin} with the tip, so {money(whole / b)} each." if tip else f"{money(whole / b)}{coin} each.")


watch = [None, None]  # the stopwatch: when it was started, and how long it ran once stopped


def hours_ahead(now: datetime) -> list[dict]:
    """The forecast hour by hour, from the hour it is now."""
    h = extras.forecast()["hourly"]
    rows = [{"at": datetime.fromisoformat(t), "rain": float(h["precipitation_probability"][i]), "code": int(h["weather_code"][i]), "warm": float(h["temperature_2m"][i]),
             "wind": float(h["wind_speed_10m"][i]), "gust": float(h["wind_gusts_10m"][i])} for i, t in enumerate(h["time"])]
    return [r for r in rows if r["at"] > now - timedelta(hours=1)]


def skies(text: str, now: datetime) -> str | None:
    """The weather for a day or part of one, from the same forecast as today's. None past the seven days it covers."""
    m, stops, starts = (re.fullmatch(way, text) for way in (SKIES, RAIN_ENDS, RAIN_STARTS))
    if not (m or stops or starts):
        return None
    try:
        rows = hours_ahead(now)
        if stops:
            if rows[0]["rain"] < WET:
                return "The forecast doesn't have it raining now."
            dry = next((r for r, after in zip(rows, rows[1:]) if r["rain"] < WET and after["rain"] < WET), None)
            return f"By about {clock(dry['at'], now)}, going by the forecast." if dry else None
        if starts:
            wet = next((r for r in rows if r["rain"] >= WET), None)
            return "It may be raining already, going by the forecast." if wet is rows[0] else f"Around {clock(wet['at'], now)}, going by the forecast." if wet else "None likely in the next few days."
        day = re.sub(r"^(on|this|at the|over the|for the|on the|the) (?!morning|afternoon|evening)", "", m["day"])
        part = next((p for p in ("morning", "afternoon", "evening", "night", "later") if p in day), None)
        if part:
            first, last = {"morning": (6, 12), "afternoon": (12, 18), "evening": (17, 23), "night": (18, 24), "later": (now.hour + 1, 24)}[part]
            date_ = now.date() + timedelta(days="tomorrow" in day)
            some = [r for r in rows if r["at"].date() == date_ and first <= r["at"].hour < last]
            if not some:
                return None
            low, high, rain = min(r["warm"] for r in some), max(r["warm"] for r in some), max(r["rain"] for r in some)
            code = max(some, key=lambda r: r["rain"])["code"]
            said = f"{extras.SKY.get(code, 'mixed')}, {degrees(low, high)}, {chance(rain, code)}. Wind up to {max(r['wind'] for r in some):.0f} knots, gusting {max(r['gust'] for r in some):.0f}."
            return (likely(rain, code) if m["rain"] else "") + said[0].upper() + said[1:]
        d = extras.forecast()["daily"]
        dates = [date.fromisoformat(t) for t in d["time"]]
        want = [t for t in dates if t.weekday() >= 5 and t >= now.date()][:2 if now.weekday() != 6 else 1] if "weekend" in day else [now.date() + timedelta(days=1)] if day == "tomorrow" \
            else [t for t in dates if t > now.date() and t.weekday() == WEEKDAYS.index(day)][:1]
        said, most = [], (0.0, 0)
        for t in want:
            i = dates.index(t)
            rain, code = float(d["precipitation_probability_max"][i]), int(d["weather_code"][i])
            most = max(most, (rain, code))
            said.append(f"{t:%A}: {extras.SKY.get(code, 'mixed')}, {degrees(float(d['temperature_2m_min'][i]), float(d['temperature_2m_max'][i]))}, {chance(rain, code)}, "
                        f"wind up to {float(d['wind_speed_10m_max'][i]):.0f} knots, gusting {float(d['wind_gusts_10m_max'][i]):.0f}.")
        return (likely(*most) if m["rain"] else "") + " ".join(said) if said else None
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return "I can't reach the forecast."


def degrees(low: float, high: float) -> str:
    return f"{low:.0f} degrees" if round(low) == round(high) else f"{low:.0f} to {high:.0f} degrees"


def chance(rain: float, code: int = 0) -> str:
    return "no rain expected" if rain < 15 and code < 51 else f"a {rain:.0f} percent chance of rain"


def likely(rain: float, code: int = 0) -> str:
    return "Most likely. " if rain >= 70 else "It might. " if rain >= WET else "A small chance. " if rain >= 15 or code >= 51 else "Not by the forecast. "


def clock(when: datetime, now: datetime) -> str:
    return f"{when.hour % 12 or 12} {'a.m.' if when.hour < 12 else 'p.m.'}{'' if when.date() == now.date() else ' tomorrow' if (when.date() - now.date()).days == 1 else f' on {when:%A}'}"


def lasted(seconds: float) -> str:
    seconds = round(seconds)
    parts = [(seconds // 3600, "hour"), (seconds // 60 % 60, "minute"), (seconds % 60, "second")]
    said = [f"{n} {name}{'' if n == 1 else 's'}" for n, name in parts if n]
    return " and ".join(filter(None, (", ".join(said[:-1]), said[-1]))) if said else "no time at all"


def stopwatch(text: str) -> str | None:
    start, stop, ask = (re.fullmatch(way, text) for way in WATCH)
    if start:
        watch[:] = [time.monotonic(), None]
        return "Started."
    if stop and watch[0] is not None:
        watch[:] = [None, time.monotonic() - watch[0]]
        return f"{lasted(watch[1]).capitalize()}."
    if ask and watch[0] is not None:
        return f"{lasted(time.monotonic() - watch[0]).capitalize()} so far."
    if "watch" in text and (stop or ask):
        return "It isn't running." if watch[1] is None else f"It's stopped, at {lasted(watch[1])}."
    return None


def neat(value: float) -> str:
    value = round(value, 2)
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}".rstrip("0")


def hear(heard: str, battery: str = "", now: datetime | None = None) -> str | None:
    """What to say at once, or None if it's one for Claude."""
    now = now or datetime.now()
    text = tidy(heard)[0]
    if re.fullmatch(TIME, text):
        hour = now.hour % 12 or 12
        minutes = f":{now.minute:02d}" if now.minute else " o'clock"
        when = "" if 8 <= now.hour < 22 else " in the morning" if now.hour < 12 else " at night"
        return f"It's {hour}{minutes}{when}."
    if re.fullmatch(DATE, text):
        return f"It's {now:%A}, the {ordinal(now.day)} of {now:%B}."
    if re.fullmatch(BATTERY, text) and battery:
        return battery.replace("You are on your", "I'm on my").replace("Your battery is", "My battery is")
    if re.fullmatch(WEATHER, text):
        return extras.today() or None
    if sky := skies(text, now):
        return sky
    if re.fullmatch(HELP, text):
        return CAN_DO
    if COLLEGE and re.fullmatch(MY_COLLEGE, text):
        return f"{COLLEGE}."
    if m := re.fullmatch(SUN, text):
        tomorrow = "tomorrow" in text
        rise, fall = sun_times(now.date() + timedelta(days=tomorrow))
        rising = any(word in m["which"] for word in ("ris", "up", "bright"))
        if rising and not tomorrow and now > rise:  # he means the next one, unless he said today
            if "today" not in text:
                rise, tomorrow = sun_times(now.date() + timedelta(days=1))[0], True
        when = rise if rising else fall
        past = when < now
        what = ("The sun came up" if past else "The sun comes up") if rising else ("The sun set" if past else "The sun sets")
        return f"{what} at {when.hour % 12 or 12}:{when.minute:02d}{' tomorrow' if tomorrow else ''}." + (" It's properly dark about 40 minutes later." if "dark" in m["which"] else "")
    if m := re.fullmatch(WHAT_DATE, text):
        what = re.sub(r"^(on|this) ", "", m["what"])
        found = (now.date() + timedelta(days=1), "") if what == "tomorrow" else day_named(what, now.date())
        return f"{found[0]:%A}, the {ordinal(found[0].day)} of {found[0]:%B}." if found else None
    if re.fullmatch(r"what day is( it)? tomorrow", text):
        return f"{now + timedelta(days=1):%A}."
    if (m := re.fullmatch(WHICH_DAY, text)) and (found := day_named(m["what"] or m["what2"], now.date())) and (m["what"] or m["what2"]) not in WEEKDAYS:
        return f"{found[1]} is today." if found[0] == now.date() else f"{found[1][0].upper()}{found[1][1:]} is a {found[0]:%A}."
    if done := stopwatch(text) or convert(text):
        return done
    if bill := split_bill(heard):
        return bill
    if m := re.fullmatch(SPLIT, text):
        a, b, coin = number(m["a"] or m["a2"]), number(m["b"] or m["b2"]), m["coin"] or m["coin2"]
        if a is not None and b and b == int(b):
            each = a / b
            return f"{f'{each:,.2f}' if coin and each != int(each) else neat(each)}{' ' + coin.removesuffix('s') if coin and coin.startswith('euro') else ' ' + coin if coin else ''} each."
    if re.fullmatch(COIN, text):
        return random.choice(("Heads.", "Tails."))
    if m := re.fullmatch(DIE, text):
        rolls = [random.randint(1, 6) for _ in range(2 if m[2] in ("two", "2", "some") else 1)]
        return f"{rolls[0]}." if len(rolls) == 1 else f"{rolls[0]} and {rolls[1]}. That's {sum(rolls)}."
    if m := re.fullmatch(PICK, text):
        a, b = number(m["a"]), number(m["b"])
        return None if a is None or b is None or a != int(a) or b != int(b) else f"{random.randint(int(min(a, b)), int(max(a, b)))}."
    if m := re.fullmatch(ROOT, text):
        a = number(m["a"] or m["b"])
        if a is None:
            return None
        if m["power"]:
            return f"{neat(a ** (2 if m['power'] == 'squared' else 3))}."
        root = a ** (1 / 2 if m["root"] == "square root" else 1 / 3)
        return f"{'' if abs(root - round(root)) < 1e-9 else 'About '}{neat(root)}."
    if m := re.fullmatch(UNTIL, text):
        found = day_named(m["what"], now.date())
        if found:
            days = (found[0] - now.date()).days
            if "weeks" in text and days >= 14:
                weeks, odd = divmod(days, 7)
                return f"{weeks} weeks{f' and {many(odd, "day")}' if odd else ''} until {found[1]}."
            return f"That's today." if days == 0 else f"One day. {found[1]} is tomorrow." if days == 1 else f"{days} days until {found[1]}."
    # his words for sums keep their signs, which tidy() drops
    plain = re.sub(r"^\W*(hey |jarvis |okay |so |and )*|[?!.]*\s*(please|jarvis)?[?!.]*$", "", heard.lower().replace("\u2019", "'").replace("×", "x").replace("÷", "/")).replace(", ", " ")
    plain = re.sub(r"(?<=\d)\s*([-+x*/])\s*(?=\d)", r" \1 ", plain).replace("%", " % ")
    plain = re.sub(r" (equals?|is)$", "", " ".join(plain.split()))
    asked, bare = re.search(ASKS, plain), re.sub(ASKS, "", plain)
    if m := re.fullmatch(r"(?:an? |one )?(half|third|quarter|fifth|tenth) of (.+)|(two thirds|three quarters) of (.+)", bare):  # "a third of 90"
        share = {"half": 1 / 2, "third": 1 / 3, "quarter": 1 / 4, "fifth": 1 / 5, "tenth": 1 / 10, "two thirds": 2 / 3, "three quarters": 3 / 4}[m[1] or m[3]]
        whole = number(m[2] or m[4])
        return None if whole is None else f"{neat(round(whole * share, 6))}."
    if m := re.fullmatch(r"(.+?) ?(?:percent|per cent|%) (?:off|discount (?:on|off)|less than) (.+)", bare):  # "what's 20 percent off 60"
        off, price = number(m[1].strip()), number(re.sub(r"[€£$]| euros?$| pounds?$| quid$", "", m[2]))
        return None if off is None or price is None or not 0 <= off <= 100 else f"{neat(round(price * (100 - off) / 100, 2))}."
    for kind, signs in enumerate(SIGNS):
        for m in re.finditer(rf"(?<= )({signs})(?= )", bare):
            a, b = number(bare[:m.start()]), number(bare[m.end():])
            if a is None or b is None or kind == 5 and not asked:
                continue
            if kind == 4 and b == 0:
                return "You can't divide by zero."
            return neat((a * b / 100, a + b, a - b, a * b, a / b if b else 0, a + b)[kind]) + "."
    return None


if __name__ == "__main__":
    for phrase in ("When is sunset?", "what time does it get dark", "when's sunrise tomorrow", "what time does the sun set", "What day is New Year's Day?", "what day is the 14th of March", "when is Easter", "what's the date tomorrow", "what's the date on Friday",
                   "how many grams in an ounce", "how many pounds is 80 kilos", "Convert 5 miles to kilometres", "what's 15 knots in kilometres per hour", "what's 20 degrees celsius in fahrenheit", "how many ml in a pint", "how many minutes in three hours",
                   "how many days in a week", "how many people are in London", "how many emails are in my inbox", "what's 6 foot in metres", "how many feet in 2 nautical miles", "split 48 euro between 3 people", "50 euro split 3 ways", "what's 100 divided between 4 people",
                   "start a stopwatch", "how's the stopwatch", "stop the stopwatch", "how long has it been", "what can you do?", "help me focus for an hour", "how many weeks in 100 days", "what day is my exam", "when is Christmas", "what's in the news",
                   "What time is it?", "what's the time", "What day is it today?", "what's the date?", "how's your battery", "How's the weather?", "do I need a coat today", "Will it rain today?",
                   "what's the weather in Leeds", "what's the weather tomorrow", "flip a coin", "roll two dice", "pick a number between one and ten", "How many days until Christmas?", "how long until the 14th of March",
                   "how many days till Friday", "how long until my exam", "What's 17 times 23?", "what's 15% of 80", "what is fifteen percent of eighty", "144 divided by 12", "what's 2.5 x 4", "a hundred and five plus three hundred",
                   "what is two thousand minus fifty", "seven over zero", "what's rock and roll", "what's black and white", "what time is my lecture", "what's the date of the party", "what's one plus one, jarvis?",
                   "how are you", "what's 5 and 6", "how much battery do you have left", "are you charging", "who is over fifty", "what's 1,200 and 35", "what is minus four times three", "ten percent of a hundred and fifty", "how much is 3 plus 4 plus 5", "what's on today", "is it cold in Norway", "5-3"):
        print(f"{phrase!r:46} {hear(phrase, 'You are on your charger, and full.')}")
