"""How Cozmo learns from what he does, on this PC alone: no Claude, no internet.

Two things. Everything he tries goes in skills.jsonl with how it went. And where there is more than one sensible way to do something,
choose() picks the way that has worked best, trying the others now and then in case they are better, so each try teaches him something.
It only ever picks from the values written in the code, all of them safe: it can't invent a move, or loosen a stop at an edge.
What it can't do is work out why something new went wrong. That still takes somebody reading the log.

Run it alone to see what he has learned.
"""

import json
import random
import threading
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS, PRACTICE = HERE / "skills.jsonl", HERE / "practice.jsonl"
RECENT = 30  # tries of each way that count. Older ones may be from before something was fixed
HEAD_START = 4.0  # how many good tries the usual way is credited with, so one bad go doesn't put him off it


class Learner:
    def __init__(self, path: Path | None = SKILLS, rng=random):
        self.path, self.rng, self.lock = path, rng, threading.Lock()
        self.ways = defaultdict(list)  # (skill, way) -> [(worked, seconds)]
        for row in read(path):
            if row.get("way") is not None:
                self.ways[row["name"], str(row["way"])].append((bool(row["worked"]), row.get("took")))

    def choose(self, name: str, options: tuple, worth: tuple = ()):
        """One of these ways to do something. The first is the usual one. Each is judged by a random draw from how good it may be
        (Thompson sampling), so a way that keeps failing dies out and one he knows little about still gets a go.
        worth: how much a success each way is worth, such as more for a quicker one."""
        best, most = options[0], -1.0
        for i, way in enumerate(options):
            tries = self.ways[name, str(way)][-RECENT:]
            good = sum(w for w, _ in tries)
            draw = self.rng.betavariate(1 + good + (HEAD_START if i == 0 else 0.5), 1 + len(tries) - good + (0.5 if i == 0 else 0.5))
            draw *= worth[i] if worth else 1.0
            if draw > most:
                best, most = way, draw
        return best

    def note(self, name: str, worked: bool, way=None, took: float | None = None, **more) -> None:
        """Write down how something went. Never lets a full disk or the like stop him."""
        row = {"at": round(time.time()), "name": name, "worked": bool(worked)}
        if way is not None:
            row["way"] = way
        if took is not None:
            row["took"] = round(took, 1)
        row.update(more)
        with self.lock:
            if way is not None:
                self.ways[name, str(way)].append((bool(worked), took))
            if self.path:
                try:
                    with open(self.path, "a", encoding="utf-8") as log:
                        log.write(json.dumps(row) + "\n")
                except OSError as e:
                    print(f"(couldn't write down how that went: {e})", flush=True)


def read(path: Path | None) -> list[dict]:
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
            if isinstance(row, dict) and "name" in row and "worked" in row:
                rows.append(row)
        except ValueError:
            pass  # a line cut short when he was switched off
    return rows


learner = Learner()


def main() -> None:
    names = defaultdict(list)
    for row in read(PRACTICE) + read(SKILLS):
        names[row["name"]].append(row)
    if not names:
        print("Nothing yet.")
    for name, rows in sorted(names.items(), key=lambda i: -len(i[1])):
        last = rows[-10:]
        took = [r["took"] for r in rows if r["worked"] and r.get("took")]
        print(f"{name:14} {len(rows):4} tries, {100 * sum(r['worked'] for r in rows) / len(rows):3.0f}% worked, last {len(last)}: "
              f"{100 * sum(r['worked'] for r in last) / len(last):3.0f}%" + (f", quickest {min(took):.0f} s" if took else ""))
        ways = defaultdict(list)
        for r in rows:
            if r.get("way") is not None:
                ways[r["way"]].append(r["worked"])
        for way, went in ways.items():
            print(f"      {way!s:10} {sum(went)} of {len(went)}")


if __name__ == "__main__":
    main()
