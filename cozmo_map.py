"""A window showing where Cozmo thinks he is on the desk. cozmo_desk.py opens it; it never talks to him.

It runs as its own program, so nothing it does can slow down his driving. Closing it doesn't stop him.
"""

import json
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk

SCALE = 1.25  # screen pixels per mm
LEFT, TOP = 385, 150  # room, in mm, to the owner's left of the charger's middle and behind its front
WIDTH, HEIGHT = 540, 590


class MapFeed:
    """The desk script's side: sends news to the window, and drops it rather than ever waiting."""

    def __init__(self):
        self.news, self.sent = queue.Queue(maxsize=200), 0.0
        self.window = subprocess.Popen([sys.executable, __file__], stdin=subprocess.PIPE, text=True, encoding="utf-8",
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self.write, daemon=True).start()

    def put(self, **item) -> None:
        try:
            self.news.put_nowait(item)
        except queue.Full:
            pass

    def at(self, x: float, y: float, heading: float) -> None:
        now = time.monotonic()
        if now - self.sent > 0.08:
            self.sent = now
            self.put(at=(x, y, heading))

    def write(self) -> None:
        try:
            while True:
                self.window.stdin.write(json.dumps(self.news.get()) + "\n")
                self.window.stdin.flush()
        except (OSError, ValueError):
            pass  # the window was closed

    def finish(self) -> None:
        """Give the last news a moment to arrive."""
        end = time.monotonic() + 1
        while not self.news.empty() and time.monotonic() < end and self.window.poll() is None:
            time.sleep(0.02)
        time.sleep(0.1)


