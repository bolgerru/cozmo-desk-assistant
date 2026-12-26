"""Driving in curves: turning on the move instead of stop, spin, drive (the owner asked).

plan() joins an arc, a straight and an arc (a Dubins path) from how he stands to a spot, and a way to face there if that matters. It
tries tight and wide arcs, forwards and backwards, throws out any where his body would leave the fence or come near a block, and
gives the quickest, or None if stopping to spin is quicker or nothing fits. follow() steers him along it. Part of cozmo_desk.py.
Nothing here loosens a stop: his edge sensor, the fence check on where he really is, tilt and pick-up all still end a drive at once.
"""

import math
from collections import deque
from dataclasses import dataclass, field

TRACK = 45.0  # mm between his treads, as cozmo_explore.py counts it
RADII = (45.0, 65.0, 95.0, 140.0)  # mm. The tightest is nearly a spin, and the widest hardly slows him
STEP = 6.0  # mm between the points of a path
SPIN = math.radians(100)  # a second, for judging what a spin would take, with the slowing at the end
SPIN_EXTRA = 0.9  # seconds each spin costs in starting, slowing, stopping and settling
FAST_WHEEL = 115.0  # mm/s, the most the outer tread does in a curve
END_SLOW = 30.0  # mm/s over the last bit, so he doesn't roll past


