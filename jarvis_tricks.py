"""What he says when asked what he has learned: "what new tricks have you learned?", "are you getting better?", "how good are you at stacking?"
And about his own day: "what have you been up to?", "how was your day?", "did you get stuck?"

Part of cozmo_listen.py. Fixed rules on what the mic heard, and every figure comes from his own logs (practice.jsonl and skills.jsonl), so nothing
here uses Claude and he can't make anything up (the owner asked for this).
Run it alone to hear, in print, what he would say now.
"""

import json
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import cozmo_learn
import jarvis_fix

HERE = Path(__file__).resolve().parent
TOLD = HERE / "tricks_told.json"  # when he was last asked, so "new" means new to the owner
# How to say each one: (doing it, a thing he does)
WORDS = {"stack": "stacking blocks", "unstack": "taking a stack apart", "pick up": "picking up a block", "weights": "lifting weights", "chinups": "doing chin-ups", "deliver": "delivering a block",
         "nudge": "nudging a block along", "peekaboo": "peekaboo", "guard": "guarding a block", "compare": "comparing two blocks", "build": "building a tower",
         "flip": "flipping a block over", "sneak": "sneaking up on a block", "patrol": "inspecting a block from all sides", "doughnut": "driving in circles", "eight": "driving a figure of eight",
         "sprint": "racing against the clock", "roll": "rolling a block"}
NEWS = re.compile(r"\W*((hey|so|and) )?(what('s| is) new( with you)?|(is there )?anything new( with you)?|what can you do now)\W*", re.IGNORECASE)  # could mean messages too
ASKED = re.compile(r"\b(what|which|any|tell me|show me|list)\b.*\b(tricks?|skills?|moves?)\b|\bwhat\b.*\b(have|did|'ve) you (just |been )?(learn(ed|t|ing)?|practi[sc](ed|ing)|got better at)\b"
                   r"|\b(learn(ed|t)?) (anything|something)( new)?\b|\bare you (getting|any) better\b|\bwhat are you (good|bad|best|worst) at\b", re.IGNORECASE)
ONE = re.compile(r"\bhow (good|bad|well|often)\b.*\b(you|your)\b", re.IGNORECASE)
NAMES = {"unstack": r"unstack|take?(ing)? .*(stack|apart|off)", "stack": r"\bstack", "pick up": r"pick|lift(ing)?( up)? (a |the )?block|grab", "roll": r"\broll", "flip": r"flip",
         "nudge": r"nudg|push", "weights": r"weight", "chinups": r"(chin|pull)\W?ups?", "build": r"build|tower", "deliver": r"deliver", "sneak": r"sneak"}
MY_DAY = re.compile(r"\bwhat(('ve| have) you| you('ve)?) been (up to|doing)\b|\bwhat did you (do|get up to)\b|\bhow('s| was| is|'s been) your (day|morning|afternoon|evening)\b"
                    r"|\b(did|have) you (get|got|gotten|been) (stuck|lost)\b|\bdid you (have (fun|a good (day|time))|behave|miss me)\b", re.IGNORECASE)
BATTERY, STATE = HERE / "battery.jsonl", HERE / "alive_state.json"
NEW_DAY = 5  # the hour
STUCK = (("edge", "I found an edge where there shouldn't be one"), ("tilt", "I ended up on a slope"), ("bump", "I kept bumping into something"),
         ("picked up", "somebody picked me up"), ("isn't on his charger", "I wasn't on my charger any more"), ("reporting", "I lost my connection"))
LATELY = 10  # tries that count as "now"
ENOUGH = 3


def rows() -> dict[str, list[dict]]:
    found = defaultdict(list)
    for row in cozmo_learn.read(cozmo_learn.PRACTICE) + cozmo_learn.read(cozmo_learn.SKILLS):
        if row["name"] in WORDS:
            found[row["name"]].append(row)
    for tries in found.values():
        tries.sort(key=lambda r: r.get("at", 0))
    return found


def share(tries: list[dict]) -> str:
    good, of = sum(bool(t["worked"]) for t in tries), len(tries)
    return f"{'all' if good == of else good if good else 'none'} of my last {of}"


def joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def one(name: str, tries: list[dict]) -> str:
    if not tries:
        return f"I haven't tried {WORDS[name]} yet."
    text = f"{WORDS[name].capitalize()}: {share(tries[-LATELY:])} worked."
    before = tries[-2 * LATELY:-LATELY]
    if len(before) >= 5:
        was, now = (sum(bool(t["worked"]) for t in part) / len(part) for part in (before, tries[-LATELY:]))
        text += " That's better than before." if now > was + 0.1 else " It used to go better, annoyingly." if now < was - 0.1 else ""
    took = [t["took"] for t in tries if t["worked"] and t.get("took")]
    return text + (f" My quickest is {min(took):.0f} seconds." if took else "")


