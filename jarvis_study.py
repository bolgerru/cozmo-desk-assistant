"""Study sessions: "help me focus for 50 minutes", "start a pomodoro", "study maths for two hours", "stop studying", "how much have I studied today?"

Part of cozmo_listen.py and cozmo_alive.py. Fixed rules on what the mic heard, so nothing here uses Claude. During a session he stays on his charger
and keeps quiet, apart from the breaks, timers, calendar warnings, and answering when he's called. Finished time is kept in study.jsonl (private, local only).
Run it alone to see how it understands a list of phrases.
"""

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import jarvis_extras as extras
from jarvis_rest import tidy

HERE = Path(__file__).resolve().parent
SAVED, LOG = HERE / "jarvis_study.json", HERE / "study.jsonl"
SHORT, LONG = (25 * 60, 5 * 60), (50 * 60, 10 * 60)  # work and break. The long ones are for an hour and a quarter or more
LEAST_S = 5 * 60  # less than this isn't worth writing down
AGAIN_S = 20 * 60  # how long afterwards "another one" still means a session

KIND = r"(focus(ing)?|stud(y|ying)|pomodoros?|revis(e|ion|ing)|homework|deep work|concentrat(e|ing))"
START = (rf"(?P<verb>(start|begin|do|set|run|let's( do| start| begin)?|help me( to)?|time to|(i|and) (need|want|have) to( do)?|i'm (going to|about to)|i'm) )?((a|my|some|another|the) )?"
         rf"(?P<kind>{KIND})(?P<mode> (session|mode|time|timer|block|round))?( (on |for |some |my )?(?P<what>(?!for\b|on\b)[a-z][a-z' ]*?))?( for (?P<long>.+))?")
STOP = rf"(stop|end|finish|cancel|quit|leave)( the| my| this)? ({KIND}( session| mode| timer| block)?|session)|(i'm|i am) (done|finished)( with)?( {KIND})|(i'm|i am) (done|finished) for (today|now)"
LEFT = r".*\bhow (long|much( time)?|many minutes)\b.*\b(left|to go|remaining|(till|until|before) (the|my|a) (next )?(break|end))\b.*|when('s| is) (the|my) (next )?break"
TOTAL = r"how (much|long|many (hours|minutes)) (have i|did i|i've|i have) (been )?(stud(y|ied|ying)|focus(ed|ing)?|work(ed|ing)?|revis(e|ed|ing)|done)( for)?( (?P<when>today|yesterday|this week|so far( today)?))?"
SUBJECTS = r"what (have i|did i|i've) (been )?(stud(y|ied|ying)|focus(ed|ing)? on|work(ed|ing)? on|revis(e|ed|ing))( (?P<when>today|yesterday|this week|so far( today)?))?|(show me |what's |how's )?my stud(y|ying) (this week|so far)"
LONG_FIRST = re.compile(rf"\b(?:an? )?(?P<n>(?:\d+|[a-z]+(?:[ -](?!an?\b)[a-z]+)?)[ -](?:minute|hour)s?)(?: long)? (?P<k>{KIND})( session| block| round| timer)?\b")  # "a 25 minute focus session"
ROUNDS = re.compile(r"(?: with| of| for)? (?P<n>\d|one|two|three|four|five|six|seven|eight) (?:rounds?|pomodoros?|sessions?)\b")
MORE = r"(another|one more)( one| round| session| block)?|(go |do that |do it )?again|same again"
NOT_A_SUBJECT = {"now", "please", "today", "tonight", "a bit", "a while", "it", "this", "that", "me", "you", "hard", "time", "group", "room", "abroad"}


