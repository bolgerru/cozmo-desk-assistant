"""Keeps what was said to him and what he answered, so the owner can read it back in the phone app (owner asked).

Words only, in talk.jsonl on this PC, never the sound. Something he heard but didn't answer, such as the television, isn't kept, and nor is
anything with a code or a password in it.
"""

import json
import os
import re
import threading
import time
from pathlib import Path

from jarvis_notes import SECRET

SAVED = Path(__file__).resolve().with_name("talk.jsonl")
HIDDEN = "(not kept: it had a code or a password in it)"
lock = threading.Lock()
waiting = ""  # what he has heard and not answered yet
told = ""  # an answer from the app that he is about to say, and which is kept already


def fit(text: str) -> str:
    return HIDDEN if SECRET.search(text) and re.search(r"\d", text) else text


def heard(text: str | None) -> None:
    global waiting
    waiting = text or ""


def said(text: str, by: str = "voice", path: Path | None = None) -> None:
    """Write down what he says, with what it answers. Never raises: a full disk mustn't silence him."""
    global waiting, told
    if text == told:
        told = ""
        return
    asked, waiting = waiting, ""
    if by == "voice" and os.environ.get("JARVIS_NO_CARD"):
        return  # a pretend run
    keep(asked, text, by, path)


def keep(asked: str, answer: str, by: str, path: Path | None = None) -> None:
    row = {"at": round(time.time()), "you": fit(asked), "he": fit(answer), "by": by}
    if HIDDEN in (row["you"], row["he"]):
        row["you"], row["he"] = row["you"] and HIDDEN, HIDDEN
    try:
        with lock, open(path or SAVED, "a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"(couldn't keep that: {e})", flush=True)


def latest(most: int = 60, before: float | None = None, path: Path | None = None) -> list[dict]:
    """The last ones, oldest first. before: only those from earlier than this."""
    rows = []
    try:
        for line in (path or SAVED).read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                if before is None or row["at"] < before:
                    rows.append(row)
            except (ValueError, KeyError, TypeError):
                continue
    except OSError:
        pass
    return rows[-most:]