def told_when() -> float:
    try:
        return float(json.loads(TOLD.read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def everything(since: float) -> str:
    """The new ones first, then what has got better, then what still goes wrong."""
    found = rows()
    if not found:
        return "Nothing yet. I need some practice."
    first = {n: next((t.get("at", 0) for t in tries if t["worked"]), None) for n, tries in found.items()}
    new = [n for n, at in first.items() if at is not None and at > since]
    able = [n for n, at in first.items() if at is not None]
    parts = []
    if since and not new:
        parts.append("No new tricks since you last asked.")
    elif new:
        new.sort(key=lambda n: -first[n])
        parts.append(f"{'New since you last asked' if since else 'So far I have managed'}: {joined([WORDS[n] for n in new[:5]])}"
                     + (f", and {len(new) - 5} more." if len(new) > 5 else "."))
    better = []
    for n in able:
        tries = found[n]
        if len(tries) >= 2 * ENOUGH + 2:
            now, was = tries[-LATELY:], tries[:-LATELY] or tries[:len(tries) // 2]
            gain = sum(bool(t["worked"]) for t in now) / len(now) - sum(bool(t["worked"]) for t in was) / len(was)
            better.append((gain, n))
    if better and max(better)[0] > 0.05:
        n = max(better)[1]
        parts.append(f"I'm getting better at {WORDS[n]}: {share(found[n][-LATELY:])} worked.")
    fresh = [t for tries in found.values() for t in tries if t["worked"] and t.get("took") and t.get("at", 0) > since]
    for n in ("stack", "unstack"):
        took = [(t["took"], t.get("at", 0)) for t in found.get(n, []) if t["worked"] and t.get("took")]
        if len(took) >= ENOUGH and min(took)[1] > since and fresh:
            parts.append(f"My record for {WORDS[n]} is {min(took)[0]:.0f} seconds.")
            break
    bad = [(sum(bool(t["worked"]) for t in tries[-LATELY:]) / len(tries[-LATELY:]), n) for n, tries in found.items() if len(tries) >= ENOUGH]
    if bad and min(bad)[0] < 0.5:
        n = min(bad)[1]
        parts.append(f"I'm still bad at {WORDS[n]}. We don't talk about it.")
    return " ".join(parts) or "Same tricks as before, done slightly better."


def for_how_long(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(1, minutes)} minute{'s' if minutes > 1 else ''}"
    hours, minutes = divmod(5 * round(minutes / 5), 60)
    return f"{hours} hour{'s' if hours > 1 else ''}" + (f" and {minutes} minutes" if minutes else "")


def my_day(now: datetime | None = None) -> str:
    """What he has done since 5 this morning, from his logs."""
    now = now or datetime.now()
    since = (now - timedelta(hours=NEW_DAY)).replace(hour=NEW_DAY, minute=0, second=0, microsecond=0).timestamp()
    trips = {}
    try:
        for line in BATTERY.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                if row["run"] >= since:
                    trips[row["run"]] = max(trips.get(row["run"], 0), row["s"])
            except (ValueError, KeyError, TypeError):
                continue
    except OSError:
        pass
    trips = [s for s in trips.values() if s >= 60]  # shorter ones never got going
    done = Counter(name for name, tries in rows().items() for t in tries if t["worked"] and t.get("at", 0) >= since)
    parts = []
    if trips:
        parts.append(f"I've been out {'once' if len(trips) == 1 else 'twice' if len(trips) == 2 else f'{len(trips)} times'}, for {for_how_long(sum(trips))}{' in all' if len(trips) > 1 else ''}.")
        if done:
            parts.append("Mostly " + joined([WORDS[n] for n, _ in done.most_common(3)]) + ".")
    try:
        when, why = json.loads(STATE.read_text(encoding="utf-8"))["stuck"]
        when = datetime.fromisoformat(when)
        if when.timestamp() >= since:
            said = next((words for key, words in STUCK if key in why), "I lost track of where I was")
            parts.append(f"I got stuck at {when.hour % 12 or 12}:{when.minute:02d}: {said}.")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return " ".join(parts) or "Very little. I've been on my charger, thinking big thoughts."


def hear(text: str, note: bool = True) -> str | None:
    """What to say, or None if he asked about something else."""
    text = text.replace("\u2019", "'")
    if MY_DAY.search(text) and not re.search(r"\babout (my|the)\b|\blearn|\bpracti[sc]", text, re.IGNORECASE):
        return my_day()
    if ONE.search(text):
        for name, pattern in NAMES.items():
            if re.search(pattern, text, re.IGNORECASE):
                return one(name, rows().get(name, []))
    added = " ".join(jarvis_fix.news(told_when())[-3:])  # by a repair session on a quiet day
    if NEWS.fullmatch(text):
        if not added:
            return None  # messages, more likely
    elif not ASKED.search(text) or not re.search(r"\byou\b|\byour\b|\bnew (tricks?|skills?|moves?)\b", text, re.IGNORECASE) or re.search(r"\babout\b", text):
        return None
    said = added or everything(told_when())
    if note:
        try:
            TOLD.write_text(json.dumps({"at": time.time()}), encoding="utf-8")
        except OSError:
            pass
    return said


if __name__ == "__main__":
    for question in ("What new tricks have you learned?", "Are you getting better?", "How good are you at stacking?", "how good are you at unstacking blocks",
                     "how well can you nudge your block", "have you learned anything new", "what have you been practising", "how good is your memory", "what are you good at",
                     "what's the weather", "which move should I play in chess", "what have you learned about my exams", "how often do you take your stack apart", "how good are your grades"):
        print(f"{question!r:46} {hear(question, note=False)}")
    print("\nNext time, with nothing new:", everything(time.time()))
