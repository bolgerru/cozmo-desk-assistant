"""Says what's next in the owner's calendar 15 minutes before it starts (owner asked). Only while a listener is running.

Every half hour a separate Claude run with one tool, list_events, looks up today and tomorrow. What gets said is made here from the calendar's
own answer, never from Claude's words, and event titles go nowhere but his voice. Invites the owner hasn't accepted are left out, so a
stranger can't make Cozmo talk.

Check:  .venv\\Scripts\\python.exe jarvis_calendar.py    (one real look-up, says nothing aloud)
"""

import json
import re
import subprocess
import tempfile
import threading
import time
from datetime import date, datetime, timedelta

from jarvis_tools import CALENDAR, claude_args, claude_env

BEFORE_S = 15 * 60
EVERY_S = 30 * 60
TOOL = CALENDAR + "list_events"


def plain(title: str) -> str:
    """A title fit to say aloud: no links, no odd characters, not too long."""
    title = re.sub(r"https?://\S+|www\.\S+", " ", str(title))
    title = " ".join("".join(c if c.isalnum() or c in " '&,.:-/" else " " for c in title).split())
    return title if len(title) <= 80 else title[:80].rsplit(" ", 1)[0]


def wanted(e: dict) -> bool:
    """Not cancelled or declined, and either the owner's own or an invite they have accepted."""
    if e.get("status") == "cancelled":
        return False
    mine = next((a.get("responseStatus") for a in e.get("attendees") or [] if a.get("self")), None)
    own = (e.get("organizer") or {}).get("self") or (e.get("creator") or {}).get("self")
    mine = str(mine).lower()
    return mine != "declined" and bool(own or mine in ("accepted", "tentative"))


def whole_days(events: list) -> list[tuple[date, str]]:
    """(day, title) for each day of each all-day event, for the morning."""
    found = []
    for e in events:
        try:
            if "date" not in e["start"] or not wanted(e):
                continue
            first = date.fromisoformat(e["start"]["date"])
            last = date.fromisoformat((e.get("end") or {}).get("date") or e["start"]["date"])  # the day after it ends
            for i in range(max(1, min(60, (last - first).days))):
                found.append((first + timedelta(days=i), plain(e.get("summary") or "") or "something with no name"))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return found


def coming(events: list) -> list[tuple[float, str, str]]:
    """(when it starts, its title, what to know it by) for the ones worth saying."""
    found = []
    for e in events:
        try:
            if "dateTime" not in e["start"] or not wanted(e):  # all-day ones have no time to warn about
                continue
            when = datetime.fromisoformat(e["start"]["dateTime"]).timestamp()
            found.append((when, plain(e.get("summary") or "") or "something with no name", f"{e['id']} {when:.0f}"))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return sorted(found)


def spans(events: list) -> dict[str, tuple[float, float, str]]:
    """{what to know it by: (start, end, title)}, for asking how something went."""
    ends = {}
    for e in events:
        try:
            ends[e["id"]] = datetime.fromisoformat(e["end"]["dateTime"]).timestamp()
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return {key: (when, max(when, ends.get(key.rsplit(" ", 1)[0], when + 3600)), title) for when, title, key in coming(events)}


def read_events(out: str) -> list | None:
    """The calendar's own answer from the run's output, or None if there wasn't one."""
    asked, events = set(), None
    for line in out.splitlines():
        try:
            content = json.loads(line)["message"]["content"]
            for part in content if isinstance(content, list) else []:
                if part.get("type") == "tool_use" and part.get("name") == TOOL:
                    asked.add(part["id"])
                elif part.get("type") == "tool_result" and part.get("tool_use_id") in asked and not part.get("is_error"):
                    text = part["content"]
                    text = text if isinstance(text, str) else "".join(p.get("text", "") for p in text)
                    answer = json.loads(text)
                    if isinstance(answer, dict):  # an empty calendar may leave "events" out
                        events = (events or []) + list(answer.get("events") or [])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return events


def look_up(claude: str, since: float | None = None) -> list | None:
    now = datetime.now().astimezone()
    first = datetime.fromtimestamp(since).astimezone() if since else now
    last = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)  # to the end of tomorrow, for "what's on tomorrow?" and good night
    times = [t.isoformat(timespec="seconds") for t in (first, last)]
    prompt = f"Call list_events exactly once with startTime {times[0]} and endTime {times[1]}, and nothing else. Then reply only: done"
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            done = subprocess.run([claude, "-p", "--model", "haiku", "--no-session-persistence", "--verbose", "--output-format", "stream-json",
                                   *claude_args(only=TOOL, blackboard=False)], input=prompt, cwd=empty, env=claude_env(), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=90)
        return read_events(done.stdout)
    except (OSError, subprocess.TimeoutExpired):
        return None


class Coming:
    def __init__(self, find_claude, look=look_up):
        self.find_claude, self.look = find_claude, look
        self.events, self.said, self.next_look, self.looking = [], set(), 0.0, False
        self.whole, self.read = [], 0.0  # all-day ones, and when the calendar was last read
        self.recent, self.first_read = {}, float("inf")  # those of the last day and a half too, and since when he has been keeping them

    def learn(self, events: list | None) -> None:
        if events is not None:
            kept = {k: v for k, v in self.recent.items() if time.time() - 36 * 3600 < v[1] and v[0] < time.time()}  # one still to come may have been moved or dropped
            self.recent = {**kept, **spans(events)}

    def refresh(self) -> None:
        try:
            events = self.look(self.find_claude())
            if events is None:  # keep what he knew, and try again sooner
                print("The calendar couldn't be read for reminders. He'll try again in 5 minutes.", flush=True)
                self.next_look = time.time() + 300
            else:
                self.events, self.whole, self.read = coming(events), whole_days(events), time.time()
                self.learn(events)
                self.first_read = min(self.first_read, self.read)
        finally:
            self.looking = False

    def keep_up(self) -> None:
        """Look again if it's time to. Never waits, and says nothing."""
        now = time.time()
        if now >= self.next_look and not self.looking:
            self.looking, self.next_look = True, now + EVERY_S
            threading.Thread(target=self.refresh, daemon=True).start()

    def fresh(self, wait: float = 0.0) -> bool:
        """Whether what he knows is recent. wait: how long to hang on for a look-up, for when somebody asked."""
        end = time.time() + wait
        if wait and time.time() - self.read > 2 * EVERY_S:
            self.next_look = 0.0
            self.keep_up()
            while self.looking and time.time() < end:
                time.sleep(0.1)
        return time.time() - self.read <= 2 * EVERY_S

    def due(self) -> str | None:
        """What to say now, if something starts within 15 minutes. Each is given once. Never waits: looking up is done behind."""
        now = time.time()
        self.keep_up()
        soon = [(w, t, k) for w, t, k in self.events if 0 < w - now <= BEFORE_S and k not in self.said]
        if not soon:
            return None
        self.said |= {k for _, _, k in soon}
        lines = []
        for when, title, _ in soon:
            minutes = max(1, round((when - now) / 60))
            lines.append(f"{title} starts in {minutes} minute{'' if minutes == 1 else 's'}.")
        return "Heads up. " + " ".join(lines)


if __name__ == "__main__":
    from cozmo_listen import find_claude
    got = look_up(find_claude())
    if got is None:
        raise SystemExit("FAIL: the calendar couldn't be read.")
    timed = coming(got)
    print(f"Read {len(got)} until the end of tomorrow, {len(timed)} with a time to warn about.")
    for when, title, _ in timed:
        print(f"  {datetime.fromtimestamp(when - BEFORE_S):%H:%M} he'd say: {title}")