class Study:
    """rest: his quiet time, from jarvis_rest.py, which keeps him on his charger."""

    def __init__(self, rest, path: Path | None = SAVED, log: Path | None = LOG, now=time.time):
        self.rest, self.path, self.log, self.now = rest, path, log, now
        self.plan: list = []  # [("work" or "break", when it ends), ...], the one going on first
        self.what, self.since, self.last = "", 0.0, None
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
            self.plan = [(str(k), float(t)) for k, t in got["plan"]]
            self.what, self.since = str(got["what"]), float(got["since"])
        except (AttributeError, OSError, ValueError, TypeError, KeyError):
            pass

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps({"plan": self.plan, "what": self.what, "since": self.since}), encoding="utf-8")

    @property
    def on(self) -> bool:
        return bool(self.plan)

    # What he did.
    def note(self, seconds: float) -> None:
        if seconds >= LEAST_S and self.log:
            with open(self.log, "a", encoding="utf-8") as log:
                log.write(json.dumps({"at": round(self.now()), "minutes": round(seconds / 60), "what": self.what}) + "\n")

    def done(self, first: datetime, last: datetime | None = None) -> float:
        """Seconds of work written down from one time to another."""
        total = 0.0
        try:
            for line in self.log.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if first.timestamp() <= row["at"] and (last is None or row["at"] < last.timestamp()):
                    total += row["minutes"] * 60
        except (AttributeError, OSError, ValueError, KeyError):
            pass
        return total

    def midnight(self) -> datetime:
        return datetime.fromtimestamp(self.now()).replace(hour=0, minute=0, second=0, microsecond=0)

    # Starting and stopping.
    def start(self, blocks: int, work: float, pause: float, what: str) -> str:
        if self.on:
            self.stop()
        now, self.plan = self.now(), []
        self.what, self.since, self.last = what, now, (blocks, work, pause, what)
        for i in range(blocks):
            now += work
            self.plan.append(("work", now))
            if i < blocks - 1:
                now += pause
                self.plan.append(("break", now))
        self.rest.begin("quiet", now + 90)  # a little longer, so that he says it's over before he comes out
        self.save()
        of = f" of {what}" if what else ""
        if blocks == 1:
            return f"Okay, {extras.spoken_length(work)}{of}, starting now. I'll keep quiet."
        return f"Okay, {blocks} rounds of {extras.spoken_length(work)}{of}, with {extras.spoken_length(pause)} off in between. Starting now."

    def stop(self) -> float:
        """How long he'd worked in the round going on, in seconds."""
        worked = max(0.0, self.now() - self.since) if self.plan and self.plan[0][0] == "work" else 0.0
        self.note(worked)
        self.plan = []
        self.save()
        return worked

    def hear(self, heard: str) -> tuple[str, str] | None:
        """What it means for him ("rest", "wake" or "wait", as in jarvis_rest.py) and what to say. None if it was about something else."""
        text, _ = tidy(extras.quarters(heard))
        if re.fullmatch(TOTAL, text):
            when = re.fullmatch(TOTAL, text)["when"] or "today"
            if "done" in text and not self.on and not self.done(self.midnight() - timedelta(days=7)):
                return None  # "how much have I done" could be about anything
            return "wait", self.total(when)
        if m := re.fullmatch(SUBJECTS, text):
            return "wait", self.subjects("this week" if "this week" in text else m["when"] or "today")
        if self.on:
            if re.fullmatch(STOP, text):
                self.stop()
                self.rest.end()
                return "wake", "Okay, session over. " + self.total("today")
            if re.fullmatch(LEFT, text):
                kind, end = self.plan[0]
                left = extras.spoken_length(max(60, round((end - self.now()) / 60) * 60))
                return "wait", f"{left} left of your break." if kind == "break" else f"{left} to go" + (", then a break." if len(self.plan) > 1 else ".")
        if self.last and not self.on and self.now() - self.since < AGAIN_S and re.fullmatch(MORE, text):
            return "rest", self.start(*self.last)
        text = LONG_FIRST.sub(lambda m: f"a {m['k']} session for {m['n'].replace('-', ' ')}", text)
        text = re.sub(r"\b(\d|two|three|four|five|six|seven|eight) (?:pomodoros|rounds of (?:pomodoros?|study(?:ing)?|focus))\b", r"a pomodoro with \1 rounds", text)
        rounds = ROUNDS.search(text)
        if rounds and (m := re.fullmatch(START, bare := (text[:rounds.start()] + text[rounds.end():]).strip())):
            text = bare
        else:
            rounds, m = None, re.fullmatch(START, text)
        if not m:
            return None
        got = extras.length(m["long"]) if m["long"] else None
        what = (m["what"] or "").strip()
        if not m["long"] and (found := extras.length(what)):  # "study for an hour": no figure, so it was taken for the subject
            got, what = found, re.sub(r"\s*(for )?" + re.escape(found[1]) + r"(\s+on\b)?\s*", " ", what).strip()
        if m["long"] and not got:
            if what or not re.fullmatch(r"(a (little )?(bit|while)|my exams?|[a-z' ]{3,30})", m["long"]):
                return None
            what = "" if re.match(r"(a|now)\b", m["long"]) else re.sub(r"^my ", "", m["long"])
        what = "" if what in NOT_A_SUBJECT else re.sub(r"^my ", "", what)
        if len(what.split()) > 4 or not (got or m["mode"] or "pomodoro" in m["kind"] or (m["verb"] and re.match(r"start|begin|help me|let's|time to", m["verb"]))):
            return None  # "I'm studying" is only him saying so
        if rounds:
            return "rest", self.start(max(1, min(8, int(extras.number(rounds["n"])))), *((got[0], SHORT[1]) if got and 300 <= got[0] <= 5400 else SHORT), what)
        if not got:
            many = 4 if "pomodoro" in m["kind"] else 1
            return "rest", self.start(many, *SHORT, what)
        seconds = got[0]
        if not 300 <= seconds <= 8 * 3600:
            return "wait", "I can do anything from five minutes to eight hours."
        if seconds < 75 * 60:
            return "rest", self.start(1, seconds, 0, what)
        return "rest", self.start(max(2, round((seconds + LONG[1]) / sum(LONG))), *LONG, what)

    def subjects(self, when: str) -> str:
        """The total, then how it was split up, the most first."""
        start = self.midnight()
        first, last = (start - timedelta(days=1), start) if when == "yesterday" else (start - timedelta(days=start.weekday()), None) if when == "this week" else (start, None)
        spent = {}
        try:
            for line in self.log.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if first.timestamp() <= row["at"] and (last is None or row["at"] < last.timestamp()):
                    spent[row["what"]] = spent.get(row["what"], 0) + row["minutes"]
        except (AttributeError, OSError, ValueError, KeyError):
            pass
        named = sorted(((m, w) for w, m in spent.items() if w), reverse=True)
        said = [f"{extras.spoken_length(m * 60)} of {w}" for m, w in named[:4]]
        rest = sum(spent.values()) - sum(m for m, _ in named[:4])
        said += [f"{extras.spoken_length(rest * 60)} of other things" if named else ""] if rest else []
        said = [s for s in said if s]
        return self.total(when) + (f" {' and '.join([', '.join(said[:-1]), said[-1]] if len(said) > 1 else said)}." if said else "")

    def total(self, when: str) -> str:
        """How much he has done, in words."""
        start = self.midnight()
        going = max(0.0, self.now() - self.since) if self.plan and self.plan[0][0] == "work" else 0.0
        if when == "yesterday":
            seconds, going = self.done(start - timedelta(days=1), start), 0.0
        elif when == "this week":
            seconds = self.done(start - timedelta(days=start.weekday()))
        else:
            seconds, when = self.done(start), "today"
        seconds = round((seconds + going) / 60) * 60
        return f"{extras.spoken_length(seconds)} of study {when}." if seconds else f"Nothing written down {'for ' if when != 'today' else ''}{when}{' yet' if when != 'yesterday' else ''}."

    # What he says by himself.
    def due(self) -> str | None:
        """What to say now, when a round or a break has just ended."""
        if not self.on:
            return None
        if not self.rest.resting() and self.now() < self.plan[-1][1]:  # told he could come out, so the session is over too
            self.stop()
            return None
        kind, end = self.plan[0]
        if self.now() < end:
            return None
        late = self.now() - end
        if kind == "work":
            self.note(end - self.since)
        self.plan.pop(0)
        self.since = end
        if late > 600:  # the program wasn't running
            while self.plan and self.plan[0][1] < self.now():
                kind, end = self.plan.pop(0)
                if kind == "work":
                    self.note(end - self.since)
                self.since = end
            self.save()
            return None
        self.save()
        if not self.plan:
            self.rest.end()
            return "Time's up, well done. " + self.total("today") + " Say another one if you want to keep going."
        if kind == "work":
            left = sum(k == "work" for k, _ in self.plan)
            return f"Break time. {extras.spoken_length(self.plan[0][1] - end)}, and then {'the last round' if left == 1 else f'{left} rounds to go'}."
        return "Break's over. Back to it" + (f": {self.what}." if self.what else ".")


if __name__ == "__main__":
    from jarvis_rest import Rest

    for phrase in ("Help me focus for 50 minutes.", "Start a pomodoro.", "Study maths for two hours.", "Can you start a focus session?", "Focus mode please.",
                   "Let's study chemistry for an hour and a half", "I need to study for my exam.", "I'm studying.", "Start studying for 45 minutes",
                   "What should I study for my exam?", "How do I focus the camera?", "Study group at five", "Help me study", "stop studying", "do my homework for 30 minutes",
                   "Help me study the history of the Roman empire and its fall", "How much have I studied today?", "How much have I done?", "Focus for 2 minutes"):
        print(f"{phrase:62s} {Study(Rest(None), None, None).hear(phrase)}")