def wrap(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


@dataclass
class Path:
    points: list = field(default_factory=list)  # (x, y, heading, bend) with bend in radians a mm, + to his own left as he drives
    length: float = 0.0
    seconds: float = 0.0
    back: bool = False
    radius: float = 0.0


def dubins(start, end, r: float) -> list[tuple[float, float, float, int, int]]:
    """The arc, straight, arc paths between two poses driving forwards: (first turn, straight, last turn, way of first, way of last).
    Turns are in radians, the straight in mm, and the ways are +1 for left and -1 for right."""
    out = []
    (x, y, h), (tx, ty, th) = start, end
    for a in (1, -1):
        cx, cy = x - a * r * math.sin(h), y + a * r * math.cos(h)
        for b in (1, -1):
            ex, ey = tx - b * r * math.sin(th), ty + b * r * math.cos(th)
            dx, dy = ex - cx, ey - cy
            far, way = math.hypot(dx, dy), math.atan2(dy, dx)
            if a == b:
                straight, lean = far, way
            else:  # the straight crosses between the circles
                if far < 2 * r:
                    continue
                straight = math.sqrt(far * far - 4 * r * r)
                lean = way + a * math.asin(2 * r / far)
            first = (a * (lean - h)) % math.tau
            last = (b * (th - lean)) % math.tau
            first, last = (0.0 if v > math.tau - 1e-6 else v for v in (first, last))
            out.append((first, straight, last, a, b))
    return out


def to_spot(start, spot, r: float) -> list[tuple[float, float, float, int, int]]:
    """The same with no say in how he ends up facing: one arc, then straight there."""
    out = []
    (x, y, h), (tx, ty) = start, spot
    for a in (1, -1):
        cx, cy = x - a * r * math.sin(h), y + a * r * math.cos(h)
        far = math.dist((cx, cy), (tx, ty))
        if far < r:
            continue
        straight = math.sqrt(far * far - r * r)
        lean = math.atan2(ty - cy, tx - cx) + a * math.asin(min(1.0, r / far))
        first = (a * (lean - h)) % math.tau
        out.append((0.0 if first > math.tau - 1e-6 else first, straight, 0.0, a, a))
    return out


def trace(start, legs, r: float) -> list[tuple[float, float, float, float]]:
    """The points along a path, for the way his nose (or, going backwards, his tail) leads."""
    first, straight, last, a, b = legs
    x, y, h = start
    points = [(x, y, h, 0.0)]
    for size, bend in ((first * r, a / r), (straight, 0.0), (last * r, b / r)):
        if size < 0.5:
            continue
        n = max(1, math.ceil(size / STEP))
        for _ in range(n):
            d = size / n
            middle = h + bend * d / 2
            chord = d if not bend else 2 / abs(bend) * math.sin(abs(bend) * d / 2)
            x, y, h = x + chord * math.cos(middle), y + chord * math.sin(middle), h + bend * d
            points.append((x, y, wrap(h), bend))
    return points


def cruise_for(bend: float, cruise: float, grip: float = 1.0) -> float:
    """How fast his middle may go in a curve, so the outer tread stays within FAST_WHEEL."""
    return min(cruise, FAST_WHEEL / (1 + abs(bend) * TRACK / 2 / grip))


def spin_time(angle: float) -> float:
    return abs(wrap(angle)) / SPIN + SPIN_EXTRA if abs(wrap(angle)) > math.radians(3) else 0.0


def stop_and_spin(start, spot, facing: float | None, cruise: float) -> float:
    """How long the old way takes: spin, straight, and spin again if he has to face some way."""
    way = math.atan2(spot[1] - start[1], spot[0] - start[0])
    far = math.dist(start[:2], spot)
    return spin_time(way - start[2]) + far / cruise + 0.6 + (spin_time(facing - way) if facing is not None else 0.0)


def plan(start, spot, facing: float | None, fits, cruise: float, may_reverse=None, longest: float = 1.9, grip: float = 1.0) -> Path | None:
    """The quickest curve from start (x, y, heading) to a spot. fits(x, y, heading) says whether he may stand there.

    may_reverse(x, y, heading) says whether he may be backing up there. Without it he only goes forwards.
    """
    direct = math.dist(start[:2], spot)
    old = stop_and_spin(start, spot, facing, cruise)
    best = None
    for back in (False, True) if may_reverse else (False,):
        flip = math.pi if back else 0.0
        lead = (start[0], start[1], start[2] + flip)
        for r in RADII:
            ways = to_spot(lead, spot, r) if facing is None else dubins(lead, (*spot, facing + flip), r)
            for legs in ways:
                turning, length = legs[0] + legs[2], (legs[0] + legs[2]) * r + legs[1]
                if turning > math.radians(300) or length > max(longest * direct, direct + 160):
                    continue
                speed = cruise * (0.7 if back else 1.0)  # nothing on him looks behind
                seconds = (legs[0] + legs[2]) * r / cruise_for(1 / r, speed, grip) + legs[1] / speed + 0.6
                if seconds > old or (best and seconds >= best.seconds):
                    continue
                points = [(x, y, wrap(h - flip), bend) for x, y, h, bend in trace(lead, legs, r)]
                if not all(fits(x, y, h) for x, y, h, _ in points[1:]):
                    continue
                if back and not all(may_reverse(x, y, h) for x, y, h, _ in points):
                    continue
                best = Path(points, length, seconds, back, r)
    return best


class Follower:
    """Steers along a path. update() takes where he is and gives the speed of each tread, or None once he is there."""

    ACROSS, ASKEW = 0.0012, 0.055  # how hard he steers back for each mm off the line, and each radian

    def __init__(self, path: Path, cruise: float, slow_end: bool = True, grip: float = 1.0):
        self.grip = grip  # how much he really turns for what his treads are told: they skid in a curve
        self.worst, self.ordered = 0.0, 0.0  # the furthest off the line, and how far he was told to turn in all
        self.path, self.cruise, self.slow_end = path, cruise * (0.7 if path.back else 1.0), slow_end
        self.limit = math.inf  # mm/s, less near a drop
        self.at, self.off, self.rate, self.told = 0, 0.0, 0.0, 0.0
        self.lately = deque(maxlen=60)  # (told, turned) for each moment, newest last
        self.left = [0.0] * len(path.points)
        for i in range(len(path.points) - 2, -1, -1):
            self.left[i] = self.left[i + 1] + math.dist(path.points[i][:2], path.points[i + 1][:2])

    def felt(self, told: float, turned: float) -> None:
        """How far his treads were told to turn him in the last moment, and how far they did. His skid differs from one place to the next, so
        he goes by the last half second or so."""
        self.lately.append((told, turned))
        ordered = sum(abs(t) for t, _ in self.lately)
        if ordered > 0.35:
            really = sum(d * math.copysign(1, t) for t, d in self.lately if t) / ordered
            self.grip += 0.15 * (max(0.2, min(1.3, really)) - self.grip)
            while ordered > 0.7 and len(self.lately) > 3:
                ordered -= abs(self.lately.popleft()[0])

    def update(self, x: float, y: float, heading: float) -> tuple[float, float] | None:
        points, sign = self.path.points, -1 if self.path.back else 1
        while self.at < len(points) - 1:  # on to the next point once he is past this one
            px, py, ph, _ = points[self.at + 1]
            if ((x - px) * math.cos(ph) + (y - py) * math.sin(ph)) * sign < 0:
                break
            self.at += 1
        if self.at >= len(points) - 1:
            return None
        px, py, ph, _ = points[self.at + 1]
        ahead = points[min(len(points) - 1, self.at + 2)]  # the bend just ahead, as his treads take a moment to answer
        bend = ahead[3]
        self.off = -(x - px) * math.sin(ph) + (y - py) * math.cos(ph)  # mm to the left of the line, as he faces
        askew = wrap(heading - ph)
        turn = bend - sign * self.ACROSS * self.off - self.ASKEW * askew  # going backwards, a tail swung the other way brings him back to the line
        turn = max(-1 / 28, min(1 / 28, turn))
        speed = min(cruise_for(turn, self.cruise, self.grip), self.limit)
        left = self.left[self.at + 1] + max(0.0, ((px - x) * math.cos(ph) + (py - y) * math.sin(ph)) * sign)
        if self.slow_end:
            speed = min(speed, END_SLOW + max(0.0, left - 8) * 1.6)
        self.worst = max(self.worst, abs(self.off))
        self.rate = speed * turn  # radians a second, + to his own left whichever way he is going
        rate = self.rate / self.grip
        self.told = rate
        return sign * speed - rate * TRACK / 2, sign * speed + rate * TRACK / 2
