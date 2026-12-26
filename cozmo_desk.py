"""Cozmo wanders inside an invisible fence on the owner's desk, then returns to his start spot.

Run:  .venv\\Scripts\\python.exe cozmo_desk.py --watching [--seconds 20]     (Ctrl+C stops him)

Start: off the charger, his back touching the front of the charger, facing straight at the desk's front edge.
He knows where he is only by counting wheel movement from there, so every run must begin at that spot.
Someone must be beside him: there is no raised lip, and nothing senses an edge behind him.
"""

import argparse
import json
import math
import msvcrt
import random
import statistics
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pycozmo
from pycozmo.protocol_encoder import EnableStopOnCliff
from pycozmo.robot import RobotStatusFlag

from charger_logo import DARK, HEIGHT_MM, SIZE_FIX, find_far
import cozmo_curves
from cozmo_learn import learner
from cozmo_explore import BACK_UP_MM, MAX_TILT, SPEED, TURN_SPEED, StopRun, get_ready
from cozmo_map import MapFeed
from cozmo_marker import HEAD_ANGLE, PICTURES, Eyes
from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network

# Measured by the owner with a ruler, in mm. "Out" is from the front of the charger towards the owner,
# and "right" is right of the charger's middle as the owner sees it (left is negative).
# Measure again if the charger, monitor or mouse pad moves.
CHARGER_MOVED = -66  # mm nearer the front edge than when it was measured; below 0 is further back. The owner moved it on 
CHARGER_LEFT = 15  # and mm to the owner's left
# The right edge was 130 by the ruler, but he feels it 13 mm nearer: 126, 132, 134 and, less his slide, 134 (straight off his charger or a close look).
FRONT_EDGE, RIGHT_EDGE = 409 - CHARGER_MOVED, 117 + CHARGER_LEFT
MONITOR_OUT, MONITOR_LEFT = 170 - CHARGER_MOVED, 140 - CHARGER_LEFT  # its nearest corner. He must stay further out than this, or to the right of it
MOUSE_PAD_LEFT = 345 - CHARGER_LEFT  # measured by the owner with a ruler
LOGO_BEHIND = 85  # the logo is this far behind the charger's front

# The fence. No part of him may cross it. Corners in order round the shape. The owner: never go behind the charger's
# front. His back touches it at the start spot, so the line there is 1 cm behind.
EDGE_GAP, MONITOR_GAP, PAD_GAP = 20, 30, 0  # he can't fall off a mouse pad, so its gap is only to keep him off it
FENCE = [
    (-10, RIGHT_EDGE - EDGE_GAP),  # 1, beside the charger
    (FRONT_EDGE - EDGE_GAP, RIGHT_EDGE - EDGE_GAP),  # 2
    (FRONT_EDGE - EDGE_GAP, PAD_GAP - MOUSE_PAD_LEFT),  # 3
    (MONITOR_OUT + MONITOR_GAP, PAD_GAP - MOUSE_PAD_LEFT),  # 4
    (MONITOR_OUT + MONITOR_GAP, MONITOR_GAP - MONITOR_LEFT),  # 5, the monitor's corner
    (-10, MONITOR_GAP - MONITOR_LEFT),  # 6, beside the charger
]

# His body around his turning centre. The owner measured 90 long, 57 wide, and 70 from his back to the edge sensor.
# The turning centre is worked out, not measured: with it in the middle, what his camera reads fits the ruler.
REAR, NOSE, HALF_WIDTH = 45, 47, 30
SENSOR_AHEAD = 70 - REAR
# Turning on the spot, his treads skid and he slides a little, always the same way across the desk, whichever way he turns: mm out and mm to the owner's
# right for each radian. Out is from 889 looks at the logo over four days, right from touching the edge 12 times between turns. Nobody has checked why:
# the desk may slope a little. If he ends up elsewhere after turning, do the edge test again (feel_drift in cozmo_edges.py).
SLIDE = 2.0, -2.3
DRIVE_SCALE = 0.96  # he counted 310 mm when the owner's ruler said 297
CAMERA_AHEAD = 18  # worked out the same way
CLOSE_LOOK = 170  # his centre's distance from the logo for a careful look
FURTHEST_HUB = 120  # from the start spot. Further out, the logo gets too small to read well
CLEAR_VIEW = 200  # mm from camera to logo; further off, the logo's angle wobbles by several degrees
MIRRORED = 55  # mm. From further off than that, a reading this far to one side of where he thinks he is may be a mirrored one: see look_nearer()
FAR_TRUST = 0.25  # how much of a sideways correction to believe from further off. Don't raise it: wrong ones add up (HANDOFF.md)
STANDS = (122, 105, 140, 160, 92)  # mm from a block's side to his centre before driving in. Closer, he can't see it
SLANTS = (0.0, 0.17, -0.17)  # radians either side of square that he may start from
PARK_ASIDE = (0.0, 0.0, -5.0, 5.0)  # mm added to PARK_AIM for each try. The first has worked 38 times of 38; after two misses the same again is no use
PARK_AIM = 2.0  # mm to the owner's right to aim when reversing in. It was 9 until his map counted SLIDE: the half turn before it takes him 7 mm left, so this
# is the same place. With 2 mm less, all 9 failed
# tries swung the same way, +13 to +23 degrees, as when his back corner on the owner's left catches (r106 to r119)
SINCE = ("net_turn", "all_turn", "turn_x", "turn_y", "drive_x", "drive_y", "driven", "vouched", "vouches")  # vouched: see check_marks() in block_play.py
BEHIND_MM = 60  # keep his back this far from a drop, by the map
BACK_OFF_MM = 45  # how far he backs off with a block he has just lifted, to see whether he has it
PLAN_MARGIN = 8  # extra room when choosing a move
NEAR_TURN = 4.0  # degrees the logo wrongly looks turned from under CLEAR_VIEW, until he has measured it himself
ENOUGH = 3  # measurements of that to collect
FRESH_S = 20 * 3600  # how long his measured turning error is good for, so he can skip measuring it again
BLOCK_ROOM = -6.0  # and lining up on a block may use this much
LAST_ROOM = -12.0  # turns may use this much of the 20 mm between the fence and the desk edges or monitor
AVOID_MM = 70  # keep this far from anything he has bumped
TURN_MM = 92  # and this far from a block to turn on the spot: his corners reach 56 mm and a block's 31
KNOCK = 34  # from any part of him to the middle of a block: nearer than this, a corner of it may touch
DRIVE_GAP = 39  # the same for planning a straight drive
CURVE_GAP = 42  # in a curve, from any part of him to the middle of a block, whose corners are 31 mm out
CHECK_EVERY = 3  # drives between looks at the logo
DRIFT = 7  # mm of extra room to leave for each drive since the last look
REMEMBER = 6  # how many recent places to steer clear of
MAX_SECONDS = 60
EDGE_SEARCH = 380 - CHARGER_MOVED  # furthest he may drive from the start spot to find the front edge
WAIT_MINUTES = 15  # how long to stay connected for another run
LEARNED = Path(__file__).parent / "learned.json"  # his turning error in recent runs
RAMP_TILT = math.radians(25)  # allowed only on the charger's ramp, which tips him more than MAX_TILT
RAMP_MM = 100  # the edge sensor is ignored for this far from where he is parked, no further (agreed with the owner)
CURVES = True
PACES, PACE_WORTH = (1.25, 1.0, 1.5), (1.06, 1.0, 1.12)  # times CRUISE and TURN_CRUISE, tried in turn: see set_pace(). A quicker one is worth more
CRUISE = 80.0  # mm/s on open desk; the ramp stays at the slow default
TURN_CRUISE = math.radians(120)
SEAT = (800 - CHARGER_MOVED, CHARGER_LEFT - 300)  # roughly where the owner's head is, out and right in mm (they sit to the left)
PUSH_SPEED = 50.0  # mm/s, for the last bit onto the charger's contacts

# Positions below are (x, y, heading) from his start spot: x is forward, y is to HIS left. He faces the owner
# when he leaves the charger, so his left is the owner's right.
WALLS = [(out - REAR, right) for out, right in FENCE]
# Once he has left the start spot, the charger is off limits too. Driving into it makes his wheels slip, so he loses count.
CHARGER_GAP = 30  # mm to keep in front of the charger
OPEN_WALLS = [(max(x, CHARGER_GAP - REAR), y) for x, y in WALLS]
BESIDE_GAP = 0  # and while he goes for a block standing beside it
NEAR_MONITOR = 20  # near_monitor()
BESIDE_MONITOR = 10  # and to keep right of the monitor's edge then. The owner says that corner is safe


@contextmanager
def near_monitor(on: bool = True):
    """The fence stops 30 mm short of the monitor. Make that 20, for a stack he can't otherwise stand square to, or to get out of there (he
    pulled the stack in beside it, and then couldn't turn). TOUCHING takes 18 off again, so with 10 he brushed it. There is no drop on that side."""
    usual = list(OPEN_WALLS)
    if on:
        OPEN_WALLS[:] = [(x, NEAR_MONITOR - MONITOR_LEFT if y == MONITOR_GAP - MONITOR_LEFT else y) for x, y in usual]
    try:
        yield
    finally:
        OPEN_WALLS[:] = usual


@contextmanager
def beside_charger(on: bool = True, by_drop: float | None = None, deep: bool = False):
    """Let him nearer the charger's front, to reach a block beside it (r65). Brushing it only makes his wheels slip.

    The desk's edges stay where they are, unless by_drop, for a block the owner lets him risk there (--may-fall): then his
    fence is this many mm inside the right-hand edge. For the grab itself a front corner may hang over by 1 cm: his wheels and
    edge sensor are still inside, and the sensor still stops him. The list is changed in place, as other files share it.
    deep is for the grab itself: his nose may go 25 mm past the charger's front and 35 mm under the monitor (owner's yes).
    """
    usual = list(OPEN_WALLS)
    if on:
        near = min(x for x, _ in usual)
        gap, monitor = (-25, -35) if deep else (BESIDE_GAP, BESIDE_MONITOR)
        OPEN_WALLS[:] = [(gap - REAR if x == near else x,
                          monitor - MONITOR_LEFT if y == 30 - MONITOR_LEFT else y) for x, y in usual]
    if by_drop is not None:
        OPEN_WALLS[:] = [(x, RIGHT_EDGE - by_drop if y == max(w[1] for w in usual) else y) for x, y in OPEN_WALLS]
    try:
        yield
    finally:
        OPEN_WALLS[:] = usual


def learned(name: str, low: float, high: float) -> list[float]:
    try:
        return [float(v) for v in json.loads(LEARNED.read_text())[name] if low <= v <= high]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def learn(name: str, value: float) -> None:
    """Keep the last 10 values of something he measures about himself."""
    try:
        everything = json.loads(LEARNED.read_text())
    except (OSError, ValueError):
        everything = {}
    everything[name] = (everything.get(name) or [])[-9:] + [round(value, 4)]
    LEARNED.write_text(json.dumps(everything))


def past_turn_scales() -> list[float]:
    return learned("turn_scales", 0.8, 1.25)


def past_near_turns() -> list[float]:
    return learned("near_turns", -12, 12)


def on_charger(cli) -> bool:
    return bool(cli.robot_status & (RobotStatusFlag.IS_ON_CHARGER | RobotStatusFlag.IS_CHARGING))


def is_parked(cli) -> bool:
    """Whether he starts on his charger. Its signal can take a moment to appear after connecting, and flickers when he
    is full, but his battery only reads this high while he is on it."""
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if on_charger(cli) or cli.battery_voltage > 4.3:
            return True
        time.sleep(0.05)
    return False


