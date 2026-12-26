"""Keeps what his program prints in run_logs/, one file for each start, so that trouble can be looked into afterwards. Part of cozmo_alive.py, not a script.

Private, this PC only. What was said to him and what he answered are left out: his answers can hold the gist of emails, which strangers write, and
the Claude that repairs him (jarvis_fix.py) reads these files.
"""

import faulthandler
import re
import sys
import time
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "run_logs"
KEEP = 40  # files
MOST = 20_000_000  # letters in one file. After that only the console has them
SPOKEN = re.compile(r"\s*(You:|You, still:|Jarvis:|\(Over him:|Somebody is talking over him:|\(not aloud:|Tool said)")


def cleaned(text: str) -> str:
    """The same, without anybody's words. print() hands over a whole answer at once, so its later lines go too."""
    found = SPOKEN.match(text)
    return f"{found[1]} ..." + ("\n" if text.endswith("\n") else "") if found else text


class Both:
    """Goes on writing to the console, and to the file as well. Trouble with the file never reaches his program."""

    def __init__(self, out, file):
        self.out, self.file, self.fresh, self.still, self.wrote, self.skip = out, file, True, None, 0, False

    def write(self, text: str) -> int:
        self.out.write(text)
        try:
            self.keep(cleaned(text))
        except (OSError, ValueError):
            pass
        return len(text)

    def keep(self, text: str) -> None:
        quiet = re.match(r"\s*\(quiet for \d+ s, at (.*)", text)
        if quiet and quiet[1] == self.still:  # it says so every 30 s, all day long
            self.skip = True
            return
        if self.skip and text == "\n":  # print() sends the end of the line by itself
            self.skip = False
            return
        if text.strip():
            self.still = quiet[1] if quiet else None
        if self.wrote > MOST:
            return
        for line in text.splitlines(keepends=True):
            if self.fresh and line.strip():
                self.file.write(time.strftime("%H:%M:%S "))
            self.file.write(line)
            self.wrote += len(line)
            self.fresh = line.endswith("\n")
        self.file.flush()

    def flush(self) -> None:
        self.out.flush()

    def __getattr__(self, name):  # fileno, encoding, isatty and the rest are the console's
        return getattr(self.out, name)


def start(folder: Path = FOLDER) -> None:
    """From here on, everything this program prints is kept, errors too. If the file can't be made, he runs without it.
    Call it after anything else that takes sys.stdout's place: that may pass answers on in pieces, and then their words can't be told apart."""
    try:
        folder.mkdir(exist_ok=True)
        for old in sorted(folder.glob("*.log"))[:-KEEP]:
            old.unlink(missing_ok=True)
        file = open(folder / time.strftime("%Y-%m-%d_%H%M%S.log"), "a", encoding="utf-8", errors="replace")
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} started: {' '.join(sys.argv[1:])}\n")
        file.flush()
        faulthandler.enable(file=file)  # a crash that ends Python itself is written here, not on the console
    except (OSError, ValueError) as e:
        print(f"(no log is being kept: {e})", flush=True)
        return
    sys.stdout, sys.stderr = Both(sys.stdout, file), Both(sys.stderr, file)
