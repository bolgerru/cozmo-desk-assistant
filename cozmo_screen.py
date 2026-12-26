"""What Cozmo's face shows when there is something worth showing: a live countdown, the stopwatch, reps, and the time on his charger.

The owner asked: "utilise the screen more, like a live countdown when there's a timer". No wheels, head or lift.
Everything else that draws on his face (eyes, the loading ring, his sleeping face) still goes first, for HOLD_S. Then the countdown comes back.
Look at the pictures without him:  .venv\\Scripts\\python.exe cozmo_screen.py     (writes camera_log/screens.png)
"""

import json
import re
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from jarvis_extras import is_timer

WIDE, HIGH = 128, 64  # as it looks. Only every other row is sent
HOLD_S = 1.5  # how long an expression stays before the countdown comes back
ENDED_S = 8  # how long 0:00 blinks once a timer has gone off
REMINDER_S = 3600  # a reminder further off than this isn't counted down
FONTS = ("arialbd.ttf", "DejaVuSans-Bold.ttf")

started = {}  # when each countdown on show was first seen, by when it ends, for its bar


@lru_cache
def font(size: int):
    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def clock(seconds: float) -> str:
    """4:05, or 1:04:05."""
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


@lru_cache(maxsize=64)
def picture(text: str, share: float | None = None, small: str = "", shift: int = 0, battery: bool = False) -> Image.Image:
    """Big text, with a bar under it that is this full (0 to 1), and a few small words beside the bar. battery: a small battery instead of the bar, as
    the owner had to ask what the bar under the time was."""
    big = Image.new("L", (WIDE, HIGH))
    if not text:
        return Image.fromarray(np.array(big)[::2] > 110)
    shape = "".join("0" if c.isdigit() else c for c in text)  # so the digits stay put as they change
    left, top, right, bottom = font(80).getbbox(shape)
    letters = Image.new("L", (right - left + 8, bottom - top + 8))
    ImageDraw.Draw(letters).text((4 - left, 4 - top), text, font=font(80), fill=255)
    room = HIGH - 6 if share is None and not small else HIGH - 20
    scale = min((WIDE - 10) / letters.width, room / letters.height)
    size = round(letters.width * scale), min(room, round(letters.height * scale * 1.5))  # taller than usual, to use the room
    big.paste(letters.resize(size, Image.LANCZOS), ((WIDE - size[0]) // 2 + shift, 2 + (room - size[1]) // 2))
    draw, end = ImageDraw.Draw(big), WIDE - 6
    if small:
        tiny = next((s for s in range(16, 10, -1) if share is not None or draw.textlength(small, font=font(s)) < WIDE - 6), 11)
        wide = draw.textlength(small, font=font(tiny))
        x = (WIDE - wide) / 2 if share is None else WIDE - 5 - wide
        draw.text((x + shift, HIGH - 18 + (16 - tiny) // 2), small, font=font(tiny), fill=255)
        end = int(WIDE - 11 - wide)
    if battery:
        x = WIDE // 2 - 21 + shift
        draw.rectangle((x, HIGH - 16, x + 38, HIGH - 2), outline=255, width=2)
        draw.rectangle((x + 39, HIGH - 12, x + 42, HIGH - 6), fill=255)
        for i in range(max(1, round((share or 0) * 4))):
            draw.rectangle((x + 4 + i * 8, HIGH - 12, x + 10 + i * 8, HIGH - 6), fill=255)
    elif share is not None:
        draw.rectangle((5 + shift, HIGH - 14, end + shift, HIGH - 4), outline=255)  # on even rows, or it isn't sent
        full = round((end - 9) * min(1.0, max(0.0, share)))
        if full > 0:
            draw.rectangle((7 + shift, HIGH - 11, 7 + full + shift, HIGH - 6), fill=255)
    return Image.fromarray(np.array(big)[::2] > 110)


# Told to every Claude that answers him (the owner asked). It only draws: nothing it shows can do anything.
HELP = """

You also have a screen, your face: 128 wide, 64 high, one colour. Use it with nearly every answer: begin your reply with one line, SCREEN and JSON, and put
the spoken answer on the next line. Show the one thing he'd want to read off it: the answer itself if it's a name, place, word, time, number, price, score
or temperature ("Canberra", "8 min"), the items if it's a few things, a yes or no, or a simple drawing if he asks for one or it says more than words. One of these:
SCREEN {"big": "14:30", "small": "dentist"}
SCREEN {"lines": ["Soft 6 min", "Hard 11 min"]}
SCREEN {"big": "72%", "bar": 0.72}
SCREEN {"draw": [["circle", 64, 32, 20], ["disc", 57, 28, 3], ["line", 10, 60, 118, 60], ["box", 4, 4, 40, 30], ["block", 90, 40, 120, 60], ["text", 5, 40, 18, "hi"]]}
big is at most 8 characters, small 14, and lines at most 3 of 14. circle and disc are x, y, radius; line, box and block are corners; text is x, y, height, words.
Everyone in the room can see it, so never passwords, codes, bank details or anything private. The spoken answer must make sense without it, and
doesn't mention it. Leave the line out only for small talk, when something went wrong, and always with LOOK, WEB or ACTION."""


def halved(big: Image.Image) -> Image.Image:
    """For the screen's 32 rows, so that a thin line on an odd row still shows."""
    return Image.fromarray(np.array(big).reshape(HIGH // 2, 2, WIDE).max(1) > 110)


def listed(lines) -> Image.Image:
    big, tall = Image.new("L", (WIDE, HIGH)), HIGH // len(lines)
    for i, line in enumerate(lines):
        size = min(tall, 26)
        while size > 11 and font(size).getlength(line) > WIDE - 4:
            size -= 1
        ImageDraw.Draw(big).text((2, i * tall + tall // 2), line, font=font(size), fill=255, anchor="lm")
    return halved(big)


def drawn(shapes) -> Image.Image:
    big = Image.new("L", (WIDE, HIGH))
    draw = ImageDraw.Draw(big)
    for name, *n in shapes[:60]:
        if name == "text":
            x, y, size, words = n
            draw.text((float(x), float(y)), str(words)[:20], font=font(max(10, min(60, int(size)))), fill=255)
            continue
        n = [max(-200.0, min(300.0, float(v))) for v in n]
        if name in ("circle", "disc"):
            x, y, r = n
            draw.ellipse((x - abs(r), y - abs(r), x + abs(r), y + abs(r)), outline=255, fill=255 if name == "disc" else None, width=3)
        elif name == "line":
            draw.line(n[:4], fill=255, width=3)
        elif name in ("box", "block"):
            a, b, c, d = n
            draw.rectangle((min(a, c), min(b, d), max(a, c), max(b, d)), outline=255, fill=255 if name == "block" else None, width=3)
    return halved(big)


def card(what: dict) -> Image.Image | None:
    """The picture for what Claude (or glance()) asked for, or None if it makes no sense."""
    clean = lambda text, most: " ".join(str(text).split())[:most]
    try:
        if what.get("draw"):
            return drawn(what["draw"])
        if what.get("lines"):
            lines = [line for line in (clean(line, 18) for line in what["lines"][:3]) if line]
            return listed(lines) if lines else None
        big = clean(what.get("big", ""), 12)
        share = None if what.get("bar") is None else float(what["bar"])
        return picture(big, share, clean(what.get("small", ""), 20 if share is None else 6)) if big else None
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        print(f"(nothing he can show: {e})", flush=True)
        return None


def take(reply: str) -> tuple[str, dict | None]:
    """Claude's reply without its SCREEN line, which must never be read aloud, and what was on it."""
    found = re.search(r"^\W*SCREEN\b[\s:]*", reply, re.MULTILINE)
    if not found:
        return reply, None
    after, what = reply[found.end():], None
    try:
        what, end = json.JSONDecoder().raw_decode(after)
        after = after[end:]
    except ValueError:
        after = after.partition("\n")[2]
    return (reply[:found.start()] + after).strip(" `\n"), what if isinstance(what, dict) else None


def glance(answer: str) -> dict | None:
    """The bit of an instant answer worth seeing: the time in "It's 11:08.", all of "42."."""
    text = answer.strip().rstrip(".")
    if found := re.search(r"\b(\d{1,2}:\d\d)( [ap]m)?\b", text):
        return {"big": found[1]}
    if found := re.match(r"On your [\w -]+ list: (.+?)(?:, and \d+ more)?$", text):
        items = re.split(r", (?:and )?| and ", found[1])
        return {"lines": items if len(items) <= 3 else [*items[:2], f"+ {len(items) - 2} more"]}
    if found := re.fullmatch(r"It's (\w+day), the (\d+)\w\w of (\w+)", text):
        return {"big": f"{found[2]} {found[3][:3]}", "small": found[1]}
    if found := re.search(r"\b(\d+) percent", text):
        return {"big": f"{found[1]}%", "bar": int(found[1]) / 100}
    if found := re.search(r"(-?\d+)( to (-?\d+))? degrees", text):
        return {"big": f"{found[1]}{f' to {found[3]}' if found[3] else ''}\u00b0"}
    if found := re.fullmatch(r"(\d+) (days|weeks)\b.* until (.+)", text):
        return {"big": found[1], "small": f"{found[2]} to {found[3]}" if len(found[3]) < 9 else found[2]}
    if len(text) <= 10 and re.search(r"\d", text) or text in ("Heads", "Tails"):
        return {"big": text}
    if len(text) < 60 and (found := re.match(r"(?:About )?([\d,]+(?:\.\d+)?) ([a-z]+)", text)):
        return {"big": found[1], "small": found[2]}
    return None


def left_of(end: float, now: float) -> float:
    """How much of a countdown is left, from 1 to 0."""
    first = started.setdefault(end, now)
    for old in [e for e in started if e < now - 60]:
        del started[old]
    return (end - now) / max(1.0, end - first)


def counting(timers=None, study=None, watch=None):
    """What picture() should draw now, or None if nothing is running. They are jarvis_extras.Timers, jarvis_study.Study and jarvis_quick.watch."""
    now = time.time()
    if timers:
        due = next(((when, what) for when, what in list(timers.waiting) if is_timer(what) or when - now < REMINDER_S), None)
        if timers.ringing or timers.last and 0 <= now - timers.last[1] < ENDED_S:
            return ("0:00", 0.0) if int(now * 2) % 2 else ("",)
        if due:
            return clock(due[0] - now + 0.99), round(left_of(due[0], now), 2)
    if study and study.plan:
        kind, end = study.plan[0]
        return clock(end - now + 0.99), round(left_of(end, now), 2), "break" if kind == "break" else ""
    if watch and watch[0] is not None:
        return clock(time.monotonic() - watch[0]), None
    return None


def full(volts: float) -> float:
    """How full he is, roughly, from what he reads on his charger."""
    return min(1.0, max(0.03, (volts - 3.6) / 1.0))


class Screen:
    """Stands between everything that draws on his face and his face. rest: puts back what he shows otherwise."""

    def __init__(self, cli, what, rest=None):
        self.what, self.raw, self.wipe = what, cli.display_image, cli.clear_screen
        self.shown = None  # the picture that's on it now, so cozmo_faces.py can tell whether that's still his eyes
        self.rest = rest or self.clear
        self.cli, self.other, self.last, self.note = cli, 0.0, None, (None, 0.0)
        cli.display_image, cli.clear_screen = self.theirs, self.cleared
        cli.screen = self  # so that whoever answers him can use it
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def draw(self, image, duration=None) -> None:
        self.shown = image
        self.raw(image, duration)

    def clear(self) -> None:
        self.shown = None
        self.wipe()

    def theirs(self, image, duration=None) -> None:
        """Somebody else is drawing."""
        self.other, self.last = time.monotonic(), None
        if time.monotonic() >= self.note[1]:
            self.draw(image, duration)

    def cleared(self) -> None:
        self.free()
        self.clear()

    def free(self) -> None:
        """Whoever was drawing has finished."""
        self.other, self.last = 0.0, None

    def busy(self) -> bool:
        return self.what() is not None

    def show(self, text: str, seconds: float = 1.6, small: str = "") -> None:
        """Something short, now: "8", "6.6"."""
        self.note = picture(text, None, small), time.monotonic() + seconds

    def hold(self, image, seconds: float) -> None:
        """A picture made already, for this long. Eyes and the like wait."""
        self.note, self.last = (image, time.monotonic() + seconds), None

    def run(self) -> None:
        mine = False
        while not self.done.wait(0.1):
            try:
                image, until = self.note
                if time.monotonic() >= until:
                    image = None
                    if time.monotonic() - self.other > HOLD_S:
                        now = self.what()
                        image = now if isinstance(now, Image.Image) else picture(*(*now, *(None, "")[len(now) - 1:])[:3], int(time.time() / 60) % 3 - 1, *now[4:]) if now else None  # it creeps about, to spare the screen
                        if mine and not now:
                            mine, self.last = False, None
                            self.rest()
                            continue
                if image is None:
                    continue
                data = image.tobytes()
                if data != self.last:
                    self.draw(image)
                    self.last, mine = data, True
            except Exception as e:  # only decoration, so it must never stop him
                print(f"(screen: {e})", flush=True)
                self.done.wait(5)

    def close(self) -> None:
        self.done.set()
        self.cli.screen = None
        self.thread.join(1)
        self.cli.display_image, self.cli.clear_screen = self.raw, self.wipe


class Levels:
    """Moving bars while he listens, as loud as what he hears, so it's plain that he does."""

    def __init__(self, cli, put):
        self.cli, self.put, self.bars, self.count, self.floor = cli, put, [0.0] * 15, 0, 60.0

    def __call__(self, level: float) -> None:
        self.floor = min(max(20.0, self.floor * 1.004), max(20.0, level))
        self.bars = [*self.bars[1:], min(1.0, max(0.0, np.log10(max(1.0, level / self.floor)) / 1.5))]
        self.count += 1
        if self.count % 2 or time.monotonic() < getattr(self.cli, "waking", 0.0):  # his eyes are still opening (cozmo_sleep.py)
            return
        big = Image.new("L", (WIDE, HIGH))
        draw = ImageDraw.Draw(big)
        for i, bar in enumerate(self.bars):
            tall = 2 + round(26 * bar)
            draw.rectangle((5 + i * 8, HIGH // 2 - tall, 9 + i * 8, HIGH // 2 + tall), fill=255)
        try:
            self.put(self.cli, halved(big), 0.5)
        except Exception as e:
            print(f"(bars: {e})", flush=True)


def main() -> int:
    shows = [("4:32", 0.9), ("0:09", 0.03), ("1:04:32", 0.6), ("24:59", 0.98, "break"), ("0:00", 0.0), ("10:12", 0.85), ("8", None, "reps"), ("6.6", None, "cm a second"),
             ("11:52", 0.75, "", 0, True), {"big": "72%", "bar": 0.72}, {"lines": ["Milk", "Bread", "Eggs"]}, glance("It's 9 degrees in London."),
             {"draw": [["circle", 64, 32, 28], ["disc", 54, 24, 3], ["disc", 74, 24, 3], ["line", 52, 42, 64, 48], ["line", 64, 48, 76, 42]]},
             {"lines": ["Training 14:00", "Dinner 18:30"]}, glance("It's Friday, the 25th of December."), glance("42.")]
    sheet = Image.new("L", (4 * 270, 4 * 142), 60)
    for i, what in enumerate(shows):
        rows = np.repeat(np.array(card(what) if isinstance(what, dict) else picture(*what)), 2, axis=0)
        sheet.paste(Image.fromarray(rows).convert("L").resize((256, 128), Image.NEAREST), (i % 4 * 270 + 7, i // 4 * 142 + 7))
    out = Path(__file__).resolve().parent / "camera_log" / "screens.png"
    sheet.save(out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