def in_fence(x: float, y: float, walls=WALLS) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(walls, walls[1:] + walls[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


body = {"holding": False, "stacks": ()}  # whether he is carrying a block, up in front of his nose, and where his stacks stand
BLOCK_MM = 45
CARRY = 92.0  # how high his lift goes with a block on it, in mm
# With a block on his lift he's nose-heavy and turns about a point this much nearer his front, in mm, so turning round leaves him up to twice this from where his
# treads say. From 15 lifts followed by a look at the logo: +36 mm after a half turn, +16 after a quarter, +7 after hardly any. SLIDE is 6 mm of that 36.
NOSE_HEAVY = 16.0
HELD_GAP = 20  # mm between a block he holds and the monitor, and more when he plans ahead


def body_gap(x: float, y: float, heading: float, block) -> float:
    """From the nearest part of him to the middle of a block, in mm. A block's corners are 31 mm from its middle."""
    dx, dy = block[0] - x, block[1] - y
    ahead, side = dx * math.cos(heading) + dy * math.sin(heading), abs(dy * math.cos(heading) - dx * math.sin(heading))
    return math.hypot(max(0.0, ahead - NOSE, -REAR - ahead), max(0.0, side - HALF_WIDTH))


def reach_gap(x: float, y: float, heading: float, block) -> float:
    """body_gap(), counting a block he holds too. It hangs 6 cm up, so it goes over a loose block but not over a stack."""
    gap = body_gap(x, y, heading, block)
    if body["holding"] and any(math.dist(block, s) < 45 for s in body["stacks"]):
        dx, dy = block[0] - x, block[1] - y
        ahead, side = dx * math.cos(heading) + dy * math.sin(heading), abs(dy * math.cos(heading) - dx * math.sin(heading))
        gap = min(gap, math.hypot(max(0.0, ahead - NOSE - BLOCK_MM, NOSE - ahead), max(0.0, side - BLOCK_MM / 2)))
    return gap


def turn_knocks(x: float, y: float, heading: float, angle: float, blocks) -> bool:
    """Whether turning on the spot by this much would bring any part of him against a block. With one on his lift he swings about a point nearer his front,
    so his tail goes much wider: 16 of 17 knocks while carrying were turns (pretend/knock_check.py). Already close to one, he may turn
    as long as he gets no closer."""
    near = [(b, min(KNOCK, reach_gap(x, y, heading, b) - 2)) for b in blocks if math.dist((x, y), b) < 175]
    steps = max(1, math.ceil(abs(angle) / math.radians(6)))
    ways = [heading + angle * i / steps for i in range(1, steps + 1)] if near else ()
    return any(reach_gap(*after_turn(x, y, heading, way), way, b) < least for way in ways for b, least in near)


def drive_knocks(x: float, y: float, heading: float, tx: float, ty: float, blocks, least: float = DRIVE_GAP) -> bool:
    """Whether he'd knock a block turning to a spot (the short way) and driving straight there. The turn itself moves him when he has one on his lift."""
    way = math.atan2(ty - y, tx - x)
    if turn_knocks(x, y, heading, wrap(way - heading), blocks):
        return True
    x, y = after_turn(x, y, heading, way)
    far = math.dist((x, y), (tx, ty))
    steps = max(1, math.ceil(far / 15))
    for b in blocks:
        if path_distance(x, y, tx, ty, *b) < 135:
            room = min(least, reach_gap(x, y, way, b) - 1)
            if any(reach_gap(x + (tx - x) * i / steps, y + (ty - y) * i / steps, way, b) < room for i in range(1, steps + 1)):
                return True
    return False


def clear_of_things(x: float, y: float, c: float, s: float, margin: float = 0.0) -> bool:
    """Whether a block held up in front of him keeps off the charger and monitor. It may hang over the front and right edges and the mouse pad.

    Its gap to the monitor used to be 10 mm however he planned, his place on the map was more than that out, and it hit the monitor (the owner saw it, a12,
   ). At 30, as for his body, he has no room to turn at his usual spot with a block up, and then can't find the logo (pretend desk)."""
    gap = 10 if any(wy == NEAR_MONITOR - MONITOR_LEFT for _, wy in OPEN_WALLS) else HELD_GAP + max(margin, -8.0)
    for fx in (NOSE, NOSE + BLOCK_MM):
        for fy in (-23, 0, 23):
            px, py = x + fx * c - fy * s, y + fx * s + fy * c
            if px < 5 - REAR or (px < MONITOR_OUT + gap - REAR and py < gap - MONITOR_LEFT):
                return False
    return True


def fits(x: float, y: float, heading: float, margin: float = 0.0, walls=WALLS) -> bool:
    """Whether his whole body is inside the fence."""
    c, s = math.cos(heading), math.sin(heading)
    if body["holding"] and not clear_of_things(x, y, c, s, margin):
        return False
    front, back, side = NOSE + margin, -REAR - margin, HALF_WIDTH + margin
    outline = [(fx, fy) for fx in (front, (front + back) / 2, back) for fy in (side, 0, -side)]
    if not all(in_fence(x + fx * c - fy * s, y + fx * s + fy * c, walls) for fx, fy in outline):
        return False
    for wx, wy in walls:  # an inside corner, like the monitor's, mustn't poke into him
        fx, fy = (wx - x) * c + (wy - y) * s, (wy - y) * c - (wx - x) * s
        if back < fx < front and abs(fy) < side:
            return False
    return True


def back_room(x: float, y: float, heading: float) -> float:
    """How far he may reverse before his back is BEHIND_MM from a drop. In r84 he went off the front edge backwards: his
    map put him 3 cm from it, and it had been 5 cm out. His edge sensor is at the front, so only the map guards his back."""
    c, s = math.cos(heading), math.sin(heading)
    room = math.inf
    for side in (HALF_WIDTH, -HALF_WIDTH):
        bx, by = x - REAR * c - side * s, y - REAR * s + side * c
        if c < -0.17:
            room = min(room, (FRONT_EDGE - REAR - BEHIND_MM - bx) / -c)
        if s < -0.17:
            room = min(room, (RIGHT_EDGE - BEHIND_MM - by) / -s)
    return room


def turn_to_back_off(x: float, y: float, heading: float) -> float:
    """The small turn (radians) after which he may back off, or 0 if none is needed or none would do. Facing 11 degrees off the line of the right-hand edge he
    wouldn't reverse, though at 9 he will. The turn that helps is always the one that swings his back away from the drop."""
    if back_room(x, y, heading) >= BACK_OFF_MM:
        return 0.0
    for degrees in (4, 7, 10, 13):
        for turn in (math.radians(degrees), -math.radians(degrees)):
            half = [turn / 2, turn]
            if back_room(x, y, heading + turn) >= BACK_OFF_MM and all(fits(x, y, heading + t, LAST_ROOM - 12, OPEN_WALLS) for t in half):
                return turn
    return 0.0


def drop_ahead(x: float, y: float, heading: float) -> float:
    """How far his nose is from the front or right edge of the desk, the way he faces."""
    c, s = math.cos(heading), math.sin(heading)
    nx, ny = x + NOSE * c, y + NOSE * s
    front = (FRONT_EDGE - REAR - nx) / c if c > 0.17 else math.inf
    return max(0.0, min(front, (RIGHT_EDGE - ny) / s if s > 0.17 else math.inf))


OVERRUN = 6  # mm his sensor is past an edge by the time he has stopped
EDGE_FIXES = ("front",)  # the edges that may put his map right; meeting another ends the run. Add "right" once a ruler has settled RIGHT_EDGE (132 is where he felt it)
EDGE_MOST = 90  # mm. Further out than this, meeting an edge doesn't tell him where he is


def edge_met(x: float, y: float, heading: float) -> tuple[float, float] | None:
    """His edge sensor has just met a drop: where he must really be, going by the nearest one the way he faces. Only the front and right edges are drops, and
    each puts right one way only. None if it could be either, or he'd be too far out for it to mean anything (owner asked)."""
    c, s = math.cos(heading), math.sin(heading)
    found = []  # (how far on he'd have had to drive, where that puts him)
    if c > 0.35:
        out = FRONT_EDGE - REAR - (x + SENSOR_AHEAD * c) + OVERRUN * c
        found.append((abs(out / c), abs(out), (x + out, y)))
    if s > 0.35:
        out = RIGHT_EDGE - (y + SENSOR_AHEAD * s) + OVERRUN * s
        found.append((abs(out / s), abs(out), (x, y + out)))
    found.sort()
    if not found or found[0][1] > EDGE_MOST or (len(found) > 1 and found[1][0] - found[0][0] < 40):
        return None
    return found[0][2]


def wrap(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def turn_room() -> float:
    """TURN_MM, or more with a block on his lift: his tail then reaches 71 mm from the point he turns about, not 56."""
    return TURN_MM + (14 if body["holding"] else 0)


def after_turn(x: float, y: float, before: float, after: float) -> tuple[float, float]:
    """Where turning on the spot leaves him: just where he was, unless he has a block up (NOSE_HEAVY)."""
    nose = NOSE_HEAVY if body["holding"] else 0.0
    return x + nose * (math.cos(before) - math.cos(after)), y + nose * (math.sin(before) - math.sin(after))


def plan_turn(x: float, y: float, heading: float, target: float, margin: float = PLAN_MARGIN,
              walls=OPEN_WALLS) -> float | None:
    """The turn to make, or None if it doesn't fit.

    The short way round, as near-full circles twist his sense of direction and throw the fence off. For an
    about-turn both ways are much the same, so either will do.
    """
    angle = wrap(target - heading)
    ways = [angle]
    if abs(angle) > math.radians(150):
        ways.append(angle - math.copysign(2 * math.pi, angle))
    for angle in ways:
        steps = max(1, int(abs(angle) / math.radians(5)))
        if all(fits(*after_turn(x, y, heading, way := heading + angle * i / steps), way, margin, walls) for i in range(steps + 1)):
            return angle
    return None


def can_go(x: float, y: float, heading: float, tx: float, ty: float, room: float = PLAN_MARGIN) -> bool:
    """Whether he can turn towards a spot and drive there without crossing the fence."""
    distance = math.hypot(tx - x, ty - y)
    if distance < 10:
        return True
    way = math.atan2(ty - y, tx - x)
    if plan_turn(x, y, heading, way, room) is None:
        return False
    x, y = after_turn(x, y, heading, way)
    steps = int(distance / 10) + 1
    return all(fits(x + (tx - x) * i / steps, y + (ty - y) * i / steps, way, room, OPEN_WALLS)
               for i in range(steps + 1))


def way_in(x: float, y: float, heading: float, face: tuple[float, float], way: float, others=(),
           quarters=(0, 1, -1, 2), room=0.0, touching=None, safe=None) -> list[tuple[float, float, float]] | None:
    """A route to stand square on to one side of a block, with room to drive straight in: places as (x, y, heading).

    face is the middle of the side he sees and way the direction he'd face to be square to it. touching is the room he needs
    while up against it, if less than elsewhere. safe(way) says whether he may push against it that way.
    """
    half = BLOCK_MM / 2
    bx, by = face[0] + half * math.cos(way), face[1] + half * math.sin(way)
    keep = [((bx, by), 78)] + [(o, AVOID_MM + 8) for o in others]

    def drive(ax, ay, facing, tx, ty) -> tuple[float, float] | None:
        """The heading he'd have after a turn and a straight drive, forwards or back, and what it costs."""
        far = math.hypot(tx - ax, ty - ay)
        if far < 4:
            return facing, 0.0
        for back in (False, True):
            aim = math.atan2(ty - ay, tx - ax) + (math.pi if back else 0.0)
            if (far > 100 and back) or plan_turn(ax, ay, facing, aim, room) is None:
                continue
            if any(path_distance(ax, ay, tx, ty, *o) < min(space, math.dist((ax, ay), o) - 1) for o, space in keep):
                return None
            if turn_knocks(ax, ay, facing, wrap(aim - facing), others):
                continue
            steps = int(far / 10) + 1
            if back and back_room(tx, ty, aim) < 0:
                continue
            sx, sy = after_turn(ax, ay, facing, aim)
            if all(fits(sx + (tx - sx) * i / steps, sy + (ty - sy) * i / steps, aim, room, OPEN_WALLS) for i in range(steps + 1)):
                return aim, far + 40 * abs(wrap(aim - facing))
        return None

    ends = []
    for quarter in quarters:
        a = wrap(way + quarter * math.pi / 2)
        c, s = math.cos(a), math.sin(a)
        if safe and not safe(a):
            continue
        if not fits(bx - (half + NOSE) * c, by - (half + NOSE) * s, a, room if touching is None else touching, OPEN_WALLS):
            continue  # no room for him against the block
        # Having lifted it he must back off, and he won't reverse towards a drop. He may be 4 degrees out by then
        stuck = min(back_room(bx - (half + NOSE) * c, by - (half + NOSE) * s, a + e) for e in (-0.07, 0.0, 0.07)) < BACK_OFF_MM
        beside = [o for o in others if (o[0] - bx) * c + (o[1] - by) * s < 10 - half]  # not one level with the block he wants, or beyond it
        for slant in SLANTS:  # a bit to one side will do, as he steers onto the line on the way in
            sc, ss = math.cos(a + slant), math.sin(a + slant)
            for stand in STANDS:
                if slant and stand < 105:
                    continue  # too short a run to straighten up in
                tx, ty = bx - (half + stand) * sc, by - (half + stand) * ss
                if fits(tx, ty, a + slant, room, OPEN_WALLS) and back_room(tx, ty, a + slant) >= 0:  # he backs off to here again
                    # The last run in counts too: he clipped block 2 on it, and later turned into it and shoved it towards the edge (a5)
                    gap = min((body_gap(tx + (bx - (half + NOSE) * c - tx) * i / 8, ty + (by - (half + NOSE) * s - ty) * i / 8, a + slant * (1 - i / 8), o)
                               for o in beside for i in range(9)), default=math.inf)
                    if gap < 33:
                        continue
                    ends.append((tx, ty, a + slant, 300 * abs(slant) + (250 if slant and stand < 130 else 0) + (300 if stuck else 0)  # little room to steer straight
                                 + (250 if gap < CURVE_GAP else 0)))
    best, least = None, math.inf
    for tx, ty, a, extra in ends:
        got = drive(x, y, heading, tx, ty)
        if got and got[1] + extra < least and plan_turn(tx, ty, got[0], a, room) is not None and not turn_knocks(tx, ty, got[0], wrap(a - got[0]), others):
            best, least = [(tx, ty, a)], got[1] + extra
    if best:
        return best
    xs, ys = [w[0] for w in OPEN_WALLS], [w[1] for w in OPEN_WALLS]
    for vx in range(int(min(xs)) + 30, int(max(xs)), 30):  # by way of somewhere else
        for vy in range(int(min(ys)) + 30, int(max(ys)), 30):
            first = drive(x, y, heading, vx, vy)
            if first is None:
                continue
            for tx, ty, a, extra in ends:
                if first[1] + extra + math.hypot(tx - vx, ty - vy) >= least:
                    continue
                then = drive(vx, vy, first[0], tx, ty)
                if (then and first[1] + then[1] + extra < least and plan_turn(tx, ty, then[0], a, room) is not None
                        and not turn_knocks(tx, ty, then[0], wrap(a - then[0]), others)):
                    best, least = [(vx, vy, first[0]), (tx, ty, a)], first[1] + then[1] + extra
    return best


# Spots a block could be, for searching: every 4 cm of the desk he can use, up to its edges.
CELLS = np.array([(x, y) for x in range(5, FRONT_EDGE - REAR - 15, 40) for y in range(20 - MOUSE_PAD_LEFT, RIGHT_EDGE - 15, 40)
                  if not (x < MONITOR_OUT - REAR and y < -MONITOR_LEFT)], float)


def covers(x: float, y: float, heading: float, tx, ty, sure: bool = False):
    """Whether he'd see a block at a spot (or many) from here with his head level. sure: well within view."""
    c, s = math.cos(heading), math.sin(heading)
    ahead = (tx - x) * c + (ty - y) * s - CAMERA_AHEAD - BLOCK_MM / 2
    across = np.abs((tx - x) * s - (ty - y) * c)
    near, far, wide = (85, 320, 0.33) if sure else (70, 370, 0.42)
    if body.get("dark"):  # his headlight doesn't reach further: he missed block 3 from 32 cm, twice (r71)
        far = 220 if sure else 260
    return (ahead > near) & (ahead < far) & (across < wide * ahead)


def hidden_from(x: float, y: float, tx, ty, blocks):
    """Whether a spot (or many) is behind one of these blocks, seen from here."""
    dx, dy = np.asarray(tx, float) - x, np.asarray(ty, float) - y
    far, way = np.hypot(dx, dy), np.arctan2(dy, dx)
    behind = np.zeros(far.shape, bool)
    for bx, by in blocks:
        gap = math.dist((bx, by), (x, y))
        behind |= (far > gap + 15) & (np.abs(np.angle(np.exp(1j * (way - math.atan2(by - y, bx - x))))) < math.atan2(28, gap))
    return behind


def views(x: float, y: float, heading: float, blocks):
    """Places he can get to and ways he can face there, with roughly how many seconds each takes: (cost, x, y, way)."""
    spots = [(x, y)] + [(vx, vy) for vx in range(20, FRONT_EDGE - REAR, 50) for vy in range(-270, RIGHT_EDGE, 50)]
    for i, (vx, vy) in enumerate(spots):
        cost, facing = 0.0, heading
        if i:
            far = math.hypot(vx - x, vy - y)
            if far < 40 or not can_go(x, y, heading, vx, vy) or drive_knocks(x, y, heading, vx, vy, blocks):
                continue
            facing = math.atan2(vy - y, vx - x)
            cost = 2.0 + far / CRUISE + abs(wrap(facing - heading))
        for step in range(12):
            way = wrap(heading + step * math.pi / 6)
            if fits(vx, vy, way, PLAN_MARGIN, OPEN_WALLS) and plan_turn(vx, vy, facing, way) is not None:
                # clipping a block with a corner as he turns there, only if there's nowhere else
                yield cost + abs(wrap(way - facing)) + 5.0 * turn_knocks(vx, vy, facing, wrap(way - facing), blocks), vx, vy, way


def next_view(x: float, y: float, heading: float, covered, blocks) -> tuple[float, float, float] | None:
    """Searching: where to look from next to see the most new ground for the time it takes. None once it's all been seen."""
    best, most, left = None, 0.0, {}
    for cost, vx, vy, way in views(x, y, heading, blocks):
        if (vx, vy) not in left:
            left[vx, vy] = ~covered & ~hidden_from(vx, vy, *CELLS.T, blocks)
        new = int((covers(vx, vy, way, *CELLS.T) & left[vx, vy]).sum())
        if new >= 3 and new / (2.0 + cost) > most:
            best, most = (vx, vy, way), new / (2.0 + cost)
    return best


def view_of(x: float, y: float, heading: float, tx: float, ty: float, blocks) -> tuple[float, float, float] | None:
    """The quickest place to get a good look at one spot from."""
    found = [v for v in views(x, y, heading, blocks) if math.dist(v[1:3], (tx, ty)) > 110]
    options = []
    for cost, vx, vy, way in found:
        aim = math.atan2(ty - vy, tx - vx)
        if (abs(wrap(aim - way)) < math.pi / 12 and fits(vx, vy, aim, PLAN_MARGIN, OPEN_WALLS) and covers(vx, vy, aim, tx, ty, True)
                and not hidden_from(vx, vy, tx, ty, blocks)):
            options.append((cost, vx, vy, aim))
    return min(options)[1:] if options else None


def find_hub() -> tuple[float, float]:
    """The roomiest spot straight out from the charger where he can turn all the way round."""
    turnable = [x for x in range(0, 400, 2)
                if all(fits(x, 0, math.radians(a), PLAN_MARGIN, OPEN_WALLS) for a in range(0, 360, 5))]
    if not turnable:
        raise StopRun("the fence is too narrow for him to turn round in")
    return min(turnable[len(turnable) // 2], max(turnable[0], FURTHEST_HUB)), 0.0


class Desk:
    def __init__(self, cli, feed=None, parked=False):
        self.feed = feed  # the map window, if there is one
        self.hub = find_hub()
        self.walls = WALLS
        self.cli = cli
        self.driver = get_ready(cli, parked, CARRY if body["holding"] else 32.0)
        self.driver.back_room = lambda: math.inf if self.parked else back_room(*self.where())
        self.driver.drive_scale = DRIVE_SCALE
        self.driver.drop_ahead = lambda: math.inf if self.parked else drop_ahead(*self.where())
        self.driver.gentle = lambda: bool(body["holding"])
        self.head_at, self.head_off = 0.0, {}
        self.pace, self.docking = 1.0, False
        self.set_pace()
        self.x = self.y = self.heading = 0.0
        # How far he really turns for each degree he counts: starts from recent runs, then calibrate() measures it.
        self.turn_scale = statistics.median(past_turn_scales() or [1.0])
        self.raw, self.origin = self.raw_pose(), getattr(cli.pose, "origin_id", None)
        self.bumps = []
        self.since = dict.fromkeys(SINCE, 0.0)
        self.look_ahead = None  # stands still and looks properly for blocks
        self.peek = None  # looks for blocks in front of him before a drive, once his memory of them is running
        self.shift = None  # block_play.py: moves a block out of his way, True if it has gone
        self.blocks = []  # where he last saw his blocks, to keep clear of them
        self.eyes = None
        self.doubt = None  # a look at the logo that didn't fit, to be checked by another
        self.far_seen = False  # he made out the charger, but too far off to read its logo
        self.near_turn = statistics.median(past_near_turns() or [NEAR_TURN])
        self.grips = learned("curve_grips", 0.15, 1.5)
        self.grip = statistics.median(self.grips or [0.6])  # what he really turns in a curve for each degree ordered
        self.curves = CURVES  # cozmo_alive.py --no-curves goes back to stopping for every turn
        self.straight_out = parked  # on the charger's centre line, as he hasn't been anywhere else yet
        self.home_x = None  # the start spot's distance from the logo, learned from the first look
        self.parked = parked
        self.visited = []  # where he has been, so he can go somewhere else
        self.aside = 0.0  # see PARK_ASIDE
        self.nearer = False  # going nearer to the logo to read it: see look_nearer()
        self.lost = False  # he turned out to be somewhere else, so where he put the blocks on his map is wrong too (r83)
        self.hints = []  # how far off, in degrees, the charger seemed to be in each picture too poor to be sure of
        self.unseen = 0  # drives since he last checked his place by the logo
        self.edges = []  # when he met one inside the fence
        self.unsure = False  # he can't find the logo, so no reversing until he has
        self.slipped = False  # he has pushed against a block since he last saw the logo, so his wheels may have slipped
        self.busy = False  # on the ramp, where he mustn't stop to chat
        if parked:  # his back is against the charger's back wall, just in front of the logo
            self.x = float(3 - LOGO_BEHIND)
            self.home_x = float(LOGO_BEHIND + REAR)

    def set_pace(self, went: tuple[float, float] | None = None) -> None:
        """How fast to go until the next look at the logo: whichever pace has best kept him where he thought he was (cozmo_learn.py).
        went: how far out he turned to be this time, in mm and radians, for the pace he has just used."""
        if went and self.since["driven"] + 60 * self.since["all_turn"] > 250:  # far enough to say something
            learner.note("pace", went[0] < 25 and abs(went[1]) < math.radians(4), self.pace, out=round(went[0]), turned=round(math.degrees(went[1]), 1),
                         drove=round(self.since["driven"]), spun=round(self.since["all_turn"], 1))
        if self.docking:
            return
        self.pace = learner.choose("pace", PACES, worth=PACE_WORTH)
        self.driver.cruise, self.driver.turn_cruise = CRUISE * self.pace, TURN_CRUISE * self.pace

    def raw_pose(self) -> tuple[float, float, float]:
        pose = self.cli.pose
        return pose.position.x, pose.position.y, pose.rotation.angle_z.radians

    def where(self) -> tuple[float, float, float]:
        """Adds up his movement since the last call. Must be called often while he turns."""
        x, y, angle = self.raw_pose()
        origin = getattr(self.cli.pose, "origin_id", None)
        if origin != self.origin:  # pycozmo starts his count again whenever he seems to have been put down, such as after pressing
            self.origin, self.raw = origin, (x, y, angle)  # on a block (r112: his map jumped 40 cm). That isn't a move
            print("  his own count started again: he pressed on something, or was put down", flush=True)  # he was 33 cm from his map and nothing said why
        dx, dy, turned = x - self.raw[0], y - self.raw[1], wrap(angle - self.raw[2])
        between = self.raw[2] + turned / 2
        ahead = (dx * math.cos(between) + dy * math.sin(between)) * DRIVE_SCALE
        self.raw = (x, y, angle)
        middle = self.heading + turned * self.turn_scale / 2
        self.x += ahead * math.cos(middle)
        self.y += ahead * math.sin(middle)
        before, self.heading = self.heading, wrap(self.heading + turned * self.turn_scale)
        self.x, self.y = after_turn(self.x, self.y, before, self.heading)
        if self.driver.moving not in ("forward", "back"):  # turning on the spot, or the last bit of it as he stops
            self.x += SLIDE[0] * abs(turned)
            self.y += SLIDE[1] * abs(turned)
        since = self.since  # what he has done since the last look at the logo, to find out why he drifts
        since["net_turn"] += turned
        since["all_turn"] += abs(turned)
        since["turn_x"] += abs(turned) * math.cos(middle)
        since["turn_y"] += abs(turned) * math.sin(middle)
        since["drive_x"] += ahead * math.cos(middle)
        since["drive_y"] += ahead * math.sin(middle)
        since["driven"] += abs(ahead)
        if self.feed:
            self.feed.at(self.x, self.y, self.heading)
        return self.x, self.y, self.heading

    def say(self, text: str) -> None:
        print(text, flush=True)
        if self.feed:
            self.feed.put(say=text)

    def ok(self, margin: float = 0.0) -> bool:
        return fits(*self.where(), margin, self.walls)

    def staying_in(self):
        """A check for a straight drive. If a look has just shown he is a little over the fence, he may drive back in."""
        for margin in (0.0, LAST_ROOM, 2 * LAST_ROOM):
            if self.ok(margin):
                return lambda: self.ok(margin)
        raise StopRun("he is outside his fence")

    def in_the_way(self, distance: float) -> tuple[float, float] | None:
        """A block he'd hit by driving straight on this far."""
        x, y, heading = self.x, self.y, self.heading
        c, s = math.cos(heading), math.sin(heading)
        steps = max(1, math.ceil(distance / 12))
        for b in list(self.blocks):
            if math.dist(b, (x, y)) > distance + 135:
                continue
            least = min(KNOCK, reach_gap(x, y, heading, b) - 2)  # beside him already, it's only in the way if he'd get closer
            if any(reach_gap(x + distance * i / steps * c, y + distance * i / steps * s, heading, b) < least for i in range(1, steps + 1)):
                return b
        return None

    def turn_past(self, x: float, y: float, now: float, angle: float) -> float | None:
        """A turn that would knock a block: the other way round to the same place, if that doesn't. None if neither will do."""
        if not turn_knocks(x, y, now, angle, self.blocks):
            return angle
        other = angle - math.copysign(math.tau, angle)
        steps = math.ceil(abs(other) / math.radians(5))
        if abs(other) < math.radians(300) and not turn_knocks(x, y, now, other, self.blocks) and all(
                fits(*after_turn(x, y, now, way := now + other * i / steps), way, 0.0, OPEN_WALLS) for i in range(steps + 1)):
            return other
        return None

    def ease_clear(self, target: float) -> bool:
        """A block is too near for him to turn to this way: straight back or forward a little first, to the nearest place where he can."""
        x, y, heading = self.where()
        c, s = math.cos(heading), math.sin(heading)
        for far in range(10, 101, 10):
            for sign in (-1, 1):
                nx, ny = x + sign * far * c, y + sign * far * s
                angle = plan_turn(nx, ny, heading, target, 0.0)
                if angle is None or self.turn_past(nx, ny, heading, angle) is None or (sign < 0 and back_room(nx, ny, heading) < 10):
                    continue
                if not all(fits(x + sign * d * c, y + sign * d * s, heading, BLOCK_ROOM, OPEN_WALLS) for d in range(10, far + 1, 10)):
                    continue
                if any(reach_gap(x + sign * d * c, y + sign * d * s, heading, b) < min(KNOCK, reach_gap(x, y, heading, b) - 1)
                       for d in range(10, far + 1, 10) for b in self.blocks):
                    continue
                self.say(f"  a block is too near to turn here, so {far} mm {'back' if sign < 0 else 'forward'} first")
                why, _ = self.driver.travel("back" if sign < 0 else "forward", far, lambda: self.ok(LAST_ROOM), speed=SPEED)
                time.sleep(0.3)
                self.where()
                return why == "done"
        return False

    def met_edge(self, gone: float, back: float = BACK_UP_MM) -> float:
        """He has met an edge inside the fence, so his map is out. Take his place from the edge, back off as ever, and look at the logo next.
        Ends the run if the edge doesn't settle it, or it's the third in five minutes. Returns how far he backed off."""
        time.sleep(0.3)
        self.driver.check()
        x, y, heading = self.where()
        real = edge_met(x, y, heading)
        which = "front" if real and real[0] != x else "right"
        if which not in EDGE_FIXES:
            real = None
        now = time.monotonic()
        self.edges = [t for t in self.edges if now - t < 300] + [now]
        if real:
            self.x, self.y = real  # before backing off, as back_room() goes by it
        _, back = self.driver.travel("back", min(back, gone))
        if real is None or len(self.edges) > 2:
            raise StopRun("he met an edge inside the fence, so he isn't where he thinks he is")
        self.say(f"  that was the {which} edge, so he was {math.dist(real, (x, y)):.0f} mm nearer it than he thought. He's put that right")
        if self.feed:
            self.feed.put(fix=((x, y), real))
        self.unseen, self.unsure = max(self.unseen, CHECK_EVERY), True  # reversing with more room until the logo says the same
        return back

    def report(self, why: str) -> None:
        x, y, _ = self.where()
        side = "right" if y > 0 else "left"
        self.say(f"{(x + REAR) / 10:.0f} cm out from the charger, {abs(y) / 10:.0f} cm to your {side}: {why}")

    def face(self, heading: float) -> None:
        self.off_charger()
        again, eased = 0, False
        for _ in range(5):
            x, y, now = self.where()
            if abs(wrap(heading - now)) < math.radians(2):
                return
            # Choose the roomiest turn. He shifts a few mm as he turns, so only LAST_ROOM cuts one short.
            for margin in (12.0, PLAN_MARGIN, 0.0, LAST_ROOM):
                angle = plan_turn(x, y, now, heading, margin)
                if angle is not None:
                    break
            if angle is None:
                if self.back_out():
                    continue
                if not self.boxed:  # make_room() may turn him a little itself
                    self.boxed = True
                    try:
                        if self.make_room():
                            continue
                    finally:
                        self.boxed = False
                raise StopRun("there isn't room to turn here")
            if abs(angle) > math.radians(12) and not self.parked:
                past = self.turn_past(x, y, now, angle)
                if past is None and not eased and not self.busy:  # busy with a block, it matters just where he stands
                    eased = True
                    if self.ease_clear(heading):
                        continue
                angle = angle if past is None else past
            if not self.driver.turn(angle / self.turn_scale, lambda: self.ok(LAST_ROOM)):
                time.sleep(0.3)
                self.driver.check()  # says so if he was picked up
                if self.driver.turn_ended == "too slow":
                    continue  # he sticks now and then on a small turn, so try again
                ended = self.driver.turn_ended
                self.until_still()  # late news from him can look like a jump over the fence (r175: he turned 57 degrees more after the stop)
                if ended == "fence" and again < 2 and self.ok(LAST_ROOM):
                    again += 1
                    self.say("  a turn stopped early, but he's well inside, so he's carrying on")
                    continue
                if ended == "blocked" and again < 2:
                    again += 1
                    self.say(f"  something stopped him turning ({self.driver.stuck}), so he's easing off and backing away from it")
                    self.slipped = True  # his treads have slid, so his place on the map is out
                    self.unseen += 2
                    self.driver.turn(-math.copysign(math.radians(12), angle), lambda: self.ok(2 * LAST_ROOM))
                    if back_room(*self.where()) > 65:
                        self.driver.travel("back", 40, lambda: self.ok(2 * LAST_ROOM), speed=SPEED)
                    continue
                x, y, now = self.where()
                raise StopRun(f"a turn was cut short ({ended}) at {x:.0f}, {y:.0f} mm, "
                              f"{math.degrees(now):.0f} degrees, turning to {math.degrees(heading):.0f}")
            time.sleep(0.05)  # turn() has waited until he was still

    def until_still(self, longest: float = 3.0) -> None:
        """Wait until his heading has stopped changing for 0.4 s."""
        end, last, since = time.monotonic() + longest, self.where()[2], time.monotonic()
        while time.monotonic() < end and time.monotonic() - since < 0.4:
            time.sleep(0.05)
            now = self.where()[2]
            if abs(wrap(now - last)) > math.radians(1):
                last, since = now, time.monotonic()

    def off_charger(self) -> None:
        """Nose to the charger after a close look he may be too near it to turn (r60). Then straight back a little first."""
        x, y, heading = self.where()
        if self.parked or self.busy or x > 60 or math.cos(heading) > -0.9 or abs(y) > 45:
            return
        if any(plan_turn(x, y, heading, 0.0, margin) is not None for margin in (0.0, LAST_ROOM)):
            return
        for far in range(10, 81, 10):
            tx, ty = x - far * math.cos(heading), y - far * math.sin(heading)
            if plan_turn(tx, ty, heading, 0.0, 0.0) is not None:
                self.say(f"  too near the charger to turn, so {far} mm back first")
                self.driver.travel("back", far, lambda: self.ok(LAST_ROOM - 10), speed=SPEED)
                return

    def way_to(self, seat) -> float:
        x, y, _ = self.where()
        return math.atan2(seat[1] - y, seat[0] - REAR - x)

    def onto_the_desk(self) -> None:
        """His map has him hanging over an edge or in the monitor, and he's standing on the desk, so the map is wrong: take the nearest place he can be."""
        x, y, heading = self.where()
        if fits(x, y, heading, LAST_ROOM, OPEN_WALLS):
            return
        for far in range(5, 81, 5):
            spots = [(x + far * math.cos(a), y + far * math.sin(a)) for a in (i * math.pi / 12 for i in range(24))]
            spots = [s for s in spots if fits(*s, heading, LAST_ROOM, OPEN_WALLS)]
            if spots:
                self.x, self.y = min(spots, key=lambda s: math.dist(s, self.hub))
                self.say(f"  his map had him {far} mm further out than he can be, so he's corrected it")
                return

    boxed = False  # face() is getting him out of a tight spot

    def make_room(self) -> bool:
        """Boxed in by the fence: turn a little if need be, then go straight forward or back to where he can turn freely."""
        if self.shuffle(list(OPEN_WALLS)):
            return True
        x, y, _ = self.where()
        if x < 260 and y < -40:  # beside the monitor, where the fence is well short of it
            with near_monitor():
                walls = [(wx, MONITOR_GAP - MONITOR_LEFT if wy == NEAR_MONITOR - MONITOR_LEFT else wy) for wx, wy in OPEN_WALLS]
                if self.shuffle(walls):
                    return True
        return self.back_out()

    def shuffle(self, walls, looked: bool = False) -> bool:
        """make_room()'s move, to where he can turn freely inside these walls. On the way there he keeps inside OPEN_WALLS."""
        x, y, heading = self.where()
        best, least = None, math.inf
        for spare in (0.0, BLOCK_ROOM):  # how much room he must have at the end
            for degrees in range(-90, 91, 5):
                way = heading + math.radians(degrees)
                if degrees and plan_turn(x, y, heading, way, LAST_ROOM + 2) is None:
                    continue
                c, s = math.cos(way), math.sin(way)
                now = next((m for m in (0.0, -6.0, -12.0) if fits(x, y, way, m, OPEN_WALLS)), -20.0)
                for sign in (1, -1):
                    for far in range(10, 121, 10):
                        nx, ny = x + sign * far * c, y + sign * far * s
                        if not fits(nx, ny, way, now, OPEN_WALLS) or any(
                                math.dist((nx, ny), b) < min(turn_room() - 4, math.dist((x, y), b) - 1) for b in self.blocks):
                            break
                        cost = far + 1.2 * abs(degrees)
                        if cost < least and fits(nx, ny, way, spare, walls) and all(
                                fits(nx, ny, way + math.radians(a), spare, walls) for a in range(0, 360, 15)):
                            best, least = (way, sign * far, now), cost
            if best:
                break
        if best is None:
            return False
        way, far, now = best
        if far > 0 and self.look_ahead and not looked:  # there may be a block he doesn't know of (a pretend rescue pushed his stack)
            self.look_ahead()
            return self.shuffle(walls, True)
        self.say(f"  making room: turning {math.degrees(wrap(way - heading)):.0f} degrees, then {far} mm")
        if abs(wrap(way - heading)) > math.radians(2):
            self.face(way)
        why, _ = self.driver.travel("forward" if far > 0 else "back", abs(far), lambda: self.ok(now - 4), speed=SPEED)
        time.sleep(0.3)
        self.where()
        return why == "done"

    def back_out(self) -> bool:
        """Straight back to where he can turn, when what he carries is too near the charger or monitor for anything else (r62).

        Backing away only takes it further from them, so on the way only his own body has to be inside the fence.
        """
        x, y, heading = self.where()
        c, s = math.cos(heading), math.sin(heading)

        def body_fits(ax, ay, room) -> bool:
            held, body["holding"] = body["holding"], False
            try:
                with beside_charger(x < 60):  # he may have gone in for a block there
                    return fits(ax, ay, heading, room, OPEN_WALLS)
            finally:
                body["holding"] = held

        if self.parked:
            return False
        for far in range(20, 131, 10):
            nx, ny = x - far * c, y - far * s
            if not body_fits(nx, ny, LAST_ROOM) or any(math.dist((nx, ny), b) < min(80, math.dist((x, y), b) - 1) for b in self.blocks):
                return False
            if all(fits(nx, ny, heading + math.radians(a), BLOCK_ROOM, OPEN_WALLS) for a in range(0, 360, 15)):
                self.say(f"  no room to turn, so {far} mm straight back first")
                why, _ = self.driver.travel("back", far, lambda: body_fits(*self.where()[:2], LAST_ROOM - 6), speed=SPEED)
                time.sleep(0.3)
                self.where()
                return why == "done"
        return False

    def face_way(self, way: float, room: float = 0.0) -> bool:
        """Turn on the spot to face this way, if there's room."""
        x, y, heading = self.where()
        if plan_turn(x, y, heading, way, room) is None:
            return False
        self.face(way)
        return True

    def way_round(self, x: float, y: float, heading: float, tx: float, ty: float) -> list[tuple[float, float]] | None:
        """Places to drive to in turn to get there: straight if he can, or by way of one other. None if neither fits."""
        def clear(ax, ay, facing, bx, by) -> bool:
            return not drive_knocks(ax, ay, facing, bx, by, self.blocks)

        # Tucked in by the fence he may use a little of the gap beyond it to get out again.
        room = next((r for r in (PLAN_MARGIN, 0.0, BLOCK_ROOM, LAST_ROOM) if fits(x, y, heading, r, OPEN_WALLS)), LAST_ROOM)
        for room in dict.fromkeys((room, 0.0, BLOCK_ROOM, LAST_ROOM)):
            way = self.way_with(room, clear, x, y, heading, tx, ty)
            if way:
                return way
        return None

    def open_way(self, x: float, y: float, heading: float, tx: float, ty: float, blocks) -> bool:
        """Whether he could really drive there, straight or by way of one other place, with these blocks about. way_round() also gives routes that squeeze
        past the fence, and those only get him out of a corner: his drives stop at the fence. By trusting one he shut himself in (a pretend outing)."""
        def clear(ax, ay, facing, bx, by) -> bool:
            return not drive_knocks(ax, ay, facing, bx, by, blocks)

        for room in (PLAN_MARGIN, 0.0):
            way = self.way_with(room, clear, x, y, heading, tx, ty)
            if way and clear(x, y, heading, *way[0]) and (len(way) == 1 or clear(*way[0], math.atan2(way[0][1] - y, way[0][0] - x), *way[1])):
                return True
        return False

    def way_with(self, room, clear, x, y, heading, tx, ty) -> list[tuple[float, float]] | None:
        """way_round() with this much room needed on the first drive."""
        if can_go(x, y, heading, tx, ty, room) and clear(x, y, heading, tx, ty):
            return [(tx, ty)]
        best, least = None, math.inf
        for vx in range(20, FRONT_EDGE - REAR, 35):
            for vy in range(-270, RIGHT_EDGE, 35):
                far, facing = math.dist((x, y), (vx, vy)) + math.dist((vx, vy), (tx, ty)), math.atan2(vy - y, vx - x)
                if (math.dist((x, y), (vx, vy)) > 25 and far < least and can_go(x, y, heading, vx, vy, room)
                        and can_go(vx, vy, facing, tx, ty) and clear(x, y, heading, vx, vy) and clear(vx, vy, facing, tx, ty)):
                    best, least = [(vx, vy), (tx, ty)], far
        return best or ([(tx, ty)] if can_go(x, y, heading, tx, ty, room) else None)

    def curve_to(self, tx: float, ty: float, facing: float | None = None):
        """A curve there, turning as he drives (the owner asked), or None if stopping to turn is quicker or there's no room."""
        if not self.curves or self.parked:
            return None
        start = self.where()
        room = next((r for r in (PLAN_MARGIN, 0.0) if fits(*start, r, OPEN_WALLS)), None)
        if room is None:  # over the line already, and only a careful straight drive gets him out of that
            return None
        gap = CURVE_GAP + (6 if body["holding"] else 0)  # he holds his line less well with one up
        blocks = [(b, min(gap, reach_gap(*start, b) - 1)) for b in self.blocks]  # his corners count too (a pretend push)
        behind = 60 if self.unsure else 10

        def clear(x, y, h) -> bool:
            return fits(x, y, h, room, OPEN_WALLS) and all(reach_gap(x, y, h, b) > far for b, far in blocks)

        return cozmo_curves.plan(start, (tx, ty), facing, clear, self.driver.cruise, lambda x, y, h: back_room(x, y, h) > behind, grip=self.grip)

    def drive_curve(self, path) -> tuple[str, float]:
        follower, known = cozmo_curves.Follower(path, self.driver.cruise, grip=self.grip), list(self.blocks)

        def clear() -> bool:
            if not self.ok(0.0):
                return False
            here = self.where()
            for b in list(self.blocks):  # with one up he strays further from the line he planned
                gap = reach_gap(*here, b)
                if gap < min(KNOCK - 1, nearest.setdefault(b, gap) - 2):
                    return False
            new = [b for b in self.blocks if all(math.dist(b, o) > 20 for o in known)]  # one he has just spotted, or that isn't where he thought
            return all(reach_gap(*p[:3], b) > KNOCK for p in path.points[follower.at::3] for b in new)

        began, nearest = time.monotonic(), {}
        why, gone = self.driver.curve(follower, self.where, clear)
        grip = follower.turned / follower.ordered if abs(follower.ordered) > 0.5 else None
        if grip and why == "done" and 0.15 < grip < 1.5:
            self.grip = max(0.2, min(1.2, statistics.median(self.grips[-9:] + [grip])))
            self.grips.append(grip)
            learn("curve_grips", grip)
        with open(PICTURES / "curves.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps({"at": round(time.time()), "why": why, "gone": round(gone), "took": round(time.monotonic() - began, 1), "back": path.back,
                                  "radius": path.radius, "length": round(path.length), "off": round(follower.worst, 1), "grip": grip and round(grip, 3),
                                  "end": [round(v, 2) for v in self.where()], "aim": [round(v, 2) for v in path.points[-1][:3]]}) + "\n")
        return why, gone

    def go_to(self, tx: float, ty: float, facing: float | None = None) -> str:
        """facing: how he should end up, if it matters. Only a curve can do that, so check it afterwards."""
        x, y, heading = self.where()
        if math.hypot(tx - x, ty - y) < 10:
            return "done"
        path = self.curve_to(tx, ty, facing)
        if path:
            why, gone = self.drive_curve(path)
            self.report(f"{why}, in a curve{' backwards' if path.back else ''}")
            if why == "edge":
                self.met_edge(gone)
                return why
            time.sleep(0.15)
            if why == "done":
                return why
            if why == "bump" and not path.back:
                x, y, heading = self.where()
                self.bumps.append((x + NOSE * math.cos(heading), y + NOSE * math.sin(heading)))
                self.driver.travel("back", min(BACK_UP_MM, gone))
                if len(self.bumps) >= 3:
                    raise StopRun("he keeps bumping into things")
                return why
            x, y, heading = self.where()  # cut short, so the careful way from here
        if (self.blocks and self.shift and math.dist((tx, ty), self.hub) < 60 and fits(x, y, heading, 0.0, OPEN_WALLS)
                and not self.open_way(x, y, heading, tx, ty, self.blocks)):
            blocks = list(self.blocks)  # shut in, on his way back to the middle: is it one block that does it?
            bar = next((b for b in sorted(blocks, key=lambda b: math.dist(b, (x, y))) if self.open_way(x, y, heading, tx, ty, [o for o in blocks if o != b])), None)
            if bar and self.shift(bar):  # it can't be asked to move one twice running
                return self.go_to(tx, ty)
            x, y, heading = self.where()
        way = self.way_round(x, y, heading, tx, ty)
        if way is None and self.make_room():  # a straight line would clip the fence, so shuffle clear and go round
            x, y, heading = self.where()
            way = self.way_round(x, y, heading, tx, ty)
        if way and len(way) == 2 and self.go_to(*way[0]) == "done":
            x, y, _ = self.where()
        if plan_turn(x, y, self.heading, math.atan2(ty - y, tx - x), LAST_ROOM) is None and self.make_room():
            x, y, _ = self.where()
        nose = NOSE_HEAVY if body["holding"] else 0.0  # he turns about a point this far ahead, so that's where to aim from
        for _ in range(2):  # again if he had to move first, to have room to turn
            aim = math.atan2(ty - y - nose * math.sin(self.heading), tx - x - nose * math.cos(self.heading))
            angle = wrap(aim - self.heading)
            if (body["holding"] or any(math.dist((x, y), b) < 130 for b in body["stacks"])) and abs(angle) > math.radians(12) and self.turn_past(
                    x, y, self.heading, angle) is None and not self.ease_clear(aim):
                self.say("  no room to turn without knocking a block")  # empty-handed he'd only nudge a loose one, which beats being stuck
                return "block"
            self.face(math.atan2(ty - y - nose * math.sin(self.heading), tx - x - nose * math.cos(self.heading)))
            was, (x, y, _) = (x, y), self.where()
            if math.dist(was, (x, y)) < 9 + 2 * nose:
                break
        distance = math.hypot(tx - x, ty - y)
        if self.peek:
            self.peek(distance)  # a look for blocks first
        if self.in_the_way(distance):
            self.say("  there's a block in the way")
            at = self.in_the_way(distance)
            if at is None or math.dist(at, (tx, ty)) < 88 or not (self.shift and self.shift(at)):  # beside where he's going, it isn't barring his way
                return "block"
            return self.go_to(tx, ty)  # it can't be asked to move one twice running: see shift_block()
        staying = self.staying_in()

        def clear() -> bool:
            return staying() and not self.in_the_way(math.hypot(tx - self.x, ty - self.y))

        why, gone = self.driver.travel("forward", distance, clear)
        x, y, heading = self.where()
        if why == "fence" and staying():
            why = "block"  # he has just spotted one
        self.report(why)
        if why == "edge":
            self.met_edge(gone)
            return why
        if why == "bump":
            self.bumps.append((x + NOSE * math.cos(heading), y + NOSE * math.sin(heading)))
        if why in ("bump", "fence"):
            self.driver.travel("back", min(BACK_UP_MM, gone))
        if len(self.bumps) >= 3:
            raise StopRun("he keeps bumping into things")
        time.sleep(0.3)
        return why

    def find_edge(self) -> None:
        """Straight out from the start spot, past the fence, until his sensor meets the front edge. Then back 5 cm.

        Only with the owner's hand ready. It shows whether his counting and the map's edge match the real desk.
        """
        def anywhere() -> bool:
            self.where()  # keeps his place, and the map, up to date
            return True

        why, gone = self.driver.travel("forward", EDGE_SEARCH, anywhere)
        x, y, _ = self.where()
        self.say(f"{why}: he counted {gone / 10:.1f} cm from the start spot")
        time.sleep(0.5)
        self.driver.check()
        if why != "edge":
            raise StopRun(f"he didn't find the edge ({why})")
        found, expected = x + REAR + SENSOR_AHEAD, FRONT_EDGE
        _, back = self.driver.travel("back", BACK_UP_MM, anywhere)
        time.sleep(0.3)
        x, _, _ = self.where()
        self.say(f"The map has the front edge {expected / 10:.1f} cm from the charger. He found it at about {found / 10:.1f} cm. "
                 f"He backed up {back / 10:.1f} cm, so the gap from the charger's front to his back should now be "
                 f"{x / 10:.1f} cm.")

    def next_target(self, in_view: bool = False) -> tuple[float, float] | None:
        """A spot he can reach, and get back to the hub from, as far as possible from where he has been lately.

        in_view: only spots with a good view of the charger's logo. He'll turn when he gets there, so not beside a block if there's anywhere else.
        """
        return self.pick_target(in_view, TURN_MM) or (self.pick_target(in_view, AVOID_MM) if self.blocks else None)

    def pick_target(self, in_view: bool, clear: float) -> tuple[float, float] | None:
        x, y, heading = self.where()
        xs, ys = [w[0] for w in OPEN_WALLS], [w[1] for w in OPEN_WALLS]
        lately = self.visited[-REMEMBER:] + [(x, y)]
        best, best_gap, found = None, 0.0, 0
        room = PLAN_MARGIN + DRIFT * self.unseen  # into the corners only when he is sure of his place
        for _ in range(600):
            tx, ty = random.uniform(min(xs), max(xs)), random.uniform(min(ys), max(ys))
            if math.hypot(tx - x, ty - y) < 40 or (in_view and not self.can_see(tx, ty)):
                continue
            gap = min(math.hypot(tx - vx, ty - vy) for vx, vy in lately)
            if gap <= best_gap:
                continue
            way = math.atan2(ty - y, tx - x)
            back = math.atan2(self.hub[1] - ty, self.hub[0] - tx)
            if (plan_turn(tx, ty, way, back, room) is not None
                    and can_go(x, y, heading, tx, ty) and can_go(tx, ty, way, *self.hub)
                    and all(path_distance(x, y, tx, ty, *b) > AVOID_MM for b in self.bumps + self.blocks)
                    and all(math.dist((tx, ty), b) > clear + turn_room() - TURN_MM for b in self.blocks)
                    and not drive_knocks(x, y, heading, tx, ty, self.blocks)):
                best, best_gap, found = (tx, ty), gap, found + 1
                if found >= 6:  # good enough, and keeps him a little unpredictable
                    break
        return best

    def reachable(self, x: float, y: float, heading: float, tx: float, ty: float) -> bool:
        """Whether he can get from one place to another with room to spare, and back to the hub from there."""
        if math.hypot(tx - x, ty - y) < 10:
            return False
        way = math.atan2(ty - y, tx - x)
        back = math.atan2(self.hub[1] - ty, self.hub[0] - tx)
        return (plan_turn(tx, ty, way, back, PLAN_MARGIN + DRIFT * min(self.unseen, CHECK_EVERY - 1)) is not None
                and can_go(x, y, heading, tx, ty) and can_go(tx, ty, way, *self.hub)
                and all(path_distance(x, y, tx, ty, *b) > AVOID_MM for b in self.bumps + self.blocks)
                and all(math.dist((tx, ty), b) > turn_room() for b in self.blocks) and not drive_knocks(x, y, heading, tx, ty, self.blocks))

    def can_see(self, x: float, y: float) -> bool:
        """Whether the charger's logo should be in good view from here."""
        out = x + self.home_x
        return 110 <= math.hypot(out, y) - CAMERA_AHEAD <= 280 and abs(y) <= 0.6 * out

    def leave_charger(self, steer=None, already: float = 0.0) -> None:
        """Straight down the ramp. Tipping forward, his edge sensor sees a drop that isn't there, so it is ignored
        for RAMP_MM only. That ends about 30 cm short of the desk's front edge.

        already: how far down the ramp he is to begin with. It comes off RAMP_MM, which counts from where he parks."""
        def moving() -> bool:
            self.where()
            return True

        driver = self.driver
        driver.max_tilt, driver.ignore_edge, self.busy = RAMP_TILT, True, True
        self.cli.conn.send(EnableStopOnCliff(enable=False))
        try:
            time.sleep(0.2)  # the last report's edge still counts until the next one, and would stop him before he starts
            why, _ = driver.travel("forward", RAMP_MM - max(0.0, already), moving, steer, SPEED)
            time.sleep(0.5)
        finally:
            driver.ignore_edge, driver.max_tilt, self.busy = False, MAX_TILT, False
            self.cli.conn.send(EnableStopOnCliff(enable=True))
        time.sleep(0.2)  # a few fresh reports with everything back on
        driver.check()
        self.report(f"off the charger ({why})")
        if why != "done" or on_charger(self.cli):
            raise StopRun("he couldn't get off the charger")
        if driver.edge:
            raise StopRun("he is off the ramp but still sees an edge")
        self.parked = False

    def set_off(self, look_first: bool = False) -> None:
        """From his charger or the start spot to the roomiest place. Safe to call again if it was interrupted."""
        if self.parked:
            self.leave_charger()
        self.walls = WALLS
        way_out = self.hub[0] - self.where()[0]
        if way_out > 10:
            why, _ = self.driver.travel("forward", way_out, self.ok)
            self.report(why)
            if why != "done":
                hint = ". If he was on his charger, push him right back until it charges" if why == "edge" else ""
                raise StopRun(f"he couldn't leave the start spot ({why}){hint}")
        self.walls = OPEN_WALLS
        if look_first and not (self.straight_out and self.measured()):
            self.calibrate()

    def may_be_out(self) -> float:
        """How far out he could be by now, in mm. In his last 700 looks at the logo 98 in 100 were within this: he loses his place by turning, hardly by driving."""
        return min(65.0, 35.0 + 3.0 * self.since["all_turn"])

    def measured(self) -> bool:
        """Whether he has measured his turning and how he sees the logo lately. Then he needn't spin before setting off."""
        when = learned("calibrated", 0, math.inf)
        return bool(when) and time.time() - when[-1] < FRESH_S and len(past_turn_scales()) >= 5 and len(past_near_turns()) >= ENOUGH

    def leg(self, look: bool = True) -> bool:
        """One drive to somewhere he hasn't been lately. False if there's no way on.

        Every few drives he picks somewhere with a view of the logo and checks his place by it from there.
        """
        self.straight_out = False
        if look and self.since["all_turn"] > 11:  # turning loses him his place too, about 2 mm a radian
            self.unseen = max(self.unseen, CHECK_EVERY - 1)
        due = look and self.unseen >= CHECK_EVERY - 1
        target = self.next_target(due) or self.next_target()
        if target is None:
            self.go_to(*self.hub)  # a look may have shown he was off his spot; try again from the roomiest place
            target = self.next_target()
            if target is None and self.unseen and self.glance():  # the less sure of his place he is, the more room he wants (a pretend outing cut short)
                self.unseen = 0
                target = self.next_target()
            if target is None:
                return False
        self.unseen += 1
        self.go_to(*target)
        self.visited.append(target)
        if look and self.unseen >= CHECK_EVERY:
            if self.glance():
                self.unseen = 0
            elif self.unseen > CHECK_EVERY:
                self.go_to(*self.hub)
                self.face(math.pi)
                self.search()
                self.unseen = 0
        return True

    def wander(self, seconds: float, look_first: bool = False) -> None:
        self.set_off(look_first)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not self.leg(look_first):
                self.say("No clear way on, so he's heading home.")
                return

    def glance(self) -> bool:
        """Turn to the logo from where he is and correct his place by it, if it should be in good view."""
        x, y, heading = self.where()
        if not self.can_see(x, y):
            return False
        way = math.atan2(-y, -(x + self.home_x))
        if plan_turn(x, y, heading, way) is None:
            return False
        self.face(way)
        return self.look() is not None

    def go_home(self) -> None:
        """Back to the start spot, facing out. He reverses the last part, over ground he drove at the start."""
        for _ in range(4):
            x, y, _ = self.where()
            if math.hypot(x - self.hub[0], y) < 12:
                break
            self.go_to(*self.hub)
        else:
            raise StopRun("he couldn't get back in front of the charger")
        self.face(0.0)
        self.walls = WALLS
        why, _ = self.driver.travel("back", max(0.0, self.where()[0] - 5), self.ok)
        x, y, heading = self.where()
        print(f"home ({why}). By his own count: {x:.0f} mm out, {y:.0f} mm to your right, "
              f"turned {math.degrees(heading):.0f} degrees", flush=True)

    def still(self, seconds: float) -> None:
        """Wait until his wheels and head have been still this long, so no picture from before then is used."""
        time.sleep(max(0.0, min(seconds, max(self.head_at, self.driver.stopped_at) + seconds - time.monotonic())))

    def aim_head(self, angle: float) -> None:
        """Point his head and wait until it's there. Left tilted up after a chat, he once searched the ceiling for the logo."""
        usual = self.head_off.get(round(angle, 2))  # at some angles it always stops a few degrees off, and he needn't find that out again each time
        if usual is not None and abs(self.cli.head_angle.radians - angle - usual) < 0.015:
            return
        self.head_at = time.monotonic() + 0.8
        for go in range(3):
            if abs(self.cli.head_angle.radians - angle) > 0.03:
                self.cli.set_head_angle(angle, max_speed=5.0)
            began = still = time.monotonic()
            last = self.cli.head_angle.radians
            while time.monotonic() < began + 0.8:
                now = self.cli.head_angle.radians
                if abs(now - angle) <= 0.03:
                    self.head_at = time.monotonic()
                    return
                if abs(now - last) > 0.004:
                    last, still = now, time.monotonic()
                if go and abs(now - angle) < 0.08 and time.monotonic() - max(still, began) > 0.25:
                    self.head_at = still
                    self.head_off[round(angle, 2)] = now - angle
                    return  # asked twice and it has stopped a few degrees off. Waiting longer never helped (142 times by r87)
                time.sleep(0.02)
        self.say(f"  his head won't go where it should (it's at {math.degrees(self.cli.head_angle.radians):.0f} degrees)")

    def look(self, max_twist: float = 35) -> float | None:
        """Facing the logo, use it to correct where he thinks he is.

        Returns how far he had twisted, in radians, or None if he can't see it well enough.
        """
        if self.eyes is None:
            self.eyes = Eyes(self.cli)
        self.aim_head(HEAD_ANGLE)
        self.still(0.4)
        seen = self.eyes.look(8, 4.0, wait=0.0)
        if seen is None:
            self.say(f"  can't see it: {self.eyes.summary}")
            self.look_far()
            return None
        ahead, across = seen[0] + CAMERA_AHEAD, seen[1]
        turned = math.radians(seen[2] - (self.near_turn if seen[0] <= CLEAR_VIEW else 0.0))
        side = -across * math.cos(turned) - ahead * math.sin(turned)
        x, y, thought = self.where()
        away = math.hypot(ahead, across)
        if self.home_x is not None and abs(side) < away:
            out = math.sqrt(away ** 2 - side ** 2)
            bearing = math.atan2(across, ahead)
            if abs(side - y) > MIRRORED and seen[0] > CLEAR_VIEW and abs(math.hypot(x + self.home_x, y) - away) < 25 and abs(
                    wrap(math.atan2(-y, -(x + self.home_x)) + bearing - thought)) < math.radians(8):
                nearer = self.look_nearer(seen[0], max_twist)
                if nearer is not None or abs(side - y) > 80:
                    return nearer
            elif abs(side - y) > 80 or abs(out - self.home_x - x) > 80:
                return self.lost_look(out - self.home_x, side, wrap(math.atan2(-side, -out) + bearing))
        self.doubt = None
        if abs(side - y) > 80:
            raise StopRun("what he sees doesn't fit where he should be")
        # From far off only the logo's distance and direction are good. So lean on his own sideways position there,
        # and work his heading out from the direction the logo is in, not from the angle it seems to be at.
        if seen[0] > CLEAR_VIEW:
            side = y + FAR_TRUST * (side - y)
        out = math.sqrt(max(1.0, away ** 2 - side ** 2))
        heading = wrap(math.atan2(-side, -out) + math.atan2(across, ahead))
        if self.home_x is None:
            self.home_x = out - x
        new_x = out - self.home_x
        if abs(new_x - x) > 100:  # just over 80 either way is lost_look()'s job, above
            raise StopRun("what he sees doesn't fit where he should be")
        twist = wrap(heading - thought)
        with open(PICTURES / "drift.jsonl", "a", encoding="utf-8") as log:
            seen_side = -across * math.cos(turned) - ahead * math.sin(turned)
            log.write(json.dumps(dict(at=time.time(), ahead=seen[0], across=across, turned=seen[2], near_turn=self.near_turn,
                                      thought=[x, y, thought], seen_side=seen_side, now=[new_x, side, heading], slide=SLIDE, **self.since)) + "\n")
        self.lost = self.lost or math.hypot(new_x - x, side - y) > 45 or abs(twist) > math.radians(15)
        self.set_pace((math.hypot(new_x - x, side - y), twist))
        self.since = dict.fromkeys(SINCE, 0.0)
        self.say(f"logo: he was {new_x - x:+.0f} mm out, {side - y:+.0f} mm sideways and {math.degrees(twist):+.0f} degrees "
                 f"from where he thought; now {out / 10:.0f} cm from it")
        if abs(self.home_x - LOGO_BEHIND - REAR) > 25 or math.hypot(new_x - x, side - y) > 100 or abs(twist) > math.radians(max_twist):
            raise StopRun("what he sees doesn't fit where he should be")
        self.x, self.y, self.heading = new_x, side, heading
        self.slipped = self.unsure = False
        if self.feed:
            self.feed.put(fix=((x, y), (new_x, side)))
        return twist

    def look_nearer(self, far: float, max_twist: float) -> float | None:
        """Only the way the logo seems turned says he's somewhere else. Its distance and direction fit where he thinks he is, and from this far a small logo
        can look turned either way (a mirrored reading). Believing it put him 9 cm out, and he went over the right edge (a pretend outing; r177 and
        r102 stopped the same way for real). So straight on towards it until he can read it properly, which is safe whichever place is right."""
        self.doubt = None
        self.say("  the logo looks turned the wrong way, but it's where it should be, so he's going nearer to read it properly")
        gap = far - CLEAR_VIEW + 15
        if self.nearer or self.in_the_way(gap):
            return None
        self.nearer = True
        try:
            why, _ = self.driver.travel("forward", gap, lambda: self.ok(LAST_ROOM) and not self.in_the_way(20), speed=SPEED)
            time.sleep(0.3)
            return self.look(max_twist) if why == "done" else None
        finally:
            self.nearer = False

    def lost_look(self, x: float, y: float, heading: float) -> float | None:
        """The logo says he is somewhere else altogether, as after slipping off the ramp. Believe it if a second look agrees."""
        before, self.doubt = self.doubt, (x, y, heading)
        if before is None:
            self.say("  that's a long way from where he thought, so he's looking again")
            return self.look()
        if math.dist(before[:2], (x, y)) > 40 or abs(wrap(heading - before[2])) > math.radians(10) or not in_fence(x, y, WALLS):
            raise StopRun("what he sees doesn't fit where he should be")
        twist = wrap(heading - self.heading)
        self.say(f"  he was lost: he's really {(x + REAR) / 10:.0f} cm out and {y / 10:.0f} cm right, facing {math.degrees(heading):.0f}")
        self.x, self.y, self.heading, self.doubt = x, y, heading, None
        self.since = dict.fromkeys(SINCE, 0.0)
        return twist

    def look_far(self) -> None:
        """Too far off to read the logo properly, he can still make out which way it is, and so which way he faces."""
        self.far_seen = False
        if self.eyes.last is None or self.eyes.matrix is None or self.home_x is None:
            return
        gray = np.array(self.eyes.last.convert("L"))
        fx, cx = self.eyes.matrix[0, 0], self.eyes.matrix[0, 2]
        x, y, thought = self.where()
        found = find_far(gray)
        if found is None:
            ahead = wrap(math.atan2(-y, -(x + self.home_x)) - thought)  # which way the charger should be, from the way he faces
            maybe = find_far(gray, 0.72) if np.median(gray) >= DARK and abs(ahead) < math.radians(26) else None
            if maybe:
                self.hints.append(math.degrees(wrap(ahead + math.atan2(maybe[0] - cx, fx))))
            return
        heading = wrap(math.atan2(-y, -(x + self.home_x)) + math.atan2(found[0] - cx, fx))
        twist = wrap(heading - thought)
        if abs(twist) > math.radians(75):
            return
        self.say(f"  but the charger is over there, so he was turned {math.degrees(twist):+.0f} degrees from where he thought")
        self.heading, self.far_seen = heading, True
        if np.median(gray) < DARK:  # by his headlight he can't read it from as far off, so its size has to bring him closer (r54, r55)
            off = math.hypot(x + self.home_x, y)
            near = (fx * HEIGHT_MM * SIZE_FIX / found[1] + CAMERA_AHEAD) / off
            if 0.75 < near < 1.35 and abs(near - 1) * off > 15:
                self.x, self.y = near * (x + self.home_x) - self.home_x, near * y
                self.say(f"  and by its size he is {(near - 1) * off:+.0f} mm further from it than he thought")

    seeking = False

    def search(self, again: bool = False) -> tuple[float, float]:
        """Look for the logo, turning a little at a time if it isn't in view: back clockwise, then the other way.

        Returns how far he had twisted, and how far he counted turning during the search, both in radians.
        """
        self.seeking = True  # so he doesn't say "picking up a block" to somebody while all he can do is look for his charger
        try:
            return self.search_round(again)
        finally:
            self.seeking = False

    def search_round(self, again: bool) -> tuple[float, float]:
        counted, moved = 0.0, 0
        self.hints = []
        if not again and self.hidden():  # turning about won't help: he has to go where he can see it (r156)
            self.say("  a block hides the charger from here")
            if self.follow(self.way_to_read()):
                self.face_logo()
        for step in [0] + [-12] * 5 + [72] + [12] * 4:
            if step:
                before = self.where()[2]
                if not self.driver.turn(math.radians(step), lambda: self.ok(LAST_ROOM)):
                    self.driver.check()
                    raise StopRun(f"he was cut short while looking for the logo ({self.driver.turn_ended})")
                time.sleep(0.3)
                counted += wrap(self.where()[2] - before)
            twist = self.look(max_twist=75)
            if twist is not None:
                return twist, counted
            if self.far_seen and moved < 2:
                moved += 1
                self.far_seen = False
                self.go_nearer()  # close enough to read it properly
                twist = self.look(max_twist=75)
                if twist is not None:
                    return twist, counted
        # From 35 cm and to one side it's too faint to be sure of in any one picture: 4 in 10 others score 0.72 too. But if three, facing
        # different ways, have something like it just where the charger should be (4 did in r127 and in r138), his place is about right, so he
        # can go to the middle and look from there. By luck that would happen about 1 time in 30.
        agree = sum(abs(h) < 12 for h in self.hints)
        if not again and agree >= 3 and math.dist(self.where()[:2], self.hub) > 60:
            self.say(f"  too far off to read the logo, but in {agree} pictures it seems to be where it should, so he's going closer")
            self.go_nearer()
            twist, more = self.search(again=True)
            return twist, counted + more
        # In r183 he ended a run 36 cm out and 17 cm to the left, where it can't be read at all, by turning on the spot. His map is seldom more
        # than 4 cm out (72 looks), so he goes by that to where he could read it, his edge sensor in front.
        if not again and self.home_x is not None and not self.can_see(*self.where()[:2]):
            self.say("  he can't read the logo from here, so he's going by his map to where he should be able to")
            self.unsure, before = True, self.where()[:2]
            try:
                self.go_nearer()
                if math.dist(self.where()[:2], before) > 40:
                    twist, more = self.search(again=True)
                    return twist, counted + more
            finally:
                self.unsure = False
        self.eyes.save()
        raise StopRun("he can't find the logo (his last picture is in camera_check.png)")

    def way_to_read(self) -> list[tuple[float, float]] | None:
        """Places to drive to in turn to end up where he can read the logo, for when a block bars the way to his usual spot (r149).

        way_round() looks every 35 mm, too coarse for the gap between a block and the fence: there he can only turn on a narrow strip."""
        x, y, heading = self.where()

        def clear(a, b) -> bool:
            return all(path_distance(*a, *b, *o) >= min(AVOID_MM, math.dist(a, o) - 1) for o in self.blocks)

        ends = []
        for tx in range(60, 230, 15):
            for ty in range(-60, 71, 10):
                out = tx + self.home_x
                if (math.hypot(out, ty) - CAMERA_AHEAD <= 280 and all(math.dist((tx, ty), o) >= 88 for o in self.blocks)
                        and all(path_distance(tx, ty, -self.home_x, 0.0, *o) >= 45 for o in self.blocks)):  # nothing hides it
                    ends.append((math.hypot(out, ty) + abs(ty) + math.dist((x, y), (tx, ty)) / 2, (tx, ty)))
        for room in (PLAN_MARGIN, 0.0):
            stops = [(vx, vy) for vx in range(60, 420, 20) for vy in range(-150, 71, 10)
                     if math.dist((x, y), (vx, vy)) > 25 and clear((x, y), (vx, vy)) and can_go(x, y, heading, vx, vy, room)]
            for _, end in sorted(ends):
                face_logo = math.atan2(-end[1], -(end[0] + self.home_x))
                for via in [None, *sorted(stops, key=lambda v: math.dist((x, y), v) + math.dist(v, end))]:
                    ax, ay = via or (x, y)
                    if via and math.dist(via, end) < 25 or not clear((ax, ay), end):
                        continue
                    way = math.atan2(end[1] - ay, end[0] - ax)
                    facing = math.atan2(ay - y, ax - x) if via else heading
                    if can_go(ax, ay, facing, *end, room) and plan_turn(*end, way, face_logo, room) is not None:
                        return [via, end] if via else [end]
        return None

    def go_nearer(self) -> None:
        """Closer to the charger and facing it, to read its logo: his usual spot, or another if a block bars the way there."""
        if self.go_to(*self.hub) != "done" and self.home_x is not None:
            self.follow(self.way_to_read())
        self.face_logo()

    def face_logo(self) -> None:
        x, y, _ = self.where()
        self.face(math.atan2(-y, -(x + self.home_x)) if self.home_x is not None else math.pi)

    def hidden(self) -> bool:
        """Whether a block he knows of stands between him and the logo."""
        x, y, _ = self.where()
        return self.home_x is not None and any(path_distance(x, y, -self.home_x, 0.0, *b) < 60 for b in self.blocks)

    def follow(self, way: list[tuple[float, float]] | None) -> bool:
        """Drive to each place in turn. True if he got there."""
        if not way:
            self.say("  and he can't work out a way to where he could read the logo")
            return False
        self.say(f"  so he's going to {(way[-1][0] + REAR) / 10:.0f} cm out, {way[-1][1] / 10:+.0f} cm to the right to read the logo")
        return all(self.go_to(*place) == "done" for place in way)

    def calibrate(self) -> None:
        """One full spin in front of the logo, to learn how far out his turns are."""
        self.face(math.pi)
        self.search()
        self.face(math.pi)
        x, y, heading = self.where()
        if not all(fits(x, y, math.radians(a), LAST_ROOM) for a in range(0, 360, 5)):
            raise StopRun("there isn't room to spin here")
        if not self.driver.turn(2 * math.pi / self.turn_scale, lambda: self.ok(LAST_ROOM)):
            self.driver.check()
            raise StopRun(f"his spin was cut short ({self.driver.turn_ended})")
        time.sleep(0.4)
        counted = 2 * math.pi + wrap(self.where()[2] - heading)
        twist, extra = self.search()
        counted += extra
        self.turn_scale *= 1 + twist / counted
        self.say(f"His turns are really {self.turn_scale * 100:.1f}% of what he counts.")
        if not 0.8 <= self.turn_scale <= 1.25:
            raise StopRun("his turns are too far out to trust")
        learn("turn_scales", self.turn_scale)
        learn("calibrated", time.time())
        if self.straight_out and len(past_near_turns()) < ENOUGH:
            self.learn_near_turn()

    def learn_near_turn(self) -> None:
        """Close up, the logo looks turned by a few degrees when it isn't, which spoiled his parking.

        Straight after leaving the charger he is on its centre line, so the logo must be square to it, and any turn he
        sees is the error.
        """
        self.face(math.pi)
        closer = self.where()[0] + self.home_x - CLOSE_LOOK
        if closer > 10:
            why, _ = self.driver.travel("forward", closer, self.staying_in())
            if why != "done":
                raise StopRun(f"he couldn't go in for a closer look ({why})")
        time.sleep(0.3)
        _, y, _ = self.where()
        self.aim_head(HEAD_ANGLE)
        self.still(0.4)
        seen = self.eyes.look(8, 4.0, wait=0.0)
        if seen and seen[0] <= CLEAR_VIEW:
            ahead, across = seen[0] + CAMERA_AHEAD, seen[1]
            # The turn that would put him where he is, y mm off the line: -across * cos - ahead * sin = y
            true = math.asin(max(-1.0, min(1.0, -y / math.hypot(ahead, across)))) - math.atan2(across, ahead)
            error = seen[2] - math.degrees(true)
            self.say(f"Close up, the logo looks {error:+.1f} degrees more turned than it is.")
            if abs(error) <= 12:
                learn("near_turns", error)
                self.near_turn = statistics.median(past_near_turns())
        self.driver.travel("back", max(0.0, self.hub[0] - self.where()[0]), self.ok, speed=2 * SPEED)
        time.sleep(0.3)

    def line_up(self) -> None:
        """Finish at the hub, on the charger's centre line, with a fresh careful look."""
        for go in range(6):
            x, y, _ = self.where()
            if not go or abs(x - self.hub[0]) > 30 or abs(y) > 45:  # as little turning as possible
                if self.go_to(*self.hub) != "done" and not self.can_see(*self.where()[:2]) and self.home_x is not None:
                    self.follow(self.way_to_read())  # something bars the way, and from where he is he may not be able to read the logo (r183)
            if math.dist(self.where()[:2], self.hub) > 60:
                self.face_logo()
            else:
                self.face(math.pi)
            self.search()
            self.face(math.pi)
            closer = self.where()[0] + self.home_x - CLOSE_LOOK
            if closer > 10:
                why, _ = self.driver.travel("forward", closer, self.staying_in(), speed=2 * SPEED)
                if why != "done":
                    raise StopRun(f"he couldn't go in for a closer look ({why})")
                seen = self.look() is not None or self.look() is not None
                self.face(math.pi)  # reverse straight out
                self.driver.travel("back", max(0.0, self.hub[0] - self.where()[0]),
                                   lambda: self.ok(-25),  # leaning, a front corner dips over the charger's line, but he's leaving it
                                   self.back_onto_line, 1.5 * SPEED)
                self.face(math.pi)
                time.sleep(0.3)
                if not seen:
                    continue  # back at the hub, so start lining up again
            off = self.where()[1]
            if abs(off) < 9:  # he steers the rest out as he reverses
                return
            self.say(f"  still {off:+.0f} mm off the charger's line")
        raise StopRun("he couldn't get lined up")

    def hub_clear_of(self, blocks, in_sight: bool = False) -> tuple[float, float] | None:
        """Where on the charger's centre line he can turn round to park without touching a block: his usual spot, or nearer
        the charger. At a demo he kept asking for a block to be moved that was only just past his usual spot.
        With in_sight, far enough from one straight ahead to read its symbol, if he can: any closer and he took it to be gone."""
        furthest, y = find_hub()
        ahead, nearest = min((bx for bx, by in blocks if abs(by - y) < 50), default=math.inf), 60
        if in_sight and ahead - 126 < furthest:  # turned 45 degrees, its symbols' bottom edges fall off a nearer picture (a6)
            furthest, nearest = max(45, 5 * int((ahead - 126) / 5)), 45
        for x in range(int(furthest), nearest - 1, -5):
            if (all(plan_turn(x, y, 0.0, math.radians(a), 0.0) is not None for a in (90, -90, 180))
                    and all(math.dist((x, y), b) >= turn_room() - 4 for b in blocks)  # his nose and a corner of the block, turning
                    and all(by >= 62 or by <= -62 for bx, by in blocks if bx < x)):  # and his way back in is clear
                return float(x), y
        return None

    def back_onto_line(self) -> float:
        """Steering for reversing away from the charger, facing it, so he ends up on its centre line.

        Turning round to drive across doesn't work: each turn-around shifts him about 23 mm sideways again.
        """
        _, y, heading = self.where()
        lean = max(-0.35, min(0.35, -y * 0.03))
        return 2.5 * wrap(math.pi + lean - heading)

    def hold_line(self) -> float:
        """Steering for reversing along the charger's centre line."""
        x, y, heading = self.where()
        self.way_in.append((round(x, 1), round(y, 1), round(math.degrees(heading), 1)))
        aim = max(-0.2, min(0.2, (y - PARK_AIM - self.aside) * 0.012))
        return 2.0 * wrap(aim - heading)

    def straighten(self) -> float:
        """Steering for rolling forward off the ramp after a swing, back to the charger's centre line and square to it."""
        _, y, heading = self.where()
        return 2.0 * wrap(max(-0.2, min(0.2, -y * 0.012)) - heading)

    def charging(self, wait: float = 0.0) -> bool:
        """Whether he has reached the charger's contacts. The signal can take a moment to appear."""
        end = time.monotonic() + wait
        while not on_charger(self.cli):
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)
        return True

    def dock(self) -> None:
        """Line up on the logo, turn round and reverse onto the charger. Four tries, as there may be nobody to help."""
        self.driver.min_battery = 3.42  # when he's low, the charger is where he should be going
        self.go_to(*self.hub)  # at his usual speed: it was 30 mm/s from wherever he was. line_up() has another go if he doesn't get there
        self.docking = True
        self.driver.cruise, self.driver.turn_cruise = SPEED, TURN_SPEED  # nothing checks his aim after the last turn
        again = False  # straight back for another go, without lining up afresh
        for attempt in range(1, 5):
            self.driver.max_tilt, self.busy = MAX_TILT, False
            if not again:
                self.line_up()
            self.aside = PARK_ASIDE[attempt - 1]
            self.face(0.0)
            self.driver.max_tilt, self.busy, self.driver.steepest = RAMP_TILT, True, 0.0
            self.way_in = []  # his path, logged below to find out why he swings on the ramp
            distance = self.where()[0] + self.home_x - REAR + 5  # a little extra; the charger's back wall stops him
            why, gone = self.driver.travel(
                "back", distance, lambda: not on_charger(self.cli) and abs(self.where()[1]) < 25, self.hold_line, SPEED)
            pushes = 0
            there = self.charging(1.5)
            # His wheels slip on the ramp, so he can count the full distance and still be short of the contacts.
            # If he swings round he has missed the ramp, and pushing only makes it worse.
            while (gone > distance - 60 and not there and pushes < 5
                   and abs(self.where()[2]) < math.radians(10) and abs(self.where()[1]) < 20):
                pushes += 1
                self.driver.travel("back", 40, lambda: not on_charger(self.cli), self.hold_line, PUSH_SPEED)
                there = self.charging(1.5)
            _, y, heading = self.where()
            with open(PICTURES / "dock.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps(dict(at=time.time(), attempt=attempt, there=bool(there), pushes=pushes, aim=PARK_AIM + self.aside, path=self.way_in[::3])) + "\n")
            if there:
                self.parked = True
                self.say(f"On the charger, try {attempt}, after {pushes} extra pushes. He thought he was {y:.0f} mm to one side "
                         f"and turned {math.degrees(heading):+.0f} degrees.")
                return
            if pushes or gone > distance - 60:
                print(f"try {attempt} didn't reach the contacts after {pushes} pushes: he thinks he is {y:.0f} mm off the "
                      f"line and turned {math.degrees(heading):.0f} degrees; steepest tilt {self.driver.steepest:.0f}", flush=True)
                if attempt == 4:
                    raise StopRun("he reached the charger four times but couldn't get onto its contacts")
                self.where()  # take in the last movement
                self.x = float(3 - LOGO_BEHIND)  # slipping wheels lost count, but he can't be further back than this
                # He swings on the ramp now and then, but still knows where he is. So he straightens up as he
                # rolls off and goes straight back. Only once in a row: after that he lines up afresh.
                again = not again and abs(y) < 15
                self.leave_charger(self.straighten if again else None)
                _, y, heading = self.where()
                again = again and abs(y) < 12 and abs(heading) < math.radians(12)
                continue
            print(f"try {attempt} missed: {why} after {gone:.0f} mm, {y:.0f} mm off the line, "
                  f"{math.degrees(heading):.0f} degrees", flush=True)
            self.driver.check()
            why, _ = self.driver.travel("forward", gone, lambda: abs(self.where()[1]) < 30, speed=SPEED)
            if why != "done":
                break
        raise StopRun("he couldn't get onto the charger")


def measure(cli) -> None:
    """Facing the charger's logo, back away 6 cm in small steps, comparing his camera with his wheels.

    He starts so close to the charger that his back end stays well short of the desk's front edge.
    """
    driver, eyes = get_ready(cli), Eyes(cli)
    start = cli.pose.position
    x0, y0 = start.x, start.y
    seen = eyes.look()
    if seen is None:
        raise StopRun("he can't see the logo")
    if not 100 <= seen[0] <= 175 or abs(seen[1]) > 20 or abs(seen[2]) > 12:
        raise StopRun(f"he needs to start about 13 cm from the logo and facing it (he sees {seen[0] / 10:.0f} cm, "
                      f"{seen[1] / 10:.0f} cm to his right, {seen[2]:.0f} degrees)")
    rows = [(0.0, seen)]
    for _ in range(3):
        driver.travel("back", 18)
        seen = eyes.look()
        moved = math.hypot(cli.pose.position.x - x0, cli.pose.position.y - y0)
        if seen is None:
            raise StopRun("he lost sight of the logo")
        rows.append((moved, seen))
    for moved, (ahead, across, turned) in rows:
        print(f"wheels {moved:.0f} mm back, camera {ahead:.0f} mm away, {across:.0f} mm right, {turned:.0f} degrees")
    slope = np.polyfit([r[0] for r in rows], [r[1][0] for r in rows], 1)[0]
    print(f"His camera sees {slope:.2f} mm for every 1 mm his wheels move. "
          f"Calibration {eyes.matrix[0, 0]:.0f}, {eyes.matrix[1, 1]:.0f}.")


def path_distance(x1, y1, x2, y2, px, py) -> float:
    """Shortest distance from a point to the straight path between two others."""
    dx, dy = x2 - x1, y2 - y1
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / ((dx * dx + dy * dy) or 1.0)))
    return math.hypot(px - x1 - t * dx, py - y1 - t * dy)


def one_run(cli, args, feed) -> int:
    try:
        parked = is_parked(cli)
        if parked and not args.dock:
            print("Not driving: put him in front of the charger, his back touching it.")
            return 2
        if args.measure:
            measure(cli)
        else:
            desk = Desk(cli, feed, parked)
            if args.find_edge:
                desk.find_edge()
            else:
                desk.wander(max(0.0, min(args.seconds, MAX_SECONDS)), look_first=args.dock)
                if args.dock:
                    desk.dock()
                else:
                    desk.go_home()
        print("Finished.")
        return 0
    except StopRun as e:
        if feed:
            feed.put(say=f"Stopped: {e}.")
        print(f"Stopped: {e}. Put him back on the start spot before the next run.")
        return 1
    finally:
        for _ in range(3):
            cli.stop_all_motors()
            time.sleep(0.1)
        cli.enable_camera(False)
        print(f"Battery: {cli.battery_voltage:.2f} V", flush=True)


def another(cli) -> bool:
    """Stay connected until the owner asks for another run, because he switches himself off a few minutes after a
    script lets go of him. He never moves here."""
    heard = [time.monotonic()]

    def on_state(*_) -> None:
        heard[0] = time.monotonic()

    cli.add_handler(pycozmo.protocol_encoder.RobotState, on_state)
    while msvcrt.kbhit():
        msvcrt.getwch()  # keys pressed during the run don't count
    print("\nStill connected, so he stays awake. He can start from his charger or the start spot.\n"
          "Press Enter to run again, or Q to finish.",
          flush=True)
    end = time.monotonic() + WAIT_MINUTES * 60
    try:
        while time.monotonic() < end:
            if msvcrt.kbhit():
                key = msvcrt.getwch().lower()
                if key == "\r":
                    return True
                if key in ("q", "\x03"):
                    return False
            if time.monotonic() - heard[0] > 5:
                print("He has gone quiet, so the connection is lost.")
                return False
            time.sleep(0.05)
        print("Nobody asked for another run, so he's being let go.")
        return False
    finally:
        cli.del_handler(pycozmo.protocol_encoder.RobotState, on_state)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--watching", action="store_true", help="someone is beside him with a hand ready")
    parser.add_argument("--dock", action="store_true", help="finish by reversing onto the charger")
    parser.add_argument("--measure", action="store_true", help="facing the logo, compare camera and wheels")
    parser.add_argument("--find-edge", action="store_true", help="drive straight out until he meets the front edge")
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--no-map", action="store_true", help="don't open the map window")
    args = parser.parse_args()
    feed = None
    if not args.watching:
        print("Not driving. Stand beside him, then add --watching.")
        return 2
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    try:
        with talking_lock(wait=10), robot(allow_wheels=True) as cli:
            try:
                time.sleep(0.5)
                while True:
                    if not args.no_map and not args.measure:
                        if feed is None or feed.window.poll() is not None:
                            feed = MapFeed()
                        feed.put(layout={"fence": FENCE, "front_edge": FRONT_EDGE, "right_edge": RIGHT_EDGE,
                                         "monitor": (MONITOR_OUT, -MONITOR_LEFT), "mouse_pad": -MOUSE_PAD_LEFT,
                                         "rear": REAR, "nose": NOSE, "half_width": HALF_WIDTH})
                    code = one_run(cli, args, feed)
                    if not another(cli):
                        return code
            except KeyboardInterrupt:
                print("Stopped by you.")
            finally:
                cli.stop_all_motors()
                if feed:
                    feed.finish()
    except OSError:
        print("FAIL: Cozmo is busy. Close the listener first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