class MapWindow:
    """Drawn from the owner's seat: charger at the top, the owner at the bottom."""

    def __init__(self, root: tk.Tk, news: queue.Queue):
        self.root, self.news, self.last, self.layout = root, news, None, None
        self.at, self.holding = None, None
        root.title("Where Cozmo thinks he is")
        self.canvas = tk.Canvas(root, width=WIDTH * SCALE, height=HEIGHT * SCALE, bg="#f4f1ea", highlightthickness=0)
        self.canvas.pack()
        self.words = tk.Label(root, text="Starting...", font=("Segoe UI", 12), anchor="w", justify="left", padx=12, pady=8,
                              wraplength=WIDTH * SCALE - 24)
        self.words.pack(fill="x")
        self.tick()

    def spot(self, out: float, right: float) -> tuple[float, float]:
        return (right + LEFT) * SCALE, (out + TOP) * SCALE

    def shape(self, corners, **style) -> None:
        self.canvas.create_polygon([v for c in corners for v in self.spot(*c)], **style)

    def label(self, out, right, text, colour="#777") -> None:
        self.canvas.create_text(*self.spot(out, right), text=text, fill=colour, font=("Segoe UI", 10), justify="center")

    def draw_desk(self, at: dict) -> None:
        self.layout, self.last, c = at, None, self.canvas
        c.delete("all")
        front, side = at["front_edge"], at["right_edge"]
        self.shape([(-TOP, -LEFT), (front, -LEFT), (front, side), (-TOP, side)], fill="#e3d3b8", outline="")
        (mo, mr), pad = at["monitor"], at["mouse_pad"]
        self.shape([(-TOP, -LEFT), (mo, -LEFT), (mo, mr), (-TOP, mr)], fill="#b9b9c4", outline="")
        self.shape([(mo, -LEFT), (front, -LEFT), (front, pad), (mo, pad)], fill="#c9c2dd", outline="")
        self.shape(at["fence"], fill="#d5ecd2", outline="#2f8f46", width=3)
        c.create_line(*self.spot(front, -LEFT), *self.spot(front, side), *self.spot(-TOP, side), fill="#a33", width=3)
        self.shape([(-100, -50), (0, -50), (0, 50), (-100, 50)], fill="#333", outline="")
        self.label(-45, 0, "charger", "white")
        self.label(mo / 2, (mr - LEFT) / 2, "monitor", "#444")
        self.label((mo + front) / 2, (pad - LEFT) / 2, "mouse\npad", "#444")
        self.label(front + 14, -140, "front edge (you are here)", "#a33")

    def draw_him(self, x: float, y: float, heading: float) -> None:
        import math
        at, c = self.layout, self.canvas
        rear, nose, half = at["rear"], at["nose"], at["half_width"]
        co, si = math.cos(heading), math.sin(heading)
        self.at = (x, y, heading)
        place = lambda f, s: self.spot(x + rear + f * co - s * si, y + f * si + s * co)
        c.delete("him")
        body = [place(-rear, -half), place(nose - 20, -half), place(nose, 0), place(nose - 20, half), place(-rear, half)]
        c.create_polygon([v for p in body for v in p], fill="#3b7dd8", outline="#1c3f73", width=2, tags="him")
        cx, cy = place(nose - 16, 0)
        c.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill="white", outline="", tags="him")
        if self.holding:  # carried in front of him
            self.draw_block(self.holding, x + (nose + 22) * co, y + (nose + 22) * si, heading, True, "held", "him")
        middle = place(0, 0)
        if self.last:
            c.create_line(*self.last, *middle, fill="#8fb4e8", width=2, tags="trail")
            c.tag_raise("him")
        self.last = middle

    def draw_block(self, number, x, y, way, fresh, note, tag) -> None:
        """Where he thinks a block is. Faded if he hasn't seen it for a while."""
        import math
        x += self.layout["rear"]
        co, si = math.cos(way) * 22, math.sin(way) * 22
        corners = [self.spot(x + a * co - b * si, y + a * si + b * co) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        self.canvas.create_polygon([v for p in corners for v in p], fill="#f2a33a" if fresh else "#f6dcb4",
                                   outline="#8a5200" if fresh else "#c9a676", width=2, tags=tag)
        self.canvas.create_text(*self.spot(x, y), text=str(number), font=("Segoe UI", 13, "bold"), fill="#4a2c00", tags=tag)
        if note:
            self.canvas.create_text(*self.spot(x + 36, y), text=note, font=("Segoe UI", 9), fill="#8a5200", tags=tag)

    def draw_blocks(self, blocks, holding) -> None:
        self.canvas.delete("block")
        self.holding = holding
        for number, x, y, way, fresh, on_top in sorted(blocks, key=lambda b: b[5]):
            self.draw_block(number, x + (9 if on_top else 0), y + (9 if on_top else 0), way, fresh, "on top" if on_top else "", "block")
        if self.at:
            self.draw_him(*self.at)

    def draw_fix(self, was, now) -> None:
        """A look at the logo moved his place: orange from where he thought to where he worked out."""
        rear = self.layout["rear"]
        a, b = self.spot(was[0] + rear, was[1]), self.spot(now[0] + rear, now[1])
        self.canvas.create_line(*a, *b, fill="#e07b00", width=3)
        self.canvas.create_oval(b[0] - 4, b[1] - 4, b[0] + 4, b[1] + 4, fill="#e07b00", outline="")
        self.last = None

    def tick(self) -> None:
        try:
            while True:
                item = self.news.get_nowait()
                if "layout" in item:
                    self.draw_desk(item["layout"])
                elif "at" in item:
                    self.draw_him(*item["at"])
                elif "blocks" in item:
                    self.draw_blocks(item["blocks"], item["holding"])
                elif "fix" in item:
                    self.draw_fix(*item["fix"])
                elif "say" in item:
                    self.words.config(text=item["say"])
        except queue.Empty:
            pass
        self.root.after(50, self.tick)


def main() -> None:
    news = queue.Queue()

    def read() -> None:
        for line in sys.stdin:
            news.put(json.loads(line))

    threading.Thread(target=read, daemon=True).start()
    root = tk.Tk()
    MapWindow(root, news)
    root.mainloop()


if __name__ == "__main__":
    main()
