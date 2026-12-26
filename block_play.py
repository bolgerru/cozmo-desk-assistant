"""How Cozmo finds, remembers, lifts, carries and stacks his blocks. Part of cozmo_alive.py, which mixes it into Character.

Not a script. All driving goes through cozmo_desk.py's fence checks and cozmo_explore.py's stops.
"""

import contextlib
import json
import math
import threading
import time
from collections import deque
from typing import NamedTuple

import cv2
import numpy as np
import pycozmo

import block_finder
import block_shape
import cozmo_learn
from cozmo_learn import learner
import cozmo_desk
import cozmo_listen as listen
from charger_logo import alike, even_light
from cozmo_desk import (BLOCK_ROOM, CAMERA_AHEAD, CARRY, LAST_ROOM, CHECK_EVERY, CRUISE, NOSE, OPEN_WALLS, REAR, can_go, covers, fits, in_fence, path_distance,
                        next_view, plan_turn, view_of, way_in)
from cozmo_explore import SPEED, StopRun
from cozmo_marker import HEAD_ANGLE, PICTURES, camera_matrix, scrambled
from owner import NAME

# Lift heights in mm. A held block's bottom is about level with his camera at CARRY, so he can see under it.
ON_TOP, LET_GO = 76.0, 70.0
SHOVE_AT = 71.0  # under the slots of the top block and over the bottom one: it pushes instead of going in
TOP_LEAST = 77.0  # never reach for the top block with his lift lower than this
LOW_LIFT = 52.0  # mm, enough to have a block off the desk with its top still well below the monitor
# His lift swings on a 66 mm arm, so at ON_TOP its prongs are 6 mm further back than when it's down (r44 to r49 all fell short).
CROWDED = -245  # mm: a bottom block further to the owner's left than this gets pulled back in before he stacks on it. Every unstack shoves it that way,
# and it ended up against the mouse pad (the owner saw it)
TOP_VIEW = 165  # mm from his centre to a stack for a good look at the top block's symbol
TOO_FAR_BACK = -14  # mm: with the top block this much further from him than the bottom one, his hooks can't reach it. At -7 he got it (r148); at -18 and -20 he missed,
# and each miss shoves it further (r150)
UNSTACK_PRESS = 18  # 12, 15 and 16 missed at first (r119 to r127), then held at 13 to 20 once he had shoved the top one back. mm past touching when he takes the top block off. He meets it at 6, and 24 shoved the stack (r100, the owner saw it). 8 fell short (r44)
USUAL_LEAD = 4  # mm nearer to him the top block usually stands than the bottom one. UNSTACK_PRESS suits that; he goes in less if it's nearer
BACK_OFF = 50.0  # mm/s backing away with nothing on his lift, or a block he has already checked. SPEED (30) anywhere near a stack
LIFT_GAP = 30  # mm short of touching when his lift goes up beside a stack
LAST_LOOK = 14  # mm short of touching, where centre_on() lines his prongs up with the slots
PRESS = 12  # mm further than touching, so the block sits firmly against his lift
GRABS = ((12, 0), (12, 0), (12, 0), (12, 0))  # (mm to press in, mm to one side) for each try. Pressing further only slides him sideways (r87)
# Rolling: how far past touching to drive with his lift up, the height that presses on the block's top, and how far to pull
# At 4 mm in, his lift came down on the edge, slid off the front and pushed him back (r109). It has to drop behind the rim, about 9 mm wide
# (mm past touching, mm his hooks dip below the block's top) for each go. His hooks are well below the lift height he's told:
# at 40 he tilted about 25 degrees and at 50 about 18, so they meet the top of a block at about 72 (r110, r112)
# r115 met it at 71. All three first tries rolled it, from 14, 20 and 24 mm in (r115, r117)
ROLLS, HOOKS_LOW, ROLL_BACK = ((17, 6), (21, 8), (24, 8)), 28.0, 50
# Chin-ups (owner asked): the same grip as for rolling, but pressing down with his wheels still, so his front comes up instead
CHIN_UP = (8.0, 10.0)  # degrees his front should come up: the least, and where he began. No most, until he has tipped over. See chin_goal()
CHIN_BELOW = 2.0  # once he has tipped over, he stays this many degrees under what he was trying then
CHIN_SURE = 16.0  # as high as he goes without clear desk behind him to land on
CHIN_LANDING = 100  # mm of it he needs: he's about 70 tall, and his place can be out by a few cm
CHIN_OVER, CHIN_DOWN = 6.0, 28.0  # he lets go this many degrees past what he was aiming for, as he is going over; and presses no more than this many mm below the block's top
PAIR_STEPS, PAIR_TIP = (36, 40, 43, 47, 51, 55, 60, 65, 70, 75, 80, 86, 92), 5.0  # raising his whole stack: lift heights in turn, and how many degrees he may lean before he sets it down
CHIN_REPS = (5, 10)  # he starts with sets of 5, and adds one for every two clean sets
TOO_HEAVY = 3.5  # degrees his front may dip as he lifts one block, before he sets it down. Two on his lift took him from -0.5 to -5.9 (a21)
REARING = 3.0  # degrees his front may lift before he eases off
HEAD_UP = math.radians(43)  # looking up at a block on his raised lift
NOTHING_ROSE = 0.93  # level views just before and after raising his lift: this alike, nothing came up. 0.98 the one time that's known for sure (a3), at most 0.90 in
# 138 real grabs. Only together with the view up having stayed a bit the same (UP_CHANGED): in 97 of 108 lifts it was under 0.1, in a3 0.32
UP_CHANGED = 0.15
SAME_VIEW = 0.85  # looking up before and after lifting: this alike means there's no block on the lift
SEEN_ON_LIFT = 0.36  # top of his level view against when he picked it up: 0.57 or more in 14 of 16 with a block, at most 0.29 in 26 without
LOST_VIEW = 0.3  # looking up while carrying: less alike than this to when he picked it up means he has dropped it
APPROACH_HEAD = -0.1  # radians. Slightly down, to keep the block in view for longer. His lift hides anything lower
LOOK_DOWN = -0.2  # radians, for a block too close to see whole with his head level
SHORT_OF = 40  # mm between him and the block at the last look before touching it
# Ways of steering in to a block: (gain, most mm/s between a tread and his speed, mm ahead he aims for the line, mm/s). His treads skid, so he turns
# only 0.13 to 0.4 of what he's told (35,000 half seconds of approaches), and "gentle", all there was until, needed 42 extra goes in 60.
# With that skid "firm" is straight first time 93% of the time against 72%, on paper. cozmo_learn.py picks by what has really worked
STEER = {"firm": (10.0, 40.0, 30.0, SPEED), "quick": (14.0, 50.0, 30.0, 45.0), "gentle": (5.0, 18.0, 50.0, SPEED)}
APPROACHES, APPROACH_BACK = 5, 65  # tries at meeting it straight, and how far he backs off between them
KEEP_ON = 45  # mm of desk there must be beyond a block after he has pushed against it (r51: two went over the front edge)
HOOK_KEEP = 38  # mm from a drop to the middle of a block he may still hook and pull in
FROM_DROP = 72  # mm inside the fence's front and right sides to put blocks down, or stays_on() won't let him pick them up again
SLIP = 65  # mm more of it if he has pushed since he last saw the logo. He was up to 60 mm out after that (r49, r51)
TOUCHING = -18.0  # room for his lift, like BLOCK_ROOM, only while he hooks a block by the edge
TOW, PULL_MM = 44.0, 80  # lift height that takes a block just off the desk, and how far to pull it
STACK_KEPT = 48 * 3600  # seconds he remembers a stack from an earlier run
STACK_SEEN = 270  # mm from his camera, within which he checks whether another block stands on this one (sure from 118 to 253 in his pictures, not at 97)
SEARCH_CHECK = 7  # drives between looks at the logo while searching, as each one takes a while
MOST_VIEWS = 22  # places to look from before giving up a search


def chin_goal(past: list[dict]) -> float:
    """How far up to go in his next set of chin-ups: a degree higher than his last clean set, or a degree less than he tried after a set that failed.
    "He should go higher and higher each time, as if it's getting stronger" (the owner), and "keep going past 16 degrees, little by little each time,
    until he actually tips". So nothing stops him going higher until he has gone over once, and from then on he stays just below that."""
    (least, goal), most = CHIN_UP, math.inf
    for r in past:
        if r.get("tipped"):
            most = min(most, r["way"] - CHIN_BELOW)
        # A set held lower on purpose, for want of room behind him, doesn't set him back
        goal = max(goal, r.get("highest", goal) + 1.0) if r["worked"] else r.get("way", goal) - 1.0
        goal = max(least, min(most, goal))
    return round(goal, 1)


class Block(NamedTuple):
    """A block on his map, in mm. x, y is the middle of the side he saw; way is how he'd face to be square on to it."""
    x: float
    y: float
    way: float
    number: int

    def middle(self) -> tuple[float, float]:
        half = block_finder.BLOCK_MM / 2
        return self.x + half * math.cos(self.way), self.y + half * math.sin(self.way)


def place_words(x: float, y: float) -> str:
    side = "straight out from it" if abs(y) < 25 else f"{abs(y) / 10:.0f} cm to {NAME}'s {'right' if y > 0 else 'left'}"
    return f"out {(x + REAR) / 10:.0f}, right {y / 10:.0f} (say: {(x + REAR) / 10:.0f} centimetres from the charger, {side})"


LOOK_EVERY = 45  # seconds. While he wanders he has a proper look for blocks at least this often


class Watcher:
    """Looks for blocks in every picture he sends while he is out, on this PC only, so his memory of them stays fresh.

    It only adds or moves blocks. Deciding that one has gone takes a proper look, which look() does. It leaves turning,
    tilted-up and lifting moments alone: blurred pictures show the wrong number, and a lifted block isn't on the desk.
    """

    def __init__(self, me):
        self.me, self.image, self.last, self.stop = me, None, {}, False
        self.pictures = self.sightings = 0
        self.turns = deque(maxlen=40)  # (time, heading)
        me.cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def on_image(self, _, image) -> None:
        self.image = (time.monotonic(), image)

    def close(self) -> None:
        self.stop = True
        self.me.cli.del_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
        self.thread.join(2)

    def run(self) -> None:
        while not self.stop:
            time.sleep(0.03)
            try:
                self.step()
            except Exception as e:  # never let this end a run
                self.me.desk.say(f"  block watcher: {type(e).__name__}: {e}")
                time.sleep(2)

    def steady(self) -> bool:
        """Not turning for the last third of a second, so the picture is sharp and his heading is right."""
        now = time.monotonic()
        recent = [h for t, h in self.turns if now - t < 0.4]
        return (len(recent) >= 5 and now - self.turns[0][0] > 0.35
                and max(abs(math.remainder(h - recent[-1], math.tau)) for h in recent) < 0.02)

    def step(self) -> None:
        me, desk = self.me, self.me.desk
        self.turns.append((time.monotonic(), desk.raw_pose()[2]))
        taken, self.image = self.image, None
        if taken is None or time.monotonic() - taken[0] > 0.15 or not me.ready or desk.busy or me.cli.camera_config is None:
            return
        up = me.cli.head_angle.radians
        if not self.steady() or not -0.1 < up < 0.2 or me.cli.lift_position.height.mm > 40 and not me.holding:
            return
        raw, kept = desk.raw_pose(), desk.raw
        if math.dist(raw[:2], kept[:2]) > 8 or abs(math.remainder(raw[2] - kept[2], math.tau)) > 0.02:
            return  # his place on the map hasn't caught up yet
        x, y, heading = desk.x, desk.y, desk.heading
        gray = np.array(taken[1].convert("L"))
        if scrambled(gray):
            return
        self.pictures += 1
        found = {b["number"]: me.on_map(b["ahead"], b["across"], b["turned"], b["number"], x, y, heading)
                 for b in me.blocks_in(gray, me.head_up()) if b["match"] > 0.75}
        found = {n: b for n, b in found.items() if me.on_desk(b)}
        before, self.last = self.last, found
        if desk.busy:
            return
        for number, block in found.items():
            old = before.get(number)
            if number == me.holding or (me.stacked and number == me.stacked[0]) or old is None or math.dist(old.middle(), block.middle()) > 25:
                continue  # it takes two pictures that agree
            self.sightings += 1
            known = me.known.get(number)
            if known is None or math.dist(known[0].middle(), block.middle()) > 60:
                desk.say(f"  spotted block {number} at {place_words(*block.middle()).split(' (')[0]}")
            for other, (place, _) in list(me.known.items()):
                if other != number and other not in found and not (me.stacked and other in me.stacked) and math.dist(place.middle(), block.middle()) < 35:
                    me.forget(other)  # the same block, taken for the other one before
            me.note(block)
            me.share()


def one_side(places: list) -> np.ndarray:
    """The middle of several sights (ahead, across, turned) of a block, going by one of its sides.

    Corner-on he reads its left side in one picture and its right in the next. The average of the two looked square to him, so he drove at the
    corner of his stack, twice (a17 and a18)."""
    groups = [[p for p in places if abs(p[2] - q[2]) < 0.35] for q in places]
    return np.median(max(groups, key=lambda g: (len(g), -abs(g[0][2]))), axis=0)


class Approach:
    """Watches the block while he drives at it, and says how to steer to meet it square on."""

    def __init__(self, me, block: Block, look: bool = True, how: str = "firm"):
        self.gain, self.bend, self.reach, self.speed = STEER[how]
        self.me, self.block, self.seen, self.image, self.stop = me, block, 0, None, False
        self.sights = deque(maxlen=7)
        self.look, self.track, self.began = look, [], time.time()  # track: to see why he so often arrives crooked
        if look:
            me.cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def on_image(self, _, image) -> None:
        desk = self.me.desk
        self.image = (image, desk.x, desk.y, desk.heading)

    def close(self) -> None:
        if self.look:
            self.stop = True
            self.me.cli.del_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
            self.thread.join(1)
        try:
            with open(PICTURES / "approach.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps({"at": self.began, "block": self.block.number, "track": self.track}) + "\n")
        except OSError:
            pass

    def run(self) -> None:
        while not self.stop:
            taken, self.image = self.image, None
            if taken is None or self.me.cli.camera_config is None:
                time.sleep(0.01)
                continue
            gray = np.array(taken[0].convert("L"))
            if scrambled(gray):
                continue
            for b in self.me.blocks_in(gray, self.me.head_up()):
                at = self.me.on_map(b["ahead"], b["across"], b["turned"], self.block.number, *taken[1:])
                if (b["match"] > 0.75 and math.dist(at.middle(), self.block.middle()) < 35
                        and abs(math.remainder(at.way - self.block.way, math.tau)) < 0.35):
                    self.seen += 1
                    self.sights.append(at)
                    self.track.append(["saw", *(round(v, 3) for v in (time.time() - self.began, *taken[1:], at.x, at.y, at.way))])
                    if len(self.sights) >= 3:
                        way = self.block.way + float(np.median([math.remainder(s.way - self.block.way, math.tau) for s in self.sights]))
                        self.block = Block(float(np.median([s.x for s in self.sights])), float(np.median([s.y for s in self.sights])),
                                           way, self.block.number)
                    break

    def steer(self) -> float:
        """How fast to turn, radians a second to his left, to join the line straight into the block's side."""
        desk, b = self.me.desk, self.block
        off = (desk.y - b.y) * math.cos(b.way) - (desk.x - b.x) * math.sin(b.way)  # to the left of the line
        want = b.way - max(-0.3, min(0.3, (off - self.me.side - self.me.lean) / self.reach))
        turn = self.gain * math.remainder(want - desk.heading, math.tau)
        if self.look:
            self.track.append(["steer", *(round(v, 3) for v in (time.time() - self.began, desk.x, desk.y, desk.heading, off, b.way, turn))])
        return turn


class BlockPlay:
    """Needs from Character: cli, desk, ears, finder, settle(), face(), noise()."""

    side = 0.0  # mm (to his right) from the middle he sees to aim for. It was -3 from r28 to r69, and 11 of 12 lifts missed
    # came from 3 or 4 mm that way, nearly every crooked one from 1 mm or less
    lean = 0.0  # mm further to his left to aim, for a top block that isn't straight above the bottom one
    out_now = ()  # which blocks are on the desk (--blocks), or empty for any
    fussy = True  # put a block that hangs crooked down again

    def start_blocks(self) -> None:
        PICTURES.mkdir(exist_ok=True)
        for old in PICTURES.glob("block_*.png"):
            old.unlink()  # from the last run
        self.symbols = block_finder.load()
        if self.out_now:  # only the ones on the desk, or he takes one for another: 3 kept turning into 1 (r85 to r90)
            rows = [i for i, (n, _) in enumerate(self.symbols[0]) if n in (*self.out_now, block_finder.LOGO)]
            self.symbols = [self.symbols[0][i] for i in rows], self.symbols[1][rows]
        self.numbers = sorted({n for n, _ in self.symbols[0]} - {block_finder.LOGO})  # the blocks he has learned
        self.holding = None  # the number of the block he is carrying, only once he has checked
        self.known = {}  # number -> (Block, when he last saw it)
        self.stacked = None  # (top, bottom) once he has stacked them
        self.fell = set()  # blocks he has pushed off the desk, so not worth looking for until he sees them again. Kept between runs
        try:
            for number in json.loads((PICTURES / "fallen.json").read_text(encoding="utf-8")):
                self.gone_over(int(number), keep=False)
        except (OSError, ValueError, TypeError):
            pass
        self.saved_stack = None  # what the file says
        self.last_stack()
        self.tops, self.bare = {}, 0  # what stood on each block in the last look; close looks in a row at a bare bottom block
        self.shifts = deque(maxlen=9)  # how far to his right of the bottom block the top one looks, from where he last stood
        self.close_up = {}  # each block as he last saw it from close and square on, for its angle: see truer()
        self.leads = deque(maxlen=9)  # and how much nearer to him it stands (the owner's idea)
        self.shifting, self.shifted = False, -math.inf  # moving a block out of his way, and when he last did
        self.apart = 0  # looks in a row that showed his stack's top block on the desk
        self.maybe_loose = None  # and where, so that he goes round it even while he isn't sure
        self.leave_open = None  # a Block: put_aside() keeps the way to it clear
        self.open_sides = (0,)  # and from which of its sides, in quarter turns from the one he sees. Any will do to pick it up, but not to pull it in
        self.looked = -math.inf  # when he last had a proper look
        self.shape = block_shape.load()  # for telling that something is a block when he can't read its symbol
        self.shapes = []  # where they stood in the last look, on his map, whether or not he could read them
        self.strangers = []  # the ones that aren't any block he knows of: he goes round them, and looks there first for one he has lost
        self.handling = False  # busy with a block, when he mustn't be cut short: he hears his name all the same, and answers in breather()
        self.pressed_by = 0  # mm past touching, the last time he reached for a top block
        self.higher = 0.0  # mm above ON_TOP to try for the top block, after a miss
        self.facing = {}  # number -> where the bar was on the side he last saw: top, bottom, left, right or none
        self.way_up = {}  # number -> which way up its symbol was last seen, in quarter turns
        self.perched = {}  # bottom block's number -> the one seen standing on it, as a Block, however it's turned
        self.bars, self.flat = block_finder.bar_sides(*self.symbols), {}  # number -> "left" or "right" if the block lies on its side: where its bar is
        self.plain = set()  # numbers of blocks showing him a side with no bar. That's the light or the underneath, so the block is lying on its side
        self.towed = False  # he has dragged a block, which makes his wheels slip, and hasn't checked his place since
        self.marks = {}  # blocks nobody has touched since he was last sure of his place: see check_marks()
        self.missed = {}  # where he stood when he first missed a block he thought was there
        self.may_fall = ()  # blocks the owner doesn't mind him pushing off the desk (--may-fall). His own edge stops still hold
        self.held_view = None  # what he sees looking up at the block he holds
        self.held_front = None  # and with his head level, where its underside shows at the top
        self.wrong_up = 0
        self.clearly = block_finder.CLEARLY  # how sure he must be of a block's number to believe he sees it
        self.looks = 0
        self.trust_up = True  # whether looking up shows a held block; he finds out if it doesn't
        self.tilts = deque(maxlen=15)  # how much higher his head points than he says, from each block he sees
        self.watcher = None  # started by watch_blocks() once he is set up

    def last_stack(self) -> None:
        """Remember the stack he built on an earlier run, so he doesn't knock it over. If it has gone, look() finds out."""
        try:
            saved = json.loads((PICTURES / "stack.json").read_text())
            if time.time() - saved["at"] < STACK_KEPT:
                top, bottom = saved["stack"]
                self.stacked = top, bottom
                x, y, way = saved["place"]
                self.known = {n: (Block(x, y, way, n), time.monotonic()) for n in (top, bottom)}
                self.saved_stack = (top, bottom), (round(x), round(y))
                self.pyramid = tuple(saved["pyramid"]) if saved.get("pyramid") else None
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def breather(self) -> None:
        """A still moment in the middle of handling a block, 4 cm or more from it. cozmo_alive.py answers here if he has been called."""

    def watch_blocks(self) -> None:
        self.watcher = Watcher(self)
        self.desk.peek = self.peek
        self.desk.shift = self.shift_block

    def shift_block(self, at) -> bool:
        """A loose block is in his way with no way round it: lift it and put it aside (owner asked). He never shoves
        one. Not with his lift full, not a stack, and not one he is already busy with or has just moved."""
        if at is None or self.holding or self.shifting or time.monotonic() - self.shifted < 60:
            return False
        near = [n for n, (b, _) in self.known.items() if math.dist(b.middle(), at) < 45]
        if not near or (self.stacked and near[0] in self.stacked) or self.desk.busy:
            return False
        self.shifting = True
        try:
            self.desk.say(f"  no way round block {near[0]}, so he's moving it")
            with self.unasked():
                if not self.do_pick_up(near[0]):
                    return False
                self.put_aside()
            return not self.holding
        finally:
            self.shifting, self.shifted = False, time.monotonic()

    def peek(self, distance: float) -> None:
        """Before a drive: stand still until the watcher has checked a few pictures of what's ahead."""
        if self.desk.busy:
            return
        began, end = self.watcher.pictures, time.monotonic() + 1.5
        while self.watcher.pictures < began + 3 and time.monotonic() < end:
            time.sleep(0.03)
        if self.desk.in_the_way(distance):
            self.look(4)  # still there? look() forgets it if not
            self.desk.aim_head(HEAD_ANGLE)

    def glance_up(self, number: int) -> list:
        """What stands on a block this close: from 9 cm the top one's symbol is off the top of a level picture, so he had stacked them and couldn't tell
        (s5). The number on top, or None, for each picture that shows the bottom one."""
        tops = []
        self.desk.aim_head(HEAD_ANGLE + 0.1)
        self.desk.still(0.2)
        try:
            for gray in self.pictures(5, 3.5):
                up = self.head_up()
                under = next((b for b in self.blocks_in(gray, up) if b["number"] == number), None)
                if under:
                    tops.append(block_finder.on_top_raw(gray, camera_matrix(self.cli, gray.shape[1]), under, up, self.symbols))
                    cv2.imwrite(str(PICTURES / f"glance_up_{len(tops)}.png"), gray)
        finally:
            self.desk.aim_head(HEAD_ANGLE)
        return tops

    def head_up(self) -> float:
        """How far his head is really tilted up, going by where blocks appear."""
        return self.cli.head_angle.radians + (float(np.median(self.tilts)) if len(self.tilts) >= 3 else 0.0)

    def blocks_in(self, gray: np.ndarray, up: float) -> list[dict]:
        """Blocks in a picture taken with his head tilted up by this much."""
        matrix = camera_matrix(self.cli, gray.shape[1])
        if abs(up) > 0.01:
            gray = block_finder.levelled(gray, matrix, up)
        found = block_finder.find_blocks(gray, matrix, self.symbols, self.clearly)
        for b in found:
            if b["match"] > 0.85:
                self.tilts.append(up + b["low"] - self.cli.head_angle.radians)
        if self.stacked and not self.holding:  # whatever his top block stands on is the bottom one (r39: he read 2 as 1, and lost his stack)
            top, bottom = self.stacked
            for b in found:
                if b["number"] != bottom and b["ahead"] < 290 and block_finder.on_top(gray, matrix, b, self.symbols) == top:
                    b["number"], b["match"] = bottom, max(b["match"], 0.8)
        return found

    def on_desk(self, block: Block) -> bool:
        """Not the charger's logo, which looks a bit like a block, or something past the desk."""
        x, y = block.middle()
        # He can be 55 mm out by his own count, and a block beside the charger then seems to be behind its front (r61). The logo is at -130.
        return -65 < x < cozmo_desk.FRONT_EDGE - REAR + 25 and -cozmo_desk.MOUSE_PAD_LEFT - 120 < y < cozmo_desk.RIGHT_EDGE + 25

    def on_map(self, ahead: float, across: float, turned: float, number: int, x: float, y: float, heading: float) -> Block:
        """A block seen from there. Angles near him look turned, as with the logo."""
        ahead += CAMERA_AHEAD
        return Block(float(x + ahead * math.cos(heading) + across * math.sin(heading)),
                     float(y + ahead * math.sin(heading) - across * math.cos(heading)),
                     float(heading + turned - math.radians(self.desk.near_turn)), number)

    # What he knows

    def status(self) -> str:
        """For the Claudes that talk and take orders, so they don't have to guess."""
        words = [f"Cozmo is holding block {self.holding} up on his lift." if self.holding else "Cozmo is not holding a block."]
        for number in self.numbers:
            if number == self.holding:
                continue
            if self.stacked and number == self.stacked[0]:
                words.append(f"Block {number} is stacked on top of block {self.stacked[1]}.")
            elif number in self.known:
                block, when = self.known[number]
                words.append(f"Block {number} was at {place_words(*block.middle())} when he last saw it, "
                             f"{max(1, time.monotonic() - when):.0f} seconds ago.")
            else:
                words.append(f"He doesn't know where block {number} is.")
        return " ".join(words)

    def share(self) -> None:
        """Tell the route planner and the map window where the blocks are."""
        self.desk.blocks = [b.middle() for b, _ in self.known.values()]
        if self.maybe_loose and all(math.dist(self.maybe_loose, b) > 44 for b in self.desk.blocks):
            self.desk.blocks.append(self.maybe_loose)
        self.desk.blocks += [s for s in self.strangers if all(math.dist(s, b) > 50 for b in self.desk.blocks)]
        tall = (self.stacked[1], *(getattr(self, "pyramid", None) or ())[1:2]) if self.stacked else ()
        cozmo_desk.body["stacks"] = tuple(self.known[n][0].middle() for n in tall if n in self.known)  # a block he holds doesn't pass over these
        under = self.known[self.stacked[1]][0] if self.stacked and self.stacked[1] in self.known else None
        now = self.stacked and (self.stacked, under and (round(under.x), round(under.y)))
        if now != self.saved_stack:
            self.saved_stack = now
            place = [float(under.x), float(under.y), float(under.way)] if under else None
            (PICTURES / "stack.json").write_text(json.dumps(dict(stack=self.stacked, place=place, at=time.time(), pyramid=getattr(self, "pyramid", None))))
        if self.desk.feed:
            on_top = self.stacked[0] if self.stacked else None
            self.desk.feed.put(blocks=[(n, *b.middle(), b.way, time.monotonic() - when < 90, n == on_top)
                                       for n, (b, when) in self.known.items()], holding=self.holding)

    def gone_over(self, number: int, back: bool = False, keep: bool = True) -> None:
        """A block has fallen off the desk, or is back on it."""
        self.fell = self.fell - {number} if back else self.fell | {number}
        self.numbers = sorted({*self.numbers, number}) if back else [n for n in self.numbers if n != number]
        if keep:
            (PICTURES / "fallen.json").write_text(json.dumps(sorted(self.fell)), encoding="utf-8")

    def note(self, block: Block) -> None:
        if block.number in self.fell:
            self.desk.say(f"  block {block.number} is back on the desk")
            self.gone_over(block.number, back=True)
        self.known = {**self.known, block.number: (block, time.monotonic())}  # a new one: the watcher may be reading it

    def forget(self, number: int) -> None:
        self.missed.pop(number, None)
        gone = {number}
        if self.stacked and number in self.stacked:
            gone.add(self.stacked[0])
            self.stacked = None
        self.known = {n: k for n, k in self.known.items() if n not in gone}

    own_idea = False  # playing without having been asked, so not a word about it

    @contextlib.contextmanager
    def unasked(self):
        """Nobody told him to, so not a word: moving a block out of his own way, he said "Got it" (on the pretend desk)."""
        was, self.own_idea = self.own_idea, True
        try:
            yield
        finally:
            self.own_idea = was

    def tell(self, text: str, face: str = "Happiness") -> None:
        """Say what has just happened, without turning to the owner. Can be cut off by the wake phrase."""
        self.face(face)
        if self.own_idea or listen.silent():  # nobody asked for it
            print(f"(not aloud: {text})", flush=True)
            return
        was = getattr(self.cli, "following", False)
        self.cli.following = True  # leave his head alone
        self.cli.enable_camera(False)  # the Wi-Fi is needed for his voice
        try:
            listen.say(self.cli, self.ears, text)
        finally:
            self.cli.following = was
            self.cli.set_backpack_lights_off()
            self.cli.enable_camera()

    # Seeing

    def pictures(self, count: int, seconds: float):
        """Fresh pictures, in black and white. He must be standing still."""
        self.finder.latest, end = None, time.monotonic() + seconds
        while count and time.monotonic() < end:
            image, self.finder.latest = self.finder.latest, None
            if image is None or self.cli.camera_config is None:
                time.sleep(0.02)
                continue
            gray = np.array(image.convert("L"))
            if not scrambled(gray):
                count -= 1
                yield gray

    def in_front(self) -> list[tuple[float, float]]:
        """Where something block-shaped stands ahead of him, even if he can't tell which block it is. In most of 5 pictures, or it doesn't count."""
        self.desk.aim_head(0.0)
        time.sleep(0.2)
        x, y, heading = self.desk.where()
        near, taken = [], 0
        for gray in self.pictures(5, 3.5):
            taken += 1
            up = self.head_up()
            matrix = camera_matrix(self.cli, gray.shape[1])
            level = block_finder.levelled(gray, matrix, up) if abs(up) > 0.01 else gray
            shapes = [(f, r) for f, r in [*block_finder.block_shapes(level, matrix, self.symbols), *(s[:2] for s in block_shape.find_shapes(level, matrix, self.shape))]
                      if f < 300 and abs(r) < 90]
            if shapes:
                near.append(min(shapes))
        if len(near) < 3 or 2 * len(near) <= taken:
            return []
        f, r = np.median(near, axis=0)
        f += CAMERA_AHEAD + block_finder.BLOCK_MM / 2
        return [(x + f * math.cos(heading) - r * math.sin(heading), y + f * math.sin(heading) + r * math.cos(heading))]

    def agreed(self, sights: list[list[tuple[float, float]]]) -> list[tuple[float, float]]:
        """Middles on his map of the shapes that most of the pictures show, from each picture's (mm ahead, mm to his right)."""
        x, y, heading = self.desk.where()
        c, s, half = math.cos(heading), math.sin(heading), block_finder.BLOCK_MM / 2
        found, everything = [], [p for picture in sights for p in picture]
        for p in everything:
            near = [q for q in everything if abs(q[1] - p[1]) < 15 and abs(q[0] - p[0]) < 12 + 0.1 * p[0]]
            if len(near) < 2 or 2 * len(near) <= len(sights):
                continue
            ahead, across = np.median(near, axis=0)
            ahead += CAMERA_AHEAD + half
            spot = float(x + ahead * c - across * s), float(y + ahead * s + across * c)
            if all(math.dist(spot, other) > 40 for other in found):
                found.append(spot)
        return found

    def keep_strangers(self, blocks: list[Block]) -> None:
        """Shapes that are none of his blocks, as far as he knows, or one he can't read from here. They count until a good look shows nothing there."""
        x, y, heading = self.desk.where()
        ours = [b.middle() for b in blocks] + [b.middle() for b, _ in self.known.values()]
        ours += [(x + (NOSE + 22) * math.cos(heading), y + (NOSE + 22) * math.sin(heading))] if self.holding else []
        front, right = cozmo_desk.FRONT_EDGE - REAR, cozmo_desk.RIGHT_EDGE
        kept = [s for s in self.strangers if not covers(x, y, heading, *s, sure=True)]
        # Not by the charger and the Xbox, whose corners now and then pass for one, nor off the desk: the bed did too
        fresh = [s for s in self.shapes if 20 < s[0] < front - 5 and -cozmo_desk.MOUSE_PAD_LEFT - 20 < s[1] < right - 5]
        missing = len([n for n in self.numbers if n not in self.known and n != self.holding])  # all accounted for, there's nothing else it could be
        spots = [s for s in [*fresh, *kept] if all(math.dist(s, o) > 60 for o in ours)]
        now = []
        for spot in spots:
            if len(now) < missing and all(math.dist(spot, other) > 50 for other in now):
                now.append(spot)
        for spot in now:
            if all(math.dist(spot, old) > 50 for old in self.strangers):
                self.desk.say(f"  something block-shaped at {place_words(*spot).split(' (')[0]}, but he can't read which block it is")
        self.strangers = now

    def look_now(self, count: int = 5, head: float = 0.0) -> tuple[list[Block], int]:
        """The blocks in view, nearest first, and how many pictures that is from.

        With a count under 5 it's a quick look, over as soon as two pictures agree. More give a steadier angle.
        """
        self.desk.aim_head(head)
        self.desk.still(0.2)
        seen, taken, tops, rows, perched, shapes = {}, 0, {}, {}, {}, []
        for gray in self.pictures(count, 3.5):
            taken += 1
            up = self.head_up()
            level = block_finder.levelled(gray, camera_matrix(self.cli, gray.shape[1]), up) if abs(up) > 0.01 else gray  # as blocks_in() sees it
            here = self.blocks_in(gray, up)
            if abs(head) < 0.01:
                shapes.append([s[:2] for s in block_shape.find_shapes(level, camera_matrix(self.cli, gray.shape[1]), self.shape)])
            above = [] if self.holding or abs(head) > 0.01 or not any(b["ahead"] < STACK_SEEN for b in here) else \
                block_finder.find_blocks(level, camera_matrix(self.cli, gray.shape[1]), self.symbols, floor=block_finder.BLOCK_MM)
            for b in here:
                seen.setdefault(b["number"], []).append((b["ahead"], b["across"], b["turned"]))
                self.way_up[b["number"]] = b["way_up"]
                if "row" in b:
                    side = self.bars[b["row"]]
                    rows.setdefault(b["number"], []).append(side or "none")
                    self.facing[b["number"]] = max(rows[b["number"]], key=rows[b["number"]].count)  # most of the pictures
                    self.flat[b["number"]] = side if side in ("left", "right") else ""  # 5 of 5 such lifts hung crooked, 0 of 5 others
                    bare = rows[b["number"]].count("none")
                    (self.plain.add if bare >= 3 and bare > len(rows[b["number"]]) / 2 else self.plain.discard)(b["number"])
                if abs(head) < 0.01 and b["ahead"] < STACK_SEEN and not self.holding:
                    top = block_finder.on_top(level, camera_matrix(self.cli, gray.shape[1]), b, self.symbols)
                    if top is None and up > 0.01:  # levelling can push the top one off the picture, though the camera saw it (r92)
                        top = block_finder.on_top_raw(gray, camera_matrix(self.cli, gray.shape[1]), b, up, self.symbols)
                    for a in above:  # turned or shifted on it, on_top() can't read it: "there's nothing on block 3", with 2 up there at 21 degrees (p1)
                        if math.dist((a["ahead"], a["across"]), (b["ahead"], b["across"])) < 42 and a["number"] != b["number"]:
                            top = top or a["number"]
                            perched.setdefault((b["number"], a["number"]), []).append((a["ahead"], a["across"], a["turned"]))
                    clear = (abs(b["across"]) < 0.3 * b["ahead"] and abs(b["turned"]) < 0.5
                             and b["quad"][:, 1].min() > 1.25 * block_finder.BLOCK_MM / b["ahead"] * 285 + 4)
                    if self.stacked and b["number"] == self.stacked[1] and abs(b["turned"]) < 0.35:
                        place = block_finder.top_place(gray, camera_matrix(self.cli, gray.shape[1]), b, self.stacked[0], up, self.symbols)
                        if place is not None:
                            self.shifts.append(place[0])
                            if b["ahead"] < 170 and abs(b["turned"]) < 0.15:  # from further off or a slant it's a guess
                                self.leads.append(place[1])
                            top = top or self.stacked[0]  # on_top() only looks nearly straight above
                    if top or clear:  # at the edge of the picture or from a steep angle, not seeing one means nothing
                        tops.setdefault(b["number"], []).append(top)
            if count < 5 and seen and all(len(places) >= 2 for places in seen.values()):  # nothing yet: use every picture
                break
        self.tops, self.shapes = tops, self.agreed(shapes)
        x, y, heading = self.desk.where()
        if taken:
            self.looks += 1
            saw = "_".join(f"{n}x{len(p)}" for n, p in sorted(seen.items())) or "none"
            cv2.imwrite(str(PICTURES / f"block_{self.looks:03d}_{saw}_of_{taken}_at_{x:.0f}_{y:.0f}_{math.degrees(heading):.0f}.png"), gray)
        blocks = []
        for number, places in seen.items():
            if len(places) < 2:
                continue
            block = self.on_map(*one_side(places), number, x, y, heading)
            if self.on_desk(block):
                blocks.append(block)
        self.perched = {under: self.on_map(*one_side(places), over, x, y, heading) for (under, over), places in perched.items() if len(places) >= 2}
        for b in blocks:  # a stack from an earlier run, or one somebody else made
            stack = [t for t in tops.get(b.number, []) if t]
            if len(stack) >= 2 and not self.stacked:
                # That there is one is sure. Which is a guess (he read 3 as 1), so not one he has seen elsewhere.
                left = [n for n in self.numbers if n != b.number and n not in self.known and n not in [o.number for o in blocks]]
                top = stack[0] if stack[0] in left or not left else left[0]
                self.stacked = (top, b.number)
                self.note(b._replace(number=top))
                self.desk.say(f"  block {top} is standing on block {b.number}")
        return sorted(blocks, key=lambda b: math.dist(b[:2], (x, y))), taken

    def look(self, count: int = 5) -> list[Block]:
        """Look, and bring his memory up to date: what is there, and what should be there but isn't."""
        self.looked = time.monotonic()
        blocks, taken = self.look_now(count)
        x, y, heading = self.desk.where()
        if any(n not in [b.number for b in blocks] and covers(x, y, heading, *old.middle(), sure=True)
               for n, (old, _) in self.known.items() if not (self.stacked and n == self.stacked[0])):
            more, extra = self.look_now(5)  # look twice before deciding one has gone
            blocks, taken = blocks + [b for b in more if b.number not in [o.number for o in blocks]], taken + extra
        blocks = [b for b in blocks if b.number != self.holding]
        self.check_marks(blocks)
        loose = [old.middle() for n, (old, _) in self.known.items() if not (self.stacked and n in self.stacked)]
        if self.stacked and any(b.number == self.stacked[0] for b in blocks):
            # His top block, down on the desk? He mixes numbers up now and then, so not on one look, nor where another block is.
            top = next(b for b in blocks if b.number == self.stacked[0])
            self.apart += 1
            self.maybe_loose = None
            if self.apart < 2 or any(math.dist(top.middle(), other) < 60 for other in loose):
                blocks = [b for b in blocks if b is not top]
                self.maybe_loose = top.middle()
        elif not self.stacked or taken and self.maybe_loose and covers(x, y, heading, *self.maybe_loose, sure=True):
            self.apart, self.maybe_loose = 0, None  # it isn't there after all
        elif taken and not self.maybe_loose:
            self.apart = 0
        for b in blocks:
            for n, (old, _) in list(self.known.items()):
                if n != b.number and all(n != o.number for o in blocks) and math.dist(old.middle(), b.middle()) < 44 \
                        and not (self.stacked and n == self.stacked[0]):
                    self.forget(n)  # the same block, taken for the other one before
            if self.stacked and b.number in self.stacked:
                if b.number == self.stacked[0]:
                    self.forget(self.stacked[1])  # someone has taken the stack apart
                else:  # its place shifts with his own errors (r34: he took 6 cm for proof that it had gone)
                    tops = self.tops.get(b.number, [])
                    self.bare = 0 if any(tops) else self.bare + (len(tops) >= 2)
                    if self.bare >= 2:
                        self.desk.say(f"  nothing on block {b.number} any more")
                        self.forget(b.number)
                    else:
                        self.note(b._replace(number=self.stacked[0]))  # the top one goes where the bottom one is
            self.note(b)
        for b in blocks:
            self.missed.pop(b.number, None)
        for n, (old, _) in list(self.known.items()):
            if taken < 3 or any(n == b.number for b in blocks) or (self.stacked and n == self.stacked[0]):
                continue
            mx, my = old.middle()
            if any(math.dist(s, (mx, my)) < 45 and all(math.dist(s, b.middle()) > 40 for b in blocks) for s in self.shapes):
                self.missed.pop(n, None)  # a block stands there, though he can't read it from here: more likely that one than not
                continue
            hidden = any(math.dist(b[:2], (x, y)) < math.dist((mx, my), (x, y))
                         and abs(math.remainder(math.atan2(b.y - y, b.x - x) - math.atan2(my - y, mx - x), math.tau)) < 0.3
                         for b in blocks)
            if covers(x, y, heading, mx, my, sure=True) and not hidden:
                first = self.missed.setdefault(n, (x, y, heading))  # one miss can be a block at the very edge of his picture, or him 3 cm out (r168)
                if math.dist(first[:2], (x, y)) < 30 and abs(math.remainder(first[2] - heading, math.tau)) < 0.2:
                    continue
                self.desk.say(f"  block {n} isn't there any more")
                if self.stacked and n == self.stacked[1]:  # more likely he's a bit lost than that the stack has gone
                    self.known = {k: v for k, v in self.known.items() if k not in self.stacked}
                else:
                    self.forget(n)
        if taken:
            self.keep_strangers(blocks)
        self.share()
        return blocks

    def check_marks(self, blocks: list[Block]) -> None:
        """A block nobody has touched, just where he saw it when he was sure of his place, shows that he still is, and saves him a look at the logo.
        If it's somewhere else, somebody has most likely moved it, and he only looks at the logo if it could well be him. It never moves him on his map: he sees a block
        only to about 15 mm, which is also how far out he usually is."""
        desk = self.desk
        if desk.slipped or self.holding:  # he has been pushing them about
            self.marks.clear()
            return
        fresh = desk.unseen <= 1 and desk.since["all_turn"] < 4 and not desk.since["vouches"]
        moved, still = [], []
        for b in blocks:
            if self.stacked and b.number == self.stacked[0]:
                continue
            mark = self.marks.get(b.number)
            if mark is None or desk.unseen == 0:
                if fresh:
                    self.marks[b.number] = b
                continue
            out = math.dist(mark.middle(), b.middle())
            if out > 45:
                moved.append((b, out, (b.middle()[0] - mark.middle()[0], b.middle()[1] - mark.middle()[1])))
            elif out < 20:
                still.append((b, out))
        if moved:
            # In his last 400 looks at the logo he was over 45 mm out 3 times in 100, so a block that far from its place has nearly always been moved
            # (the owner: "he needs to trust himself more"). Only if every block seems to have moved the same way is it more likely him.
            together = len(moved) > 1 and not still and max(math.dist(one[2], other[2]) for one in moved for other in moved) < 25
            doubt = together or (not still and len(moved) == 1 and moved[0][1] < desk.may_be_out())
            for b, out, _ in moved:
                desk.say(f"  block {b.number} seems to be {out:.0f} mm from where it was, so " + ("he'll check his place" if doubt else "somebody has moved it"))
                self.marks.pop(b.number)
            if doubt:
                desk.unseen = max(desk.unseen, CHECK_EVERY)
                self.marks.clear()
                return
        for b, out in still:
            if out < 15 and desk.unseen > 1 and desk.since["vouches"] < 2:  # the logo is still what he goes by, so not for ever
                desk.say(f"  block {b.number} is where it was ({out:.0f} mm), so his place is near enough")
                desk.unseen, desk.since["vouched"] = 1, desk.since["all_turn"]
                desk.since["vouches"] += 1

    def spot_blocks(self) -> None:
        """A quick look after a drive while he wanders, to keep his memory fresh. The watcher has been looking all along, so he only stops
        for it when a block he remembers should be in view and hasn't just been seen, or he hasn't had a proper look for a while."""
        if self.desk.driver.called():
            return
        now, here = time.monotonic(), self.desk.where()
        due = any(now - when > 2.5 and covers(*here, *b.middle(), sure=True) for n, (b, when) in self.known.items())
        if due or now - self.looked > LOOK_EVERY:
            self.look(3)
            self.settle()

    def again(self, block: Block) -> Block | None:
        """A fresh sight of the block he is after."""
        x, y, heading = self.desk.where()
        close = math.dist((x, y), block.middle()) < 170
        # Close up, being 2 cm out puts it half out of his picture, mostly to his right. A glance each way beats going back to the hub (r119)
        for glance in (0, -14, 14) if close else (0, 0):
            if glance and not self.desk.face_way(heading + math.radians(glance), BLOCK_ROOM):
                continue
            near = [b for b in self.look() if b.number == block.number or math.dist(b.middle(), block.middle()) < 40]
            if near:
                return near[0]
            # Close up, the bottom of its symbol is below his view, so look down a bit.
            near = [b for b in self.look_now(5, LOOK_DOWN)[0] if math.dist(b.middle(), block.middle()) < 50 and b.number != self.holding]
            if near:
                self.note(near[0])
                return near[0]
        return None

    # Finding

    def ease_in(self) -> None:
        """Backing off may leave a corner a little over the fence, where he can't turn. Then a little way forward again."""
        desk = self.desk
        x, y, heading = desk.where()
        if fits(x, y, heading, 0.0, OPEN_WALLS):
            return
        for far in range(10, 61, 5):
            if fits(x + far * math.cos(heading), y + far * math.sin(heading), heading, 4.0, OPEN_WALLS):
                if desk.in_the_way(far) is None:
                    desk.driver.travel("forward", far, lambda: desk.ok(2 * LAST_ROOM), speed=SPEED)
                return

    def to_hub(self) -> bool:
        self.ease_in()
        x, y, heading = self.desk.where()
        if self.desk.way_round(x, y, heading, *self.desk.hub) is None and not self.desk.make_room():
            return False
        self.desk.go_to(*self.desk.hub)
        return math.dist(self.desk.where()[:2], self.desk.hub) < 40

    def go_view(self, view: tuple[float, float, float]) -> bool:
        x, y, way = view
        if math.dist(self.desk.where()[:2], (x, y)) > 10:
            if self.desk.go_to(x, y, way) != "done":
                return False
            self.desk.unseen += 1
        return self.desk.face_way(way)

    def sight_of(self, block: Block) -> tuple[float, float, float] | None:
        """Where to look at a block he remembers from, if possible with no other block in between."""
        here, spot = self.desk.where(), block.middle()
        return view_of(*here, *spot, [b for b in self.desk.blocks if math.dist(b, spot) > 40]) or view_of(*here, *spot, [])

    def find(self, but: tuple = ()) -> Block | None:
        """Find a block: in front of him, then where he last saw one, then all round his area."""
        desk = self.desk
        self.face("Confusion")

        def wanted() -> Block | None:
            return next((b for b in self.look(4) if b.number not in but), None)

        block = wanted()
        if block:
            return block
        x, y, _ = desk.where()
        gone = False
        for number in sorted((n for n in self.known if n not in but), key=lambda n: math.dist(self.known[n][0].middle(), (x, y))):
            if number not in self.known or (self.stacked and number == self.stacked[0]):
                continue
            view = self.sight_of(self.known[number][0])
            if view is None and self.to_hub():  # boxed in here, so from the middle
                if number not in self.known:  # he has just seen it isn't there (r90)
                    gone = True
                    continue
                view = self.sight_of(self.known[number][0])
            if view and self.go_view(view):
                block = wanted() or wanted()
                if block:
                    return block
                gone = gone or number not in self.known
        if gone:
            self.tell("Oh. The block's not there any more. I'll look for it.", "Surprise")
        for spot in list(self.strangers):  # something block-shaped that he couldn't read: that will be it
            way = math.atan2(spot[1] - desk.where()[1], spot[0] - desk.where()[0])
            view = self.sight_of(Block(spot[0] - 22.5 * math.cos(way), spot[1] - 22.5 * math.sin(way), way, 0))
            block = wanted() if view and self.go_view(view) else None
            if block:
                return block
        covered = np.zeros(len(cozmo_desk.CELLS), bool)
        rounds, started = 0, time.monotonic()
        for _ in range(MOST_VIEWS):
            if desk.unseen >= SEARCH_CHECK:
                self.sure_of_place()
            view = next_view(*desk.where(), covered, desk.blocks)
            if view is None and not covered.any() and math.dist(desk.where()[:2], desk.hub) > 40 and self.to_hub():
                view = next_view(*desk.where(), covered, desk.blocks)
            if view is None:
                rounds += 1
                if rounds == 2:
                    break
                covered[:] = False  # once more, from different places
                continue
            if self.go_view(view):
                block = wanted()
                if block:
                    self.noise("happy")
                    return block
            # Not what a block hides: he put 3 down in front of 2, ticked off the place where 2 was, and searched everywhere else (s1)
            covered |= covers(*view, *cozmo_desk.CELLS.T) & ~cozmo_desk.hidden_from(*view[:2], *cozmo_desk.CELLS.T, desk.blocks)
            for number, (seen, when) in list(self.known.items()):  # the watcher may have spotted one on the way
                if number not in but and when > started:
                    started = time.monotonic()
                    view = self.sight_of(seen)
                    block = wanted() if view and self.go_view(view) else None
                    if block:
                        self.noise("happy")
                        return block
        desk.say("  looked all round and can't see a block")
        self.noise("sleepy")
        self.tell("I've looked all round and I can't find " + (f"block {next(n for n in self.numbers if n not in but)}." if len(but) == len(self.numbers) - 1
                                                                   else "a block."), "Sadness")
        return None

    def in_view(self) -> np.ndarray:
        """Which squares of the desk he can see from here, leaving out what is hidden behind a block."""
        x, y, heading = self.desk.where()
        return covers(x, y, heading, *cozmo_desk.CELLS.T) & ~cozmo_desk.hidden_from(x, y, *cozmo_desk.CELLS.T, self.desk.blocks)

    def take_stock(self, longest: float = 25.0) -> None:
        """Before he wanders: where are all his blocks? One he hasn't seen may be just where he turns next (pretend outings)."""
        desk, end = self.desk, time.monotonic() + longest
        self.look(4)
        covered = self.in_view()
        while missing := [n for n in self.numbers if n != self.holding and n not in self.known and n not in (self.stacked or ())]:
            view = next_view(*desk.where(), covered, desk.blocks) if time.monotonic() < end else None
            if view is None or not self.go_view(view):
                desk.say(f"  he hasn't seen block{'s' if len(missing) > 1 else ''} {' or '.join(map(str, missing))}")
                return
            self.look(4)
            covered |= self.in_view()

    def do_find_blocks(self) -> bool:
        """Find every block he knows, without going up to them."""
        for _ in self.numbers:
            have = [n for n in self.numbers if n == self.holding or n in self.known and time.monotonic() - self.known[n][1] < 60]
            if len(have) == len(self.numbers):
                break
            if self.find(but=tuple(have)) is None:
                self.settle()
                return False
        self.settle()
        self.tell("Found them both." if len(self.numbers) == 2 else "Found them all.")
        return True

    def others(self, number: int | None) -> tuple:
        """The blocks to ignore when he was asked for a particular one."""
        return () if number is None else tuple(n for n in self.numbers if n != number)

    def do_find_block(self, block: int | None = None) -> bool:
        """Find a block and drive up to it, stopping short. True if he's in front of it."""
        self.sure_of_place()
        block = self.find(self.others(block))
        if block is None:
            return False
        desk = self.desk
        x, y, _ = desk.where()
        way, gap = math.atan2(block.y - y, block.x - x), math.dist((x, y), block[:2]) - NOSE - 45  # closer, he can't see it
        if not desk.face_way(way, BLOCK_ROOM):  # tucked in somewhere, so shuffle clear first
            if not desk.make_room():
                desk.say("  no room to turn to the block")
                return False
            x, y, _ = desk.where()
            way, gap = math.atan2(block.y - y, block.x - x), math.dist((x, y), block[:2]) - NOSE - 45
            if not desk.face_way(way, BLOCK_ROOM):
                desk.say("  no room to turn to the block")
                return False
        heading = desk.where()[2]
        for far in range(int(gap), 9, -10):
            spot = x + far * math.cos(heading), y + far * math.sin(heading)
            if can_go(x, y, heading, *spot):
                desk.go_to(*spot)
                desk.unseen += 1
                break
        self.face("Happiness")
        return math.dist(desk.where()[:2], block[:2]) < NOSE + 80

    # Moving them

    def block_safe(self) -> bool:
        """Whether a block against his front, and he himself, are inside the fence."""
        x, y, heading = self.desk.where()
        c, s = math.cos(heading), math.sin(heading)
        front = NOSE + block_finder.BLOCK_MM + 5
        return self.desk.ok() and all(in_fence(x + front * c - side * s, y + front * s + side * c, OPEN_WALLS)
                                      for side in (-28, 0, 28))

    def stays_on(self, block: Block, push: float, way: float | None = None) -> bool:
        """Whether a block pushed this far, the way he faces it, still has desk well beyond it.

        Only the front and right edges are drops. The fence is 20 mm inside those. By the monitor and the mouse pad the
        fence only keeps him off them, and there this once stopped him picking up a block for nothing (r59).
        """
        if block.number in self.may_fall and not (self.stacked and block.number in self.stacked):
            return True
        way = block.way if way is None else way
        mx, my = block.middle()
        far = push + block_finder.BLOCK_MM / 2 + KEEP_ON - 20 + (SLIP if self.desk.slipped else 0)
        front, right = max(x for x, _ in OPEN_WALLS), max(y for _, y in OPEN_WALLS)
        return all(mx + far * math.cos(way) - side * math.sin(way) < front and my + far * math.sin(way) + side * math.cos(way) < right
                   for side in (-30, 0, 30))

    def safe_to_hook(self, block: Block) -> bool:
        """For pulling only, where he leans 9 mm on it: just after a look at the logo, its middle may be this near a drop (r181)."""
        mx, my = block.middle()
        front, right = max(x for x, _ in OPEN_WALLS) + 20, max(y for _, y in OPEN_WALLS) + 20  # the real edges
        return not self.desk.slipped and mx + 10 * math.cos(block.way) < front - HOOK_KEEP and my + 10 * math.sin(block.way) < right - HOOK_KEEP

    def drive_in(self, distance: float, allowed, steer=None) -> tuple[str, float]:
        """Slowly forward against a block."""
        self.desk.slipped = True
        self.desk.unseen = max(self.desk.unseen, CHECK_EVERY)  # so sure_of_place() looks for the logo next time
        why, gone = self.desk.driver.travel("forward", distance, allowed, steer=steer, speed=SPEED)
        if why == "edge":
            gone -= self.desk.met_edge(gone, 30)
        time.sleep(0.3)
        return why, gone

    def do_push_block(self, cm: float, block: int | None = None) -> bool:
        """Push it, but never so far that the block itself would leave the fence and fall."""
        desk = self.desk
        self.sure_of_place()
        wanted = block or next((n for n in self.numbers if self.stacked and n not in self.stacked), None)  # never a stack
        self.do_find_block(wanted)  # near enough is fine: he drives the rest, and gave up here 3 times out of 3 without a word (r126 to r183)
        block = next((b for b in self.look() if wanted in (None, b.number)), None)  # again, from close up
        x, y, _ = desk.where()
        if block is None or math.dist((x, y), block[:2]) > 220:
            desk.say("  lost sight of the block" if block is None else "  he couldn't get near enough to push it")
            return False
        if not desk.face_way(math.atan2(block.y - y, block.x - x), BLOCK_ROOM):
            desk.say("  no room to face the block square on")
            return False
        if not self.stays_on(block, cm * 10, desk.where()[2]):
            desk.say(f"  block {block.number} is too near the edge to push that way")
            return False
        self.settle()
        self.face("Excitement")
        why, gone = self.drive_in(max(0.0, math.dist((x, y), block[:2]) - NOSE) + cm * 10, self.block_safe)
        desk.say(f"  pushed: {why}")
        self.noise("happy")
        desk.driver.travel("back", min(75, gone), desk.staying_in())
        desk.unseen = max(desk.unseen, CHECK_EVERY - 1)
        self.look()
        self.settle()
        return True

    def newcomer(self, tx: float, ty: float, target: Block) -> bool:
        """Whether another block, perhaps only just spotted, is close to his way there."""
        x, y, heading = self.desk.where()
        others = [b for b in list(self.desk.blocks) if math.dist(b, target.middle()) > 50]
        if any(path_distance(x, y, tx, ty, *b) < min(68, math.dist((x, y), b) - 3) for b in others):
            return True
        way = math.atan2(ty - y, tx - x)
        if math.cos(way - heading) < 0 or math.hypot(tx - x, ty - y) < 30:  # backwards, or a nudge: the line above will do
            return False
        return bool(self.holding) and cozmo_desk.drive_knocks(x, y, heading, tx, ty, others, 34)  # the turn too, as his tail swings wide with one up

    def step_to(self, tx: float, ty: float, target: Block | None = None, facing: float | None = None) -> bool:
        """Like go_to, but exact, for small moves too. False if there isn't room or he was stopped. facing: how he should end up, if he can."""
        desk = self.desk
        x, y, heading = desk.where()
        far = math.hypot(tx - x, ty - y)
        if far < 4:
            return True
        if far > 45 and facing is not None and not (target and self.newcomer(tx, ty, target)):
            path = desk.curve_to(tx, ty, facing)
            if path:
                why, gone = desk.drive_curve(path)
                desk.unseen += 2  # as below
                if why == "edge":
                    desk.met_edge(gone, 30)
                    return False
                x, y, heading = desk.where()
                far = math.hypot(tx - x, ty - y)
                if why == "done" and far < 9:
                    return True
                if why == "bump" or target and self.newcomer(tx, ty, target):
                    return False
                if far < 4:
                    return True
        way = math.atan2(ty - y, tx - x)
        backwards = abs(math.remainder(way - heading, math.tau)) > math.radians(120) and far < 100
        if backwards:
            way += math.pi  # reverse, rather than turn right round
        if plan_turn(x, y, heading, way, BLOCK_ROOM - 4) is None:
            return False
        desk.face(way)
        was, (x, y, _) = (x, y), desk.where()
        if math.dist(was, (x, y)) > 8 and not backwards:  # he had to move first, to have room to turn, or swung about with a block up: aim again
            far = math.hypot(tx - x, ty - y)
            if far < 6:
                return True
            way = math.atan2(ty - y, tx - x)
            if plan_turn(x, y, desk.heading, way, BLOCK_ROOM - 4) is None:
                return False
            desk.face(way)
        if not all(fits(x + (tx - x) * i / 8, y + (ty - y) * i / 8, way, BLOCK_ROOM - 1, OPEN_WALLS) for i in range(9)):
            return False
        if target and far > 50 and not backwards and self.watcher:  # a moment for the watcher to check what's ahead
            began, end = self.watcher.pictures, time.monotonic() + 1.2
            while self.watcher.pictures < began + 3 and time.monotonic() < end:
                time.sleep(0.03)
        if target and self.newcomer(tx, ty, target):
            return False
        why, _ = desk.driver.travel("back" if backwards else "forward", far,
                                    lambda: desk.ok(BLOCK_ROOM - 4) and not (target and self.newcomer(tx, ty, target)),
                                    speed=CRUISE if far > 50 else SPEED)
        time.sleep(0.3)
        if far > 20:
            desk.unseen += 1  # these little drives lose his place too, so they count towards looking at the logo (r84)
        desk.where()
        desk.unseen += 1
        return why == "done"

    def go_round(self, route, block: Block) -> Block | None:
        """Drive a route from way_in() and look at the block from there. None if he couldn't, or can't see it."""
        for tx, ty, way in route:
            if not self.step_to(tx, ty, block, way):
                return None
            self.desk.face(way)
        return self.again(block)

    def truer(self, block: Block) -> Block:
        """From 20 cm he sees a block turned up to 10 degrees wrong, so he lined up 15 to 33 mm to one side (r127 to r135). If it
        hasn't moved since he last saw it from close up, go by the angle it had then."""
        was = self.close_up.get(block.number)
        if was is None or math.dist(was.middle(), block.middle()) > 30 or math.dist(self.desk.where()[:2], block[:2]) < 170:
            return block
        wrong = math.remainder(block.way - was.way, math.pi / 2)
        if abs(wrong) > math.radians(15):
            return block
        mx, my = block.middle()
        way, half = block.way - wrong, block_finder.BLOCK_MM / 2
        self.desk.say(f"  from here block {block.number} looks {math.degrees(wrong):+.0f} degrees off how it stood close up, so he's going by that")
        return block._replace(x=mx - half * math.cos(way), y=my - half * math.sin(way), way=way)

    def right_here(self, wanted: int | None) -> bool:
        """Is one right in front of him, well inside the desk, so he can skip checking his place first? Going to the middle to see the logo
        and coming back to a block he had just put down took 20 to 30 s, and he was never more than 12 mm out (r127 to r138)."""
        desk = self.desk
        if desk.unseen > 7 or desk.since["all_turn"] > 12:  # having slipped is fine: he always has, pressing on the stack
            desk.say(f"  checking his place first: {desk.unseen} drives and {desk.since['all_turn']:.0f} radians of turning since the last look")
            return False
        self.settle()
        return any(b.number not in self.others(wanted) and math.dist(desk.where()[:2], b[:2]) < 230 and 180 < b.x < 330 and -300 < b.y < 40
                   and not (self.stacked and b.number in self.stacked) for b in self.look())

    def square_up(self, block: Block, press: float = PRESS) -> Block | None:
        """Stand square on to one of the block's sides, ready to drive straight in. Returns a fresh sight of it.

        Only a side from which pushing against it this far can't send it off the desk.
        """
        desk, tried_round = self.desk, False
        for attempt in range(6):
            block = self.truer(block)
            x, y, heading = desk.where()
            off = (y - block.y) * math.cos(block.way) - (x - block.x) * math.sin(block.way)  # sideways from straight in front
            twist = math.remainder(block.way - heading, math.tau)
            aim = math.remainder(math.atan2(block.y - y, block.x - x) - heading, math.tau)
            desk.say(f"  block {block.number} is {math.hypot(block.x - x, block.y - y):.0f} mm off, {off:+.0f} mm to one side, "
                     f"{math.degrees(twist):+.0f} degrees twisted; he's at {x:.0f}, {y:.0f}, facing {math.degrees(heading):.0f}")
            # drive_onto() corrects the rest on the way in
            over = -16.0 if block.number in self.may_fall else -40.0 if block.x < 20 and block.y < 0 else None  # the corner by the monitor, or only for a grab he's allowed to risk: a corner 1 cm over the edge
            run = math.dist((x, y), block[:2]) - NOSE - SHORT_OF  # how far he can steer for before the last look
            safe = lambda way, b=block: self.stays_on(b, press + 5, way) and not (self.room_after and self.shut_in(b, way)) \
                and (self.one_way is None or abs(math.remainder(way - self.one_way, math.tau)) < 0.5)  # 5 mm, as he sees it a little differently each time
            others = [b for b in desk.blocks if math.dist(b, block.middle()) > 50]
            if not tried_round and self.fussy and self.flat.get(block.number) and press == PRESS:
                tried_round = True
                under = 1 if self.flat[block.number] == "right" else -1  # the bar points to its underneath. The other way is its light side, which he can't grip (owner). Light up or down is fine
                route = None
                for room in (0.0, BLOCK_ROOM):
                    route = route or way_in(x, y, heading, block[:2], block.way, others, (under,), room, over, safe)
                desk.say("  it's lying on its side, " + ("so he's going round to a side he can grip" if route else "and he can't get round to a side he can grip"))
                if route is None:
                    return None
                if route:
                    better = self.go_round(route, block)
                    if better is not None:
                        block = better
                        continue
                    fresh = self.again(block)
                    if fresh is None:
                        desk.say("  lost sight of the block")
                        return None
                    block = fresh
                    continue
            if safe(block.way) and attempt and abs(off) < ((28 if attempt < 2 else 36) if run > 35 else 10 if attempt < 3 else 24) and abs(twist) < math.radians(15) and abs(aim) < math.radians(8):
                return block
            if safe(block.way) and not attempt and 100 < math.dist((x, y), block[:2]) < 200 and abs(off) < 9 and abs(twist) < math.radians(7) and abs(aim) < math.radians(8):
                return block  # already square to it
            route = None
            for quarters in ((0,), (0, 1, -1, 2)) if attempt else ((0, 1, -1, 2),):
                for room in (0.0, BLOCK_ROOM):
                    route = route or way_in(x, y, heading, block[:2], block.way, others, quarters, room, over, safe)
            if route is None:
                bar = next((o for o in others if any(way_in(x, y, heading, block[:2], block.way, [b for b in others if b != o], (0, 1, -1, 2), room, over, safe)
                                                     for room in (0.0, BLOCK_ROOM))), None)
                kept, self.leave_open, self.open_sides = self.leave_open, block, (0, 1, -1, 2)  # or he puts it down in the way again (a5)
                try:
                    moved = bar and self.shift_block(bar)
                finally:
                    self.leave_open, self.open_sides = kept, (0,)
                if moved:  # only another block stopped him (r147), and it's out of the way now
                    fresh = self.find(self.others(block.number))
                    if fresh is None:
                        return None
                    block = fresh
                    continue
                desk.say("  no room to get square to the block")
                return None
            desk.say("  lining up by way of " + ", then ".join(f"{tx:.0f}, {ty:.0f}, facing {math.degrees(w):.0f}" for tx, ty, w in route))
            replan = False
            for tx, ty, way in route:
                if not self.step_to(tx, ty, block, way):
                    if self.newcomer(tx, ty, block):
                        desk.say("  there's another block that way, so he's working out a new one")
                        replan = True
                        break
                    desk.say("  couldn't get square to the block")
                    return None
                desk.face(way)
            if replan and self.again(block) is None:
                view = self.sight_of(block)
                if view is None or not self.go_view(view):
                    return None
            fresh = self.again(block)
            if fresh is None:
                desk.say("  lost sight of the block")
                return None
            block = fresh
        desk.say("  couldn't get square to the block")
        return None

    def drive_onto(self, block: Block, press: float, high: bool = False, margin: float = BLOCK_ROOM - 4,
                   hook: bool = False) -> tuple[str, float, Block]:
        """Drive in until he touches the block, watching it and steering on the way. Returns why he stopped, how far he
        went and where the block was.

        He stops just short, where he can still see it, and looks again. If he'd meet it crooked he backs off for another
        go, so only the last few centimetres are done without seeing it. With high, his lift goes up for a block that
        stands on this one, once he no longer needs to see past it.
        """
        desk, total = self.desk, 0.0
        if not self.stays_on(block, press) and not (hook and self.safe_to_hook(block)):
            desk.say(f"  block {block.number} is too near the edge to push against")
            return "too near the edge", 0.0, block
        allowed = lambda: desk.ok(margin)

        def onwards():  # a corner may be a little over the fence, and going in to the block brings it back (r42, r43)
            return allowed if allowed() else lambda: desk.ok(LAST_ROOM - 10)

        for go in range(APPROACHES):
            self.breather()
            desk.aim_head(APPROACH_HEAD)
            gap = math.dist(desk.where()[:2], block[:2]) - NOSE
            if go == 0 and gap < SHORT_OF + 35:  # too short to watch it on the way in, so back up a little first (r26 missed twice)
                x, y, heading = desk.where()
                room = [far for far in range(15, 61, 5) if fits(x - (far + 5) * math.cos(heading), y - (far + 5) * math.sin(heading), heading,
                                                                BLOCK_ROOM, OPEN_WALLS)
                        and all(math.dist((x - far * math.cos(heading), y - far * math.sin(heading)), b) > 75 for b in desk.blocks)]
                back = next((far for far in room if gap + far >= SHORT_OF + 45), max(room, default=0))
                if back:
                    _, gone = desk.driver.travel("back", back, allowed, speed=SPEED)
                    total -= gone
                    time.sleep(0.2)
                    gap = math.dist(desk.where()[:2], block[:2]) - NOSE
            how = learner.choose("steer", tuple(STEER)) if not high else "firm"  # nothing new beside a stack
            eyes = Approach(self, block, how=how)
            try:
                if gap > SHORT_OF + 8:
                    usual, desk.driver.most_bend = desk.driver.most_bend, eyes.bend
                    try:
                        why, gone = desk.driver.travel("forward", gap - SHORT_OF, onwards(), steer=eyes.steer, speed=eyes.speed)
                    finally:
                        desk.driver.most_bend = usual
                    total += gone
                    if why == "edge":
                        total -= desk.met_edge(gone, 30)
                    if why != "done":
                        return why, total, block
            finally:
                eyes.close()
            time.sleep(0.3)
            block = eyes.block
            near = [b for b in self.look_now(5, APPROACH_HEAD)[0] if math.dist(b.middle(), block.middle()) < 40]
            if near:
                block = near[0]._replace(number=block.number)
                self.close_up[block.number] = block
            x, y, heading = desk.where()
            off = (y - block.y) * math.cos(block.way) - (x - block.x) * math.sin(block.way)
            twist = math.degrees(math.remainder(block.way - heading, math.tau))
            off -= self.side + self.lean
            desk.say(f"  close to block {block.number}: {off:+.0f} mm to one side (aiming {self.side + self.lean:+.0f}), {twist:+.0f} degrees, "
                     f"from {eyes.seen} pictures on the way" + ("" if near else ", can't see it now"))
            if near and gap > SHORT_OF + 40:
                learner.note("steer", abs(off) < 4 and abs(twist) < 4.5, how, off=round(off, 1), twist=round(twist, 1), went=round(gap - SHORT_OF))
            # The last look puts right how far to one side he is, but not his angle. Pushing in 12 to 20 mm at 6 degrees or more slid him
            # 2 mm sideways, so only one hook caught (r85, r87). The good lifts were nearly all within 4.
            if abs(off) < 7 and abs(twist) < 4.5:
                break
            if go == APPROACHES - 1:
                if abs(twist) > 6:
                    return "too crooked", total, block
                break
            way = block.way if plan_turn(x, y, heading, block.way, BLOCK_ROOM - 4) is not None else heading
            if not all(fits(x - far * math.cos(way), y - far * math.sin(way), way, BLOCK_ROOM - 4, OPEN_WALLS) for far in (15, 30, 40)):
                if abs(off) > 11 or abs(twist) > 14:
                    return "too crooked", total, block  # it would only slip off his lift. He'll line up afresh
                break  # no room to back off for another go
            if way != heading:
                desk.face(way)  # backing off along a slant would undo what he has just gained
            x, y, heading = desk.where()  # no further than leaves him inside the fence, or he can't come forward again (r42)
            room = max((far for far in range(15, APPROACH_BACK + 1, 5) if fits(x - (far + 5) * math.cos(heading), y - (far + 5) * math.sin(heading),
                                                                             heading, BLOCK_ROOM, OPEN_WALLS)), default=15)
            why, gone = desk.driver.travel("back", room, allowed, speed=BACK_OFF)
            total -= gone
            time.sleep(0.3)
            if gone < 30:
                break  # no room to try again
        self.breather()
        hold = Approach(self, block, look=False)  # the last bit, along the line he has worked out
        if not allowed():  # a shade over the line already, and driving in takes him away from it
            allowed = lambda: desk.ok(LAST_ROOM - 6)
        left = math.dist(desk.where()[:2], block[:2]) - NOSE
        if high or left > LAST_LOOK + 5:  # never at a stack without a last look
            short = LIFT_GAP if high else LAST_LOOK
            why, gone = ("done", 0.0) if left < short + 5 else desk.driver.travel("forward", left - short, allowed, steer=hold.steer, speed=SPEED)
            total += gone
            if why == "edge":
                total -= desk.met_edge(gone, 30)
            if why != "done":
                return why, max(0.0, total), block
            if high:
                # His lift goes up first, well clear, or the prongs brush the bottom block on their way: from -3 and from 10 mm they
                # nearly had the stack over (r97, r98, the owner saw both). Then he lines up. He can see the bottom block's frame under
                # his lift (the owner asked). Until r104 he lined up first and backed off to lift, which left him 5 mm to one side.
                left = math.dist(desk.where()[:2], block[:2]) - NOSE
                if left < LIFT_GAP - 5:
                    _, gone = desk.driver.travel("back", LIFT_GAP - left, allowed, speed=SPEED)
                    total, left = total - gone, left + gone
                desk.say(f"  raising his lift {left:.0f} mm from touching, then lining up")
                if left < LIFT_GAP - 10:
                    return "no room to raise his lift", max(0.0, total), block
                self.lift_to_top()
                left = self.centre_on(block, -self.lean, 10)
                if left is None:
                    return "not in line with its slots", max(0.0, total), block
                if left > LAST_LOOK + 5:
                    why, gone = desk.driver.travel("forward", left - LAST_LOOK, allowed, speed=SPEED)
                    total += gone
                    if why != "done":
                        return why, max(0.0, total), block
            left = self.centre_on(block, -self.lean if high else 0.0, 6 if high else 9)
            if left is None:
                return "not in line with its slots", max(0.0, total), block
            why, gone = self.drive_in(left + press, allowed)
            return why, max(0.0, total + gone), block
        why, gone = self.drive_in(left + press, allowed, hold.steer)
        return why, max(0.0, total + gone), block

    def lift_to_top(self) -> None:
        self.cli.set_lift_height(ON_TOP + self.higher, max_speed=1.5)  # level with the holes in the top block. At LET_GO he missed them (r44)
        time.sleep(1.0)
        self.snap("top")

    def centre_on(self, block: Block, aim: float = 0.0, most: float = 9) -> float | None:
        """Just short of a block, turn until its symbol's frame is dead ahead, going by the picture alone. Returns mm left to
        touching it, or None if he is too far off to put right here. aim is how far to its right to point instead, in mm.
        most is how many mm off he may be to put it right here: less by a stack, as going in wrong knocks it over (r82).

        His prongs go in slots 7 mm wide, so 1 mm is as far off as he should be. By his map he was 3 to 7 mm off at each
        miss he took a picture of (r62 and r69).
        """
        desk = self.desk
        left = math.dist(desk.where()[:2], block[:2]) - NOSE
        desk.aim_head(0.0)
        for go in range(6):
            time.sleep(0.2)
            shots = list(self.pictures(3, 2.5))
            if shots:
                cv2.imwrite(str(PICTURES / f"grab_{self.looks:03d}_last{go}.png"), shots[-1])
            seen = [s for g in shots if (s := block_finder.frame_near(g, camera_matrix(self.cli, g.shape[1]), left + NOSE - CAMERA_AHEAD))]
            if len(seen) < 2:
                desk.say("  can't make out its frame close up, so he's not going in")  # his map is 2 mm or more out (r82, r88)
                return None
            across, ahead = float(np.median([s[0] for s in seen])), float(np.median([s[1] for s in seen]))
            left = ahead + CAMERA_AHEAD - NOSE
            desk.say(f"  last look: its middle is {across:+.1f} mm to his right, {left:.0f} mm from touching" + (f", aiming {aim:+.0f}" if aim else ""))
            across += aim
            if abs(across) > most:
                return None
            if abs(across) < 0.8 or go == 5:
                return left if abs(across) < 1.2 else None  # at 1.5 mm only one hook caught (r85)
            # Such small turns go about 1.75 times as far as they should with 0.65 here: he swung from side to side in r73 to r85.
            before, turn = desk.where()[2], -0.38 * math.atan2(across, ahead + CAMERA_AHEAD)
            desk.driver.tiny_turn(turn, lambda: desk.ok(LAST_ROOM - 12))
            time.sleep(0.15)
            wrong = math.degrees(math.remainder(desk.where()[2] - before - turn, math.tau))
            if abs(wrong) > 8:
                desk.say(f"  that little turn went {wrong:+.0f} degrees wrong, so he's starting again")
                return None
        return None

    def right_in(self) -> bool | None:
        """Pressed against a stack: is he close enough for his hooks to be in the top block? The bottom one's face then fills his view,
        plain. Short of that he still sees the black of its symbol: 0.24 or more of the middle was dark at the misses of r119 to r132,
        0.02 or less when he was in.
        """
        shots = list(self.pictures(2, 1.0))
        if not shots:
            return None
        dark = []
        for g in shots:
            middle = cv2.GaussianBlur(g, (5, 5), 0)[45:195, 20:300]
            dark.append(float((middle < 0.55 * np.percentile(middle, 90)).mean()))
        self.desk.say(f"  pressed: {np.median(dark):.2f} of his view is dark")
        return float(np.median(dark)) < 0.1

    def lift_still(self, longest: float) -> None:
        """Wait until his lift has stopped moving, and no longer than this many seconds."""
        end, last, since = time.monotonic() + longest, None, time.monotonic()
        time.sleep(0.3)  # to get going
        while time.monotonic() < end:
            now = self.cli.lift_position.height.mm  # really radians, whatever pycozmo calls it
            if last is None or abs(now - last) > 0.01:
                last, since = now, time.monotonic()
            elif time.monotonic() - since > 0.3:
                return
            time.sleep(0.03)

    def raise_gently(self, height: float) -> bool:
        """Raise his lift with a block on it. False if it was too heavy: he felt himself tip forward, and set it down again.

        On block 2 stood twisted on block 3, he took 3 for a loose one, lifted both, tipped on to his nose, and told the owner "I've been
        picked up". So here a tip is his own doing. Being picked up looks the same to him, but then he isn't level again a moment later."""
        driver = self.desk.driver
        level, was_rear, was_tilt = self.cli.pose_pitch.radians, driver.may_rear, driver.max_tilt
        dip = lambda: math.degrees(level - self.cli.pose_pitch.radians)
        heavy = False
        driver.may_rear, driver.max_tilt = True, math.radians(40)
        try:
            self.cli.set_lift_height(height, accel=4.0, max_speed=1.2)  # gently, so it doesn't slip off one side. 1.6 missed twice
            end, last, since = time.monotonic() + 2.2, None, time.monotonic() + 0.3  # as lift_still(), but feeling for a tip all the while
            while time.monotonic() < end:
                if dip() > TOO_HEAVY:
                    heavy = True
                    break
                now = self.cli.lift_position.height.mm
                if last is None or abs(now - last) > 0.01:
                    last, since = now, max(since, time.monotonic())
                elif time.monotonic() - since > 0.3:
                    break
                time.sleep(0.02)
            if heavy:
                most = dip()
                self.cli.set_lift_height(32.0, accel=4.0, max_speed=1.5)
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    most = max(most, dip())
                    time.sleep(0.03)
                self.desk.say(f"  too heavy: his front dipped {most:.0f} degrees, so he set it down. Now {dip():+.0f}")
                if abs(dip()) < REARING and (driver.fatal == "he was picked up" or (driver.fatal or "").startswith("he is tilted")):
                    driver.fatal = None
        finally:
            driver.may_rear, driver.max_tilt = was_rear, was_tilt
        return not heavy

    def view_up(self) -> np.ndarray | None:
        """What he sees looking up past his raised lift, roughly. A block on it nearly fills the picture."""
        self.cli.set_lift_height(CARRY, max_speed=3.0)
        self.cli.set_head_angle(HEAD_UP, max_speed=4.0)
        time.sleep(1.0)
        taken = [cv2.resize(cv2.GaussianBlur(even_light(g), (0, 0), 4), (80, 60), interpolation=cv2.INTER_AREA)
                 for g in self.pictures(3, 2.0)]
        return np.median(taken, axis=0).astype(np.float32) if taken else None

    def crooked(self) -> bool:
        """Whether the block on his lift hangs by one hook. In r85 he carried one like that, which hid everything from his camera."""
        self.cli.set_lift_height(CARRY)  # not settle(): holding isn't set yet, so that would lower it
        self.desk.aim_head(0.0)
        time.sleep(0.5)
        return sum(block_finder.askew(g) for g in self.pictures(5, 3.0)) >= 3  # it sees 4 in 5 crooked ones, and 1 in 20 others

    def front_view(self) -> np.ndarray | None:
        """His level view with his lift up, smoothed. A block on it shows its underside along the top."""
        self.cli.set_lift_height(CARRY)
        self.desk.aim_head(0.0)
        time.sleep(0.3)
        shots = [cv2.GaussianBlur(even_light(g), (0, 0), 2).astype(np.float32) for g in self.pictures(3, 2.0)]
        return np.median(shots, axis=0).astype(np.float32) if shots else None

    def underside(self, now: np.ndarray) -> float:
        """How well the top of this view matches the one when he picked his block up. It may show 20 pixels higher or lower."""
        top = cv2.copyMakeBorder(now[:80], 20, 0, 0, 0, cv2.BORDER_REPLICATE)[:, 40:280]
        return float(cv2.matchTemplate(top, self.held_front[8:44, 60:260], cv2.TM_CCOEFF_NORMED).max())

    def still_holding(self) -> bool:
        """Checks that a carried block is still there, and owns up if it isn't."""
        if not self.holding or not self.trust_up or self.held_view is None:
            return bool(self.holding)
        front = self.front_view()
        if self.held_front is not None and front is not None and self.underside(front) > SEEN_ON_LIFT:
            return True
        now = self.view_up()  # quite often wrong by itself: in r99 it said a block hanging in plain view had gone
        like = 1.0 if now is None else alike(self.held_view, now)
        self.settle()
        if like >= LOST_VIEW:
            return True
        self.desk.say(f"  dropped the block (looks {like:.2f} like it did)")
        self.let_go()
        self.tell("I've dropped it.", "Sadness")
        return False

    def snap(self, stage: str, head: float = 0.0) -> np.ndarray | None:
        """A picture of the grab itself for camera_log, to see why he misses, and roughly what it shows."""
        self.desk.aim_head(head)
        for g in self.pictures(1, 1.0):
            cv2.imwrite(str(PICTURES / f"grab_{self.looks:03d}_{stage}_lift_{self.cli.lift_position.height.mm:.0f}.png"), g)
            return cv2.resize(cv2.GaussianBlur(even_light(g), (0, 0), 4), (80, 60), interpolation=cv2.INTER_AREA).astype(np.float32)
        return None

    def lift_it(self, block: Block, press: float = PRESS, shift: float = 0.0) -> str:
        """He is square on to the block. Drive in, lift, back out and check. Returns held, missed or short.

        shift aims this many mm further to one side than usual, for another go after a miss.
        """
        desk = self.desk
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True  # not to be interrupted until he knows whether he has it
        cozmo_desk.body["grabbing"] = True
        try:
            beside = [n for n in self.known if n != block.number]
            empty = self.view_up() if self.trust_up else None
            self.settle()
            self.face("Excitement")
            self.lean = shift
            try:
                why, gone, block = self.drive_onto(block, press)
            finally:
                self.lean = 0.0
            if why not in ("done", "bump"):
                desk.say(f"  couldn't reach the block ({why})")
                desk.driver.travel("back", gone, lambda: desk.ok(LAST_ROOM - 12), speed=SPEED)  # the way he came, so he may be over the fence
                return "short"
            before = self.snap("pressed")
            under = desk.where()[0] < cozmo_desk.MONITOR_OUT - 40 and desk.where()[1] < -20  # the monitor hangs over there, so clear of it before going right up
            if not self.raise_gently(LOW_LIFT if under else CARRY):
                self.snap("heavy")
                desk.driver.travel("back", max(75, gone), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                desk.unseen += 1
                desk.slipped = True
                self.known = {n: k for n, k in self.known.items() if n != block.number}
                self.look(8)  # is there another on top? Then look_now() says so
                return "heavy"
            after = self.snap("raised")
            nothing = before is not None and after is not None and alike(before, after) > NOTHING_ROSE
            # The block counts as part of him only once he has backed off. By the charger it kept him from backing off at all, and
            # too close to read the block left on the desk, he took it for lifted (r62). Backing away only takes it further from things.
            for _ in range(3):  # small turns seldom go as far as they're told, so see whether it was enough
                turn = cozmo_desk.turn_to_back_off(*desk.where())
                if not turn:
                    break
                desk.say(f"  turning {math.degrees(turn):+.0f} degrees first, so that he isn't backing towards the edge")
                (desk.driver.tiny_turn if abs(turn) < math.radians(8) else desk.driver.turn)(turn, lambda: desk.ok(LAST_ROOM - 14))
                time.sleep(0.2)
            _, back = desk.driver.travel("back", max(90 if block.x < 20 else 45, gone), lambda: desk.ok(LAST_ROOM - 12 if desk.where()[0] < 60 else BLOCK_ROOM - 4), speed=SPEED)  # to where he had room to turn
            cozmo_desk.body["holding"] = True
            if under:
                self.cli.set_lift_height(CARRY, accel=4.0, max_speed=1.2)
                time.sleep(1.2)
            time.sleep(0.3)
            # Another block standing just behind isn't this one left on the desk (he put it down for that).
            # Nor is one he had lost sight of behind it (r17: block 1, 67 mm further on), so another number must be right on the spot.
            # Here it matters that a block is there, not which one: he couldn't tell 1 from 3, so he took it for gone (r63).
            self.clearly = 0.0
            try:
                left = self.look_now()[0]
            finally:
                self.clearly = block_finder.CLEARLY
            on_desk = [b for b in left if (gap := math.dist(b.middle(), block.middle())) < 90
                       and (b.number == block.number or gap < 30 or (b.number not in beside and gap < 40))]
            on_desk = [b._replace(number=block.number) for b in on_desk]
            full = self.view_up() if self.trust_up and not on_desk else None
            like = None if empty is None or full is None else alike(empty, full)
            if on_desk:
                desk.say("  not lifted: he can see it's still on the desk")
                self.note(on_desk[0])
            elif back < 35:
                desk.say(f"  he only got {back:.0f} mm back, too close to tell whether he has it, so he counts it as missed")
            elif nothing and (like is None or like > UP_CHANGED):  # block 3 tipped over the front edge as he pressed, and he said "Got it" and went to stack it
                mx, my = block.middle()
                over = mx > cozmo_desk.FRONT_EDGE - 110 or my > cozmo_desk.RIGHT_EDGE - 60  # it was 88 mm from the front by his map, which was 3 cm out
                desk.say("  not lifted: the view in front didn't change as his lift went up" + (", so it has gone over the edge" if over else ""))
                if over:
                    self.gone_over(block.number)
                    self.let_go()
                    self.forget(block.number)
                    self.share()
                    return "fell"
            elif self.fussy and self.crooked():
                desk.say("  it's hanging crooked, so he's putting it down to take it again")
                # Back where it stood: in r88 he left it 19 cm from the charger, with no room to get at it again.
                desk.driver.travel("forward", max(0.0, back - 15), lambda: desk.ok(LAST_ROOM - 12), speed=SPEED)
                self.let_go()
                desk.driver.travel("back", 40, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                for b in self.look_now()[0]:
                    if b.number == block.number:
                        self.note(b)
                self.share()
                return "missed"
            elif like is not None and like > SAME_VIEW:
                desk.say(f"  not lifted: nothing on his lift (the view up looks {like:.2f} the same)")
            else:
                self.holding, self.held_view, self.held_front = block.number, full, self.front_view()
                self.marks.pop(block.number, None)  # he's moving that one himself
                self.forget(block.number)
                desk.say(f"  picked up block {block.number}" + ("" if like is None else f" (view up {like:.2f} the same)"))
                desk.hub = desk.hub_clear_of(list(desk.blocks)) or desk.hub  # if this one was in front of his charger, he has his usual turning spot back
                self.share()
                self.settle()
                return "held"
            self.let_go()
            if not on_desk:  # was it there after all? Then lowering his lift has just put it down in a new place
                desk.driver.travel("back", 40, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                moved = [b for b in self.look_now()[0] if b.number == block.number
                         and math.dist(b.middle(), block.middle()) > 40]
                if moved:
                    self.wrong_up += 1  # once may be a real drop. Twice, and looking up just doesn't show a held block
                    self.trust_up = self.wrong_up < 2
                    desk.say("  he had it for a moment" + ("" if self.trust_up else ". He'll stop relying on looking up"))
                    self.note(moved[0])
                else:
                    self.forget(block.number)
            self.share()
            return "missed"
        finally:
            desk.busy, self.handling = was_busy, was_handling
            cozmo_desk.body["grabbing"] = False

    def do_pick_up(self, block: int | None = None) -> bool:
        """Lift a block. He only says he has it once he has checked."""
        wanted = block
        if self.holding and self.still_holding():
            if wanted in (None, self.holding):
                return True
            if not self.do_put_down():
                return False
        if self.stacked and wanted == self.stacked[0]:  # up there he never finds it by looking round the desk
            return self.do_unstack()
        here = self.right_here(wanted)
        if not here:
            self.sure_of_place()
        pulled, pushed, turned, rolled = 0, False, 0, 0
        trouble, stuck = None, ()  # stuck: ones he couldn't get square to, so if any block will do he tries another (r79)
        for attempt in range(5):
            self.settle()
            if self.desk.slipped and (attempt or not here):
                self.sure_of_place()
            found = self.find((*self.others(wanted), *stuck))
            if found is None:
                return False
            if self.stacked and found.number in self.stacked:
                top = self.stacked[0]
                if not self.do_unstack():
                    if self.stacked:
                        return False
                    self.desk.say("  somebody has taken his stack apart, so he starts again with loose blocks")
                    self.look()
                    continue
                if wanted in (None, top):
                    return True
                self.put_aside()  # he was asked for the bottom one
                if self.holding:
                    return False
                continue
            beside = found.x < 20  # between his charger and the monitor
            risk = found.number in self.may_fall
            if not beside and turned < 2 and not self.reachable(found):
                turned += 1
                if self.turn_stack(found):
                    continue
            with cozmo_desk.beside_charger(beside, 6 if risk else None), self.by_monitor(found):
                block = self.square_up(found)
            if block is None:
                trouble = "I can see it, but I can't get square to it. Could you turn it, or move it nearer the middle?"
                if pulled < 2 and not beside:  # by an edge: hook it and pull it in, then have another go (r107). Once wasn't enough by the right edge (a14)
                    pulled += 1
                    if self.to_hub():
                        self.sure_of_place()
                        near = self.find(self.others(found.number))
                        if near is not None and self.pull_in(*self.side_to_pull(near, PRESS + 10)):
                            continue
                if not pushed and not beside:  # with no way round to a side it faces, make it face him
                    pushed = True
                    if self.push_straight(found.number):
                        continue
                if attempt < 2 and self.to_hub():
                    if wanted is None and attempt:
                        stuck += (found.number,)
                    continue
                break
            if block.number in self.plain:
                # He can never lift from the light side, whichever way the block lies (the owner). It looks like the underneath, but
                # either way, rolled towards him, the side he sees goes to the bottom and the ones all round have their bar at the top or bottom.
                trouble = "It's on its side with the light towards me, and I can't lift it by that."
                if rolled == 2:
                    break
                self.desk.say(f"  block {block.number} shows him a side with no bar, which he can't lift by, so he's rolling it towards him first")
                self.roll_once(block.number, *ROLLS[rolled][:2])
                rolled += 1
                continue
            trouble = "I can't get a grip on it. It's still on the desk."
            with cozmo_desk.beside_charger(beside, -2 if risk else None, deep=beside and found.y < 0):
                press, shift = GRABS[min(attempt, len(GRABS) - 1)]
                self.desk.say(f"  grab {attempt + 1}: pressing {press} mm, {shift:+} mm to one side of usual")
                began = time.monotonic()
                # A block standing by the monitor: the last few mm of the grab went over the fence (pretend desk, 2 of 6). There's no drop that way.
                with cozmo_desk.near_monitor(block.middle()[1] < -95 and math.sin(block.way) < -0.5):
                    result = self.lift_it(block, press, shift)
            if result == "fell":
                self.noise("sleepy")
                self.tell(f"Block {block.number} has fallen off the desk. Could you put it back for me?", "Sadness")
                self.settle()
                return False
            if result == "heavy":
                if self.stacked:
                    self.tell("That one has another on top. It's too heavy for me.", "Confusion")
                    self.settle()
                    return False
                trouble = "It's too heavy for me."
                continue
            if result != "short":
                learner.note("pick up", result == "held", took=time.monotonic() - began, block=block.number, go=attempt + 1)
            if result == "held":
                self.noise("happy")
                self.tell("Got it.", "Excitement")
                self.settle()
                return True
            if result == "missed" and attempt < 2:
                self.tell("Missed it. I'll try again.", "Annoyance")
        self.noise("sleepy")
        self.tell(trouble, "Sadness")
        self.settle()
        return False

    def spot_stack(self) -> None:
        """Go round the blocks he can find, looking at each from near enough to see whether another stands on it (r94)."""
        checked = []
        while not self.stacked and len(checked) < len(self.numbers):
            found = self.find(tuple(checked))
            if found is None:
                return
            for _ in range(2):  # the second look from somewhere else, or closer
                if self.stacked or any(self.tops.get(found.number, [])):
                    break
                mx, my = found.middle()
                options = []
                for cost, x, y, way in cozmo_desk.views(*self.desk.where(), []):
                    aim = math.atan2(my - y, mx - x)
                    ahead = math.dist((x, y), (mx, my)) - CAMERA_AHEAD - block_finder.BLOCK_MM / 2
                    turned = abs(math.remainder(aim - found.way, math.pi / 2))  # on_top() needs one side nearly facing him
                    if 125 < ahead < STACK_SEEN - 30 and turned < 0.4 and abs(math.remainder(aim - way, math.tau)) < math.pi / 12 \
                            and fits(x, y, aim, cozmo_desk.PLAN_MARGIN, OPEN_WALLS):
                        options.append((cost, x, y, aim))
                if not options:
                    self.desk.say(f"  nowhere near enough to see what's on block {found.number}")
                    break
                if self.go_view(min(options)[1:]):
                    self.look()
            checked.append(found.number)

    def do_unstack(self) -> bool:
        """Take the top block off his stack and keep hold of it: the way he stacks, backwards. apart: it turned out to be apart already."""
        self.apart = False
        if getattr(self, "pyramid", None) and self.in_pyramid():
            self.tell("I haven't learned to take a pyramid down yet.", "Confusion")
            return False
        # by_monitor() and pull_far() are here because he pulled his stack 6 cm in, beside the monitor, and then had no room to stand square to it (a1)
        return self.unstack()

    def by_monitor(self, block: Block):
        """near_monitor(), if only the gap the fence keeps to the monitor stops him standing square to this block, or going the last bit in to it
        (3 of 6 pretend grabs at the top one stopped there, and then he couldn't turn). There's no drop that way."""
        return cozmo_desk.near_monitor(self.squeezed(block) or block.middle()[1] < -95 and math.sin(block.way) < -0.5)

    def off_square(self, bottom: Block) -> tuple[float, tuple[float, float]] | None:
        """How far the top block is turned on the bottom one, in radians, and which way it's shifted on the desk, in mm. None if he hasn't seen."""
        top = self.perched.get(bottom.number)
        if top is None:
            return None
        (tx, ty), (bx, by) = top.middle(), bottom.middle()
        return math.remainder(top.way - bottom.way, math.pi / 2), (tx - bx, ty - by)

    def square_top(self, bottom: Block) -> bool:
        """The top block sits turned on the bottom one, so his hooks can't go in. Press his lift flat against it, as far as the bottom one's side: that turns it
        square and brings it level there. From the side where it sticks out most, or he'd push it further off."""
        desk = self.desk
        twist, (dx, dy) = self.off_square(bottom)
        half, (mx, my) = block_finder.BLOCK_MM / 2, bottom.middle()
        corner = half * (abs(math.cos(twist)) + abs(math.sin(twist)) - 1)
        out = lambda way: corner - dx * math.cos(way) - dy * math.sin(way)
        ways = sorted((math.remainder(bottom.way + q * math.pi / 2, math.tau) for q in range(4)), key=out, reverse=True)
        desk.say(f"  the top block is turned {math.degrees(twist):+.0f} degrees and {math.hypot(dx, dy):.0f} mm off the middle, so he'll press it square first. It sticks out "
                 + ", ".join(f"{out(w):.0f} mm facing {math.degrees(w):.0f}" for w in ways))
        others = [b for b in desk.blocks if math.dist(b, (mx, my)) > 50]
        for way in ways[:3]:
            if out(way) < 3:
                break
            side = bottom._replace(x=mx - half * math.cos(way), y=my - half * math.sin(way), way=way)
            if not self.stays_on(side, 12) or not any(way_in(*desk.where(), side[:2], way, others, (0,), room) for room in (0.0, BLOCK_ROOM)):
                continue
            self.one_way = way
            try:
                with self.by_monitor(side):
                    block = self.square_up(side, 12)
            finally:
                self.one_way = None
            if block is None:
                if not self.to_hub():
                    return False
                continue
            was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
            self.higher = SHOVE_AT - ON_TOP
            try:
                with self.by_monitor(block):
                    why, gone, block = self.drive_onto(block, 7.0, high=True)
                    desk.say(f"  pressed the top one square, facing {math.degrees(way):.0f} ({why})")
                    desk.driver.travel("back", max(110.0, gone), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            finally:
                self.higher = 0.0
                desk.busy, self.handling = was_busy, was_handling
            self.cli.set_lift_height(CARRY, max_speed=1.5)
            time.sleep(0.4)
            self.settle()
            self.look()
            return why in ("done", "bump")
        desk.say("  no side he can press it from")
        return False

    def way_to(self, block: Block, way: float, press: float, touching: float = BLOCK_ROOM - 3) -> list | None:
        """The route to stand facing this block this way, whichever way its sides face, with room to go right in to it: with TOUCHING he chose ways where the
        monitor then stopped him 12 mm short, five times over (pretend desk)."""
        half, (mx, my) = block_finder.BLOCK_MM / 2, block.middle()
        side = block._replace(x=mx - half * math.cos(way), y=my - half * math.sin(way), way=way)
        others = [b for b in self.desk.blocks if math.dist(b, (mx, my)) > 50]
        if not self.stays_on(side, press + 5) or self.shut_in(side, way):
            return None
        with cozmo_desk.near_monitor(my < -95 and math.sin(way) < -0.5):
            deep = half + NOSE - press
            if not all(fits(mx - deep * math.cos(way) + dx, my - deep * math.sin(way), way, touching, OPEN_WALLS) for dx in (-4, 4)):
                return None
            return next((r for room in (0.0, BLOCK_ROOM) if (r := way_in(*self.desk.where(), side[:2], way, others, (0,), room, touching))), None)

    def reachable(self, block: Block, press: float = PRESS) -> bool:
        """Whether he can stand square to one of its sides, go right in, and turn round again with it up."""
        return any(self.way_to(block, math.remainder(block.way + q * math.pi / 2, math.tau), press) for q in range(4))

    def turn_stack(self, bottom: Block) -> bool:
        """For a loose block too. None of the bottom block's sides faces a way he can stand (beside the monitor it was 21 degrees too far round, p1). Press his flat front against its
        corner from a way he can stand, and it turns to face him. Its top block stays on: his lift is 6 mm behind his front there."""
        desk = self.desk
        (mx, my), half = bottom.middle(), block_finder.BLOCK_MM / 2
        route = None
        for touching in (BLOCK_ROOM + 4, BLOCK_ROOM - 3, TOUCHING):  # with room to spare first: it never ends up turned quite as far as he meant
            for turn in (10, -10, 15, -15, 20, -20, 25, -25, 30, -30, 35, -35):
                for quarter in range(4):
                    way = math.remainder(bottom.way + quarter * math.pi / 2 + math.radians(turn), math.tau)
                    route = route or self.way_to(bottom, way, 14, touching)
                    if route:
                        break
                if route:
                    break
            if route:
                break
        else:
            desk.say("  no way he can stand to turn it")
            return False
        desk.say(f"  no side of it faces a way he can stand, so he'll turn it by {turn:+d} degrees, facing {math.degrees(way):.0f}")
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            with cozmo_desk.near_monitor(my < -95 and math.sin(way) < -0.5):
                for tx, ty, facing in route:
                    if not self.step_to(tx, ty, bottom, facing):
                        return False
                    desk.face(facing)
                self.settle()
                now = next((b for b in self.look() if b.number == bottom.number), bottom)
                (mx, my), (x, y, _) = now.middle(), desk.where()
                desk.face_way(math.atan2(my - y, mx - x) if math.dist((x, y), (mx, my)) > 60 else way, BLOCK_ROOM)
                x, y, heading = desk.where()
                far = (mx - x) * math.cos(heading) + (my - y) * math.sin(heading) - NOSE - half + 8
                if not 0 < far < 160 or not self.stays_on(now, 14, heading):
                    desk.say(f"  that isn't where he can turn it from ({far:.0f} mm)")
                    return False
                self.cli.set_lift_height(SHOVE_AT, max_speed=1.5)
                time.sleep(0.6)
                why, gone = self.drive_in(far, lambda: desk.ok(TOUCHING))
                desk.driver.travel("back", max(100.0, min(gone, 110)), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            desk.say(f"  turned the stack: {why} after {gone:.0f} of {far:.0f} mm")
            self.cli.set_lift_height(CARRY, max_speed=1.5)
            time.sleep(0.4)
            desk.unseen += 1
            self.known = {n: k for n, k in self.known.items() if n not in (self.stacked or ()) and n != bottom.number}
            self.look()
            return why in ("done", "bump")
        finally:
            desk.busy, self.handling = was_busy, was_handling

    one_way = None  # the only side square_up() may go in by, as he'd face
    room_after = False  # while he lines up on a stack: not from a side where he couldn't turn once he has the top one

    def shut_in(self, block: Block, way: float) -> bool:
        """Whether he couldn't turn round with the top block up after backing away from this side of the stack. From the charger's side, under the monitor, he
        needs 10 cm all round and has 5 (4 of 6 pretend runs ended there)."""
        (mx, my), c, s = block.middle(), math.cos(way), math.sin(way)
        far = NOSE + block_finder.BLOCK_MM / 2 + 100
        x, y = mx - far * c, my - far * s
        was, cozmo_desk.body["holding"] = cozmo_desk.body["holding"], True
        try:
            hub = self.desk.hub
            return plan_turn(x, y, way, math.atan2(hub[1] - y, hub[0] - x) if math.dist((x, y), hub) > 30 else way + 1.6, BLOCK_ROOM) is None
        finally:
            cozmo_desk.body["holding"] = was

    def tight(self, block: Block) -> Block | None:
        """The side to hook his stack by, if the monitor would stop him pushing in far enough to take the top one off. 3 of 6 pretend tries at it, where it
        stood after a21, ended 12 mm short."""
        half, (mx, my) = block_finder.BLOCK_MM / 2, block.middle()
        if my > -80:
            return None
        way = next(w for q in range(4) if math.sin(w := block.way + q * math.pi / 2) <= -0.7)
        c, s = math.cos(way), math.sin(way)
        x, y = mx - (half + NOSE - UNSTACK_PRESS) * c, my - (half + NOSE - UNSTACK_PRESS) * s
        with cozmo_desk.near_monitor():
            clear = all(fits(x + dx, y, way, BLOCK_ROOM - 4, OPEN_WALLS) for dx in (-7, 0, 7))
        return None if clear else block._replace(x=mx - half * c, y=my - half * s, way=way)

    def pull_far(self, block: Block, press: float) -> float:
        """How far to pull this block in from the edge, so that he may then press against it this hard: no further than that needs."""
        was, self.desk.slipped = self.desk.slipped, False  # he looks at the logo afterwards
        try:
            c, s = math.cos(block.way), math.sin(block.way)
            need = next((d for d in range(0, PULL_MM, 5) if self.stays_on(block._replace(x=block.x - d * c, y=block.y - d * s), press)), PULL_MM)
        finally:
            self.desk.slipped = was
        return min(PULL_MM, max(40, need + 25))  # it comes about 10 mm less than he drives, and his place may be a little out

    def side_to_pull(self, block: Block, press: float) -> tuple[Block, float]:
        """Which side to hook his stack by, and how far to pull, so that he may then press against it: the shortest pull that will do.

        Near the right edge he pulled it towards his charger, twice, as that was the side he saw, and it was still by the edge (a8)."""
        desk, half, turns = self.desk, block_finder.BLOCK_MM / 2, (0, 1, -1, 2)
        (mx, my), here = block.middle(), desk.where()
        others = [b for b in desk.blocks if math.dist(b, (mx, my)) > 50]
        was, desk.slipped = desk.slipped, False  # he looks at the logo afterwards
        found = []
        try:
            for turn in turns:
                way = block.way + turn * math.pi / 2
                c, s = math.cos(way), math.sin(way)
                side = block._replace(x=mx - half * c, y=my - half * s, way=way)
                if not self.stays_on(side, 15) and not self.safe_to_hook(side):
                    continue

                def will_do(d: float) -> bool:
                    """Whether he could stand square to some side of it and press, once it has come this far."""
                    for k in turns:
                        a = block.way + k * math.pi / 2
                        ax, ay = mx - d * c - half * math.cos(a), my - d * s - half * math.sin(a)
                        if self.stays_on(block._replace(x=ax, y=ay, way=a), press, a) and fits(
                                ax - NOSE * math.cos(a), ay - NOSE * math.sin(a), a, BLOCK_ROOM - 4, OPEN_WALLS) and any(
                                fits(ax - far * math.cos(a), ay - far * math.sin(a), a, BLOCK_ROOM, OPEN_WALLS)
                                and cozmo_desk.back_room(ax - far * math.cos(a), ay - far * math.sin(a), a) >= 0 for far in (105, 122, 140)):
                            return True
                    return False

                need = next((d for d in range(0, PULL_MM, 5) if will_do(d)), None)
                if need is None:
                    continue
                pull = min(PULL_MM, max(40, need + 25))
                back = half + NOSE + pull  # where he ends up, from where its middle is now
                if fits(mx - back * c, my - back * s, way, 0.0, OPEN_WALLS) and any(
                        way_in(*here, side[:2], way, others, (0,), room, TOUCHING) for room in (0.0, BLOCK_ROOM)):
                    found.append((pull + (40 if turn else 0), side, pull))
        finally:
            desk.slipped = was
        if not found:
            return block, self.pull_far(block, press)
        _, side, pull = min(found, key=lambda f: f[0])
        if side.way != block.way:
            desk.say(f"  he'll pull it from the side facing {math.degrees(math.remainder(side.way, math.tau)):.0f}, as that gets it away from the edge")
        return side, pull

    def squeezed(self, block: Block) -> bool:
        if block.y > -20:
            return False
        room = lambda: any(cozmo_desk.fits(block.x - far * math.cos(block.way), block.y - far * math.sin(block.way), block.way, BLOCK_ROOM, OPEN_WALLS) for far in (105, 122, 140))
        if room():
            return False
        with cozmo_desk.near_monitor():
            return room()

    def unstack(self) -> bool:
        desk = self.desk
        if self.holding and self.still_holding() and not self.do_put_down():
            return False
        if not self.stacked:
            self.look()
        if not self.stacked:
            self.spot_stack()
        if not self.stacked:
            self.tell("There's nothing stacked that I know of.", "Confusion")
            return False
        self.sure_of_place()
        self.shifts.clear()
        self.leads.clear()
        pulled, straight_back, squared, turned = 0, False, 0, 0
        for attempt in range(7):
            self.settle()
            if (desk.slipped or attempt) and not straight_back:
                self.sure_of_place()
            if not self.stacked:
                desk.say("  unstack: the stack has gone")
                return False
            top, bottom = self.stacked
            found = self.find(self.others(bottom))
            if found is None or not self.stacked:
                return False
            on = self.tops.get(bottom)
            if on and not any(n is not None for n in on):
                desk.say(f"  unstack: there's nothing on block {bottom}")
                self.stacked, self.apart = None, True
                self.share()
                return False
            mx, my = found.middle()
            if pulled < 2 and not self.stays_on(found, UNSTACK_PRESS + 30):  # by the edge, where reaching for the top one would push it off
                pulled += 1
                if self.pull_in(*self.side_to_pull(found, UNSTACK_PRESS + 30)):
                    continue
            crooked = self.off_square(found)
            if turned < 3 and not self.reachable(found, UNSTACK_PRESS):
                turned += 1
                if self.turn_stack(found):
                    continue
            if crooked and squared < 2 and abs(crooked[0]) > math.radians(11):
                squared += 1
                if self.square_top(found):
                    continue
            tight = None if pulled else self.tight(found)
            if tight:  # beside the monitor, where he can't push in far enough
                pulled += 1
                desk.say("  the monitor is in the way of getting right in to it, so he'll pull it out from there first")
                with cozmo_desk.near_monitor():
                    out = self.pull_in(tight, 65)
                if out:
                    continue
            self.room_after = attempt < 3
            try:
                with self.by_monitor(found):
                    block = self.square_up(found, UNSTACK_PRESS)
            finally:
                self.room_after = False
            if block is None:
                if self.straighten(bottom) or self.to_hub():
                    continue
                break
            if not self.shifts:  # he hasn't once seen the top block, only remembered it. Look properly, as grabbing at air then looked like success (r145)
                near = math.dist(desk.where()[:2], block[:2])
                if near < TOP_VIEW:  # from closer its symbol is cut off, and he said there was nothing there (r151)
                    desk.say(f"  too close to see what's on block {bottom}, so he's backing off for a look")
                    desk.driver.travel("back", TOP_VIEW - near, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                    time.sleep(0.4)
                fresh, _ = self.look_now(8)
                if not self.shifts and len(self.tops.get(bottom, [])) < 2:  # one bad look isn't a reason to give up
                    fresh, _ = self.look_now(8)
                on = self.tops.get(bottom, [])
                if not self.shifts and not any(n is not None for n in on):
                    if len(on) < 2:  # not seeing it from a bad spot isn't proof that it has gone
                        desk.say(f"  unstack: he couldn't get a good look at what's on block {bottom}, so he's not reaching for it")
                        self.tell("I can't see the top one properly from here.", "Confusion")
                        return False
                    desk.say(f"  unstack: he can't see anything on block {bottom}, so he's not reaching for it")
                    self.stacked = None
                    self.known = {n: k for n, k in self.known.items() if n != top}
                    self.share()
                    self.tell("There's nothing on top of that one.", "Confusion")
                    return False
                if near < TOP_VIEW:
                    with self.by_monitor(found):
                        block = self.square_up(next((b for b in fresh if b.number == bottom), block), UNSTACK_PRESS)
                    if block is None:
                        if self.straighten(bottom) or self.to_hub():
                            continue
                        break
            if len(self.leads) >= 5 and float(np.median(self.leads)) <= TOO_FAR_BACK:
                desk.say(f"  unstack: the top block has slid {-float(np.median(self.leads)):.0f} mm back, out of his reach, so he's leaving it")
                self.noise("sleepy")
                self.tell("The top one has slid back too far for me. Could you straighten it up?", "Sadness")
                self.settle()
                return False
            # The owner saw that he starts a bit low and shoves the stack back. His log agrees: with his lift over 76.5 mm he got it 26 times
            # of 34, and under that 4 of 16. So he starts at 79 and never tries under TOP_LEAST.
            self.higher = learner.choose("unstack height", (3.0, 4.0, 2.0)) if not attempt else (3.0, 4.0, 3.0, 2.0, 4.0, 3.0, 4.0)[attempt]
            tried, began = self.higher, time.monotonic()
            with self.by_monitor(block):
                result = self.take_top(block, top)
            self.higher = 0.0
            if result in ("held", "missed", "crooked", "fell"):  # the others never got as far as lifting
                learner.note("unstack height", result == "held", tried, time.monotonic() - began, press=self.pressed_by, how=result)
            desk.say(f"  unstack: {result}, try {attempt + 1}")
            self.ease_in()
            if result == "held":
                self.noise("happy")
                self.tell("Got the top one.", "Excitement")
                self.settle()
                return True
            if result == "crooked":  # put it down flat, away from the other one, and take it again
                return self.do_put_down() and self.do_pick_up(top)
            if result == "fell":
                break
            # After a plain miss he has backed off and is looking at it, so he goes straight in again, once. Going by the hub took 50 s
            # (r119, r120). Not near an edge: his place on the map has had longer to drift.
            straight_back = result == "missed" and not attempt and self.stays_on(block, UNSTACK_PRESS + 30)
            if result.startswith("short") and "in line" not in result:
                self.straighten(bottom)
        self.noise("sleepy")
        self.tell("I couldn't get the top one off.", "Sadness")
        self.settle()
        return False

    def pull_in(self, block: Block, far: float = PULL_MM) -> bool:
        """Hook a block (or his stack, by the bottom one) that is near the edge, and back away with it, just off the desk.

        Up against it his lift may reach over the 20 mm the fence keeps free. His wheels stay well inside.
        """
        desk = self.desk
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            for go in range(3):
                x, y, heading = desk.where()
                others = [b for b in desk.blocks if math.dist(b, block.middle()) > 50]
                route = next((r for room in (0.0, BLOCK_ROOM) if (r := way_in(x, y, heading, block[:2], block.way, others, (0,), room, TOUCHING))), None)
                desk.say(f"  pulling block {block.number} in: {math.hypot(block.x - x, block.y - y):.0f} mm off, it faces "
                         f"{math.degrees(math.remainder(block.way, math.tau)):.0f}, " + (f"by way of {[(round(a), round(b)) for a, b, _ in route]}" if route else "no way there"))
                if route is None:
                    return False
                for tx, ty, way in route:
                    if not self.step_to(tx, ty, block, way):
                        return False
                    desk.face(way)
                fresh = self.again(block)
                if fresh is None:
                    return False
                block = fresh
                x, y, heading = desk.where()
                off = (y - block.y) * math.cos(block.way) - (x - block.x) * math.sin(block.way)
                if abs(off) < 25 and abs(math.remainder(block.way - heading, math.tau)) < math.radians(15):
                    break
            if not self.stays_on(block, 15) and not self.safe_to_hook(block):
                desk.say(f"  block {block.number} is too near the edge, so he's leaving it alone")
                self.tell(f"Block {block.number} is too close to the edge for me. Could you move it in a bit?", "Sadness")
                return False
            self.settle()
            why, gone, block = self.drive_onto(block, 9, margin=TOUCHING, hook=True)
            if why not in ("done", "bump"):
                desk.say(f"  couldn't reach it to pull it in ({why})")
                desk.driver.travel("back", max(0.0, gone), lambda: desk.ok(TOUCHING - 6), speed=SPEED)
                return False
            self.towed = True
            self.cli.set_lift_height(TOW, accel=3.0, max_speed=0.7)
            time.sleep(1.2)
            out = heading < 0 and math.sin(heading) < -0.5 and block.y < -60  # straight away from the monitor, so it can't be too near
            why, gone = desk.driver.travel("back", far, lambda: desk.ok(TOUCHING - 6 if out or desk.where()[0] > cozmo_desk.FRONT_EDGE - 139 else BLOCK_ROOM), speed=SPEED)
            self.cli.set_lift_height(32.0, max_speed=0.7)
            time.sleep(1.0)
            desk.driver.travel("back", 60, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            desk.unseen += 1
            self.known = {n: k for n, k in self.known.items() if n != block.number and not (self.stacked and n in self.stacked)}
            self.look()
            now = self.known.get(block.number)
            if now is None and gone > 25:  # it came along and is too close to read, with no room to back off further (r180)
                self.ease_in()
                if self.to_hub():
                    self.sure_of_place()
                    self.find(self.others(block.number))
                    now = self.known.get(block.number)
            moved = math.dist(now[0].middle(), block.middle()) if now else 0.0
            desk.say(f"  pulled {gone:.0f} mm: block {block.number} " + (f"has moved {moved:.0f} mm" if now else "is out of sight"))
            self.ease_in()
            return bool(now) and moved > 25
        finally:
            desk.busy, self.handling = was_busy, was_handling

    def straighten(self, number: int) -> bool:
        """Push gently against a block (or his stack) he can't get square to, so that its side turns flat against him.
        Then the way he can get at it is the way it faces (r40: the monitor was where he needed to stand)."""
        desk = self.desk
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            block = next((b for b in self.look() if b.number == number), None)
            if block is None:
                return False
            x, y, _ = desk.where()
            mx, my = block.middle()
            if math.dist((x, y), (mx, my)) > 230 or not desk.face_way(math.atan2(my - y, mx - x), BLOCK_ROOM):
                return False
            self.settle()
            x, y, heading = desk.where()
            gap = math.dist((x, y), block[:2]) - NOSE
            c, s = math.cos(heading), math.sin(heading)
            front = NOSE + block_finder.BLOCK_MM + 12
            others = [b for b in desk.blocks if math.dist(b, (mx, my)) > 50]
            for push in (30, 22, 15):
                fx, fy = x + (gap + push) * c, y + (gap + push) * s
                if (self.stays_on(block, push + 10, heading) and fits(fx, fy, heading, BLOCK_ROOM - 4, OPEN_WALLS) and all(
                        in_fence(fx + front * c - side * s, fy + front * s + side * c, OPEN_WALLS) for side in (-32, 0, 32))
                        and all(math.dist(b, (mx + push * c, my + push * s)) > 65 for b in others)):
                    break
            else:
                desk.say("  no room to push it straight")
                return False
            why, gone = self.drive_in(gap + push, lambda: desk.ok(BLOCK_ROOM - 4))
            desk.driver.travel("back", max(60, min(gone, 110)), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            desk.unseen += 1
            desk.say(f"  pushed block {number} straight: {why} after {gone:.0f} mm, {push} of it pushing")
            self.known = {n: k for n, k in self.known.items() if n != number}  # it has moved, so go by a fresh look
            self.look()
            return why in ("done", "bump")
        finally:
            desk.busy, self.handling = was_busy, was_handling

    def push_straight(self, number: int) -> bool:
        """straighten() for a loose block, sure of his place before and after: having slipped, he needs 6 cm more desk beyond it before he may push, and
        pushing makes him slip. Without the second look he stood square to it and still wouldn't go in."""
        held = self.holding
        if number in self.known:
            at = self.known[number][0]
            if math.cos(at.way) < -0.5 and at.x < 190 and abs(at.middle()[1]) < 90:  # it hid the logo from him, and he was lost
                self.desk.say("  he won't push it towards his charger")
                return False
        if self.desk.slipped:
            self.sure_of_place()
            if self.holding != held or self.find(self.others(number)) is None:
                return False
        if not self.straighten(number):
            return False
        self.sure_of_place()
        return self.holding == held

    def swing_out(self, block: Block, far: float) -> bool:
        """Back away from a stack beside the monitor with the top block up: clear of the stack, then swing his tail away from the monitor, and back again.
        Straight back took him in beside it, and with a block up he couldn't turn there (pretend desk 9, 3 of 3)."""
        desk = self.desk
        x, y, heading = desk.where()
        if x < 200 or x - far * math.cos(heading) > 260 or y - far * math.sin(heading) > -45:
            return False
        with cozmo_desk.near_monitor():
            desk.driver.travel("back", 62, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            cozmo_desk.body["holding"] = True  # he turns about another point with a block up. take_top() finds out next whether he has it
            for turn in (30, 25, 20, 15, 10):
                if desk.face_way(heading - math.radians(turn), LAST_ROOM + 2):
                    desk.say(f"  swinging his tail out from beside the monitor by {turn} degrees")
                    break
            desk.driver.travel("back", far - 62, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
        x, y, _ = desk.where()
        mx, my = block.middle()
        desk.face_way(math.atan2(my - y, mx - x), BLOCK_ROOM)  # to see what he left standing
        return True

    def take_top(self, block: Block, top: int) -> str:
        """He is square on to the bottom block. Returns held, missed, short or fell."""
        desk = self.desk
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            empty = self.view_up()
            self.settle()
            self.lean = max(-14.0, min(14.0, -float(np.median(list(self.shifts)[-5:])))) if self.shifts else 0.0
            desk.say(f"  the top block stands {-self.lean:+.0f} mm to his right of the bottom one, from {len(self.shifts)} pictures")
            lead = float(np.median(self.leads)) if len(self.leads) >= 2 else USUAL_LEAD
            press = max(8.0, min(20.0, UNSTACK_PRESS + USUAL_LEAD - lead))
            self.pressed_by = round(press)
            desk.say(f"  and {lead:+.0f} mm nearer to him, from {len(self.leads)} pictures, so he goes {press:.0f} mm past touching the bottom one")
            try:
                why, gone, block = self.drive_onto(block, press, high=True)
            finally:
                self.lean = 0.0
            if why not in ("done", "bump"):
                desk.driver.travel("back", gone, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                self.settle()
                return f"short ({why})"
            self.snap("pressed")
            tried = ON_TOP + self.higher
            for other in (3.0, -1.5):  # his hooks are against the top block, not in it, so try a little higher, then between the two
                if self.right_in() is not False or not self.stays_on(block, press + 4):
                    break
                _, back = desk.driver.travel("back", 8, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                tried = max(TOP_LEAST, ON_TOP + self.higher + other)
                self.cli.set_lift_height(tried, max_speed=1.5)
                time.sleep(0.4)
                _, on = desk.driver.travel("forward", back + 2, lambda: desk.ok(LAST_ROOM - 10), speed=SPEED)
                gone += on - back
                desk.say(f"  not right in, so he slid in again with his lift {other:+.0f} mm")
                self.snap("again")
            tip = lambda: math.degrees(self.cli.pose_pitch.radians - desk.driver.rest_pitch)
            told = f"{tried:.0f} told, {45 + 66 * math.sin(self.cli.lift_position.height.mm):.1f} up, tipped {tip():+.1f}"
            self.cli.set_lift_height(CARRY, accel=4.0, max_speed=1.0)
            time.sleep(1.8)
            desk.say(f"  his lift: {told}, then tipped {tip():+.1f} once raised ({why})")
            self.snap("raised")
            swung = self.swing_out(block, max(145, gone))
            if not swung:
                desk.driver.travel("back", max(145, gone), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)  # far enough to see the whole stack: from 9 cm he couldn't tell, and took his first real one for a miss (r97)
            cozmo_desk.body["holding"] = True  # not before: see lift_it()
            desk.unseen += 1
            time.sleep(0.3)
            self.shifts.clear()  # he may have pushed it
            self.leads.clear()
            seen, _ = self.look_now()
            if not self.tops.get(block.number):  # couldn't read the bottom one, so look again before deciding
                time.sleep(0.3)
                seen, _ = self.look_now(8)
            full = self.view_up()
            like = None if empty is None or full is None else alike(empty, full)
            desk.say(f"  after lifting: sees {[b.number for b in seen]}, view up {'unknown' if like is None else format(like, '.2f')} the same")
            under = next((b for b in seen if b.number == block.number), block)
            tops = self.tops.get(block.number, [])  # the stack itself is the proof: looking up fooled him (r44)
            still = sum(t is not None for t in tops) * 2 >= max(1, len(tops)) if tops else None
            desk.say(f"  on block {block.number} now: {tops or 'cannot tell'}")
            if not tops and not any(b.number == block.number for b in seen):
                # He is square to the bottom one and can't see it, so something hangs in front: the top one, on one hook. Letting go of it
                # there, sure it was still on the stack, is how he came to back into it and tip up (r123).
                desk.say("  he can't see past his lift, so he has it, hanging crooked")
                self.stacked = None
                self.known = {n: k for n, k in self.known.items() if n != top}
                self.note(under)
                self.holding, self.held_view, self.held_front = top, full, self.front_view()
                self.marks.pop(top, None)  # he's moving that one himself
                self.share()
                return "crooked"
            if any(b.number == top for b in seen):  # knocked off on to the desk
                self.stacked = None
                self.let_go()
                self.known = {n: k for n, k in self.known.items() if n not in (top, block.number)}
                for b in seen:
                    self.note(b)
                self.share()
                return "fell"
            if still or still is None:  # better to try again than to carry nothing about
                self.let_go()
                self.note(under)
                self.note(under._replace(number=top))
                self.share()
                return "missed"
            self.stacked = None
            self.known = {n: k for n, k in self.known.items() if n != top}
            self.note(under)
            self.holding, self.held_view, self.held_front = top, full, self.front_view()
            self.marks.pop(top, None)  # he's moving that one himself
            self.share()
            return "held"
        finally:
            desk.busy, self.handling = was_busy, was_handling

    def awkward(self, number: int) -> float:
        """How hard a block looks to get at: how close it is to other blocks and the sides of his fence."""
        if number not in self.known:
            return 500.0
        x, y = self.known[number][0].middle()
        beside = min((math.dist((x, y), b.middle()) for n, (b, _) in self.known.items() if n != number), default=300.0)
        walls = min(path_distance(*a, *b, x, y) for a, b in zip(OPEN_WALLS, OPEN_WALLS[1:] + OPEN_WALLS[:1]))
        # Block 2 hung crooked on his lift three times out of three, so it's better underneath.
        return max(0.0, 150 - beside) + max(0.0, 90 - walls) * 0.5 + (120 if number == 2 else 0)

    def do_bring_in(self, block: int | None = None) -> bool:
        """Carry a block out to open space, where he can get at it from any side."""
        self.fussy = False  # it's a short trip and he puts it down flat, so hanging crooked doesn't matter
        try:
            if not self.do_pick_up(block):
                return False
        finally:
            self.fussy = True
        x, y, _ = self.desk.where()
        others = [b.middle() for b, _ in self.known.values()]
        far = max(p[0] for p in OPEN_WALLS)
        spots = [s for s in ((far - 85, -30), (far - 85, 10), (far - 85, -70)) if all(math.dist(s, b) > 110 for b in others)]
        self.go_near(*min(spots or [(far - 85, -30)], key=lambda s: math.dist(s, (x, y))))
        self.put_aside()  # not in front of his charger
        return not self.holding

    def let_go(self) -> None:
        self.holding = self.held_view = None
        cozmo_desk.body["holding"] = False
        self.settle()

    def way_to_put(self, aside: bool = False) -> float | None:
        """The nearest way to face where a block can go down inside the fence, with room to back off, and if possible
        not in front of the charger. With aside, only somewhere that isn't."""
        x0, y0, heading = self.desk.where()
        best, least = None, math.inf
        for step in range(-12, 13):
            way = heading + step * math.pi / 12
            x, y = cozmo_desk.after_turn(x0, y0, heading, way)  # the turn itself moves him. Without this he turned, and it was no longer safe there
            c, s = math.cos(way), math.sin(way)
            front = NOSE + block_finder.BLOCK_MM + 8
            bx, by = x + (NOSE + 22) * c, y + (NOSE + 22) * s
            if (all(in_fence(x + front * c - side * s, y + front * s + side * c, OPEN_WALLS) for side in (-28, 0, 28))
                    and all(fits(x - far * c, y - far * s, way, 0, OPEN_WALLS) for far in (0, 40, 80))
                    and all(math.dist((bx, by), b) > 75 and math.dist((x - 40 * c, y - 40 * s), b) > 75 and math.dist((x - 80 * c, y - 80 * s), b) > 75
                            for b in self.desk.blocks)
                    and plan_turn(x0, y0, heading, way, 0) is not None):
                in_front = abs(by) < 85 and bx < 230
                by_drop = bx > max(p[0] for p in OPEN_WALLS) - FROM_DROP or by > max(p[1] for p in OPEN_WALLS) - FROM_DROP
                if aside and (in_front or by_drop or not self.handy(bx, by, way)):
                    continue
                goal = self.leave_open  # the block he wants to pull in next, so not in the way of that (r125)
                if aside and goal and not any(way_in(*self.desk.hub, math.atan2(goal.y - self.desk.hub[1], goal.x - self.desk.hub[0]), goal[:2], goal.way, [(bx, by)], self.open_sides, room, TOUCHING,
                                                     None if self.open_sides == (0,) else lambda a: self.stays_on(goal, PRESS + 5, a))
                                              for room in (0.0, BLOCK_ROOM)):
                    continue
                cost = abs(step) + (30 if in_front else 0) + (15 if by_drop else 0)
                if cost < least and not self.way_home(x - 75 * c, y - 75 * s, way, (bx, by)):
                    cost += 60  # it would shut him in
                    if aside:
                        continue
                if cost < least:
                    best, least = way, cost
        return best

    def handy(self, bx: float, by: float, way: float) -> bool:
        """Whether he could easily pick up a block standing here: a side he may push against, with room to stand back from it.
        By the right edge he can't back off far enough to see it, and lost it 3 times out of 4 (r105, r106)."""
        front, right = max(x for x, _ in OPEN_WALLS), max(y for _, y in OPEN_WALLS)
        push = PRESS + 5 + block_finder.BLOCK_MM / 2 + KEEP_ON - 20 + SLIP
        for quarter in range(4):
            c, s = math.cos(way + quarter * math.pi / 2), math.sin(way + quarter * math.pi / 2)
            tx, ty = bx - (block_finder.BLOCK_MM / 2 + 122) * c, by - (block_finder.BLOCK_MM / 2 + 122) * s
            if (bx + push * c < front and by + push * s < right and fits(tx, ty, math.atan2(s, c), 0, OPEN_WALLS)
                    and cozmo_desk.back_room(tx, ty, math.atan2(s, c)) >= 0
                    and all(math.dist((tx, ty), b) > 85 for b in self.desk.blocks if math.dist(b, (bx, by)) > 50)):
                return True
        return False

    def clear_behind(self, far: float, but: int | None = None) -> bool:
        """Whether he can back up this far without meeting a block he knows of (r83: he shoved one 10 cm)."""
        x, y, heading = self.desk.where()
        c, s = math.cos(heading), math.sin(heading)
        return all(math.dist((x - d * c, y - d * s), b.middle()) > 75 for d in (far / 2, far)
                   for n, (b, _) in self.known.items() if n != but)

    def way_home(self, x: float, y: float, heading: float, block: tuple[float, float]) -> bool:
        """Whether he could still get to the middle from here with one more block standing there."""
        return self.desk.open_way(x, y, heading, *self.desk.hub, [*self.desk.blocks, block])

    def do_put_down(self, aside: bool = False) -> bool:
        """Set the block down where he is, if that spot is inside the fence, back away and check where it is."""
        desk = self.desk
        if not self.holding:
            self.tell("I'm not holding anything.", "Confusion")
            return False
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            way = self.way_to_put(aside=True) if aside else None  # or he'd turn the least, wherever that put it
            if way is None and aside and self.leave_open:  # in the way of the next one is still better than in front of the charger (r156)
                keep, self.leave_open = self.leave_open, None
                way, self.leave_open = self.way_to_put(aside=True), keep
            way = self.way_to_put() if way is None else way
            if way is None and self.to_hub():
                way = self.way_to_put()
            if way is not None:
                desk.face_way(way)
            if not self.block_safe():
                self.settle()
                self.tell("There's no room to put it down here.", "Annoyance")
                return False
            self.lower_here()
        finally:
            desk.busy, self.handling = was_busy, was_handling
        return True

    def lower_here(self, back: float = 75) -> None:
        """Set down what he holds right where he is, and back off for a look at it."""
        desk, number = self.desk, self.holding
        self.cli.set_lift_height(32.0, max_speed=1.5)
        time.sleep(1.8)
        x, y, heading = desk.where()
        self.note(Block(x + NOSE * math.cos(heading), y + NOSE * math.sin(heading), heading, number))
        self.let_go()
        back = next((far for far in (back, 75, 60, 45, 30) if self.clear_behind(far, number)), 30)
        desk.driver.travel("back", back, desk.staying_in(), speed=BACK_OFF)
        time.sleep(0.3)
        desk.unseen += 1
        self.look()
        self.settle()
        desk.say(f"  put block {number} down" + ("" if number in self.known else ", but he can't see it"))

    def do_roll_block(self, block: int | None = None) -> bool:
        """Tip a block over towards him, reaching further over it each time it doesn't work."""
        for reach, dip in ROLLS:
            rolled = self.roll_once(block, reach, dip)
            if rolled is None:  # couldn't get to it, and he has said so
                return False
            if rolled:
                self.noise("happy")
                self.tell("Flipped it.", "Excitement")
                self.proud()
                return True
            self.fed_up()
        self.tell("I had a go, but I can't tell if it flipped. You tell me.", "Confusion")
        return False

    def square_to_loose(self, wanted: int | None, reach: float) -> Block | None:
        """Get square to a block that isn't in his stack, to put his lift over it. None if he can't, and he has said so."""
        if self.holding:
            self.put_aside()
        self.sure_of_place()
        for attempt in range(2):
            found = self.find(self.others(wanted))
            if found is None:
                return None
            if self.stacked and found.number in self.stacked:
                self.tell("They're stacked. Take the top one off for me first.")
                return None
            block = self.square_up(found, reach)
            if block:
                return block
            if attempt or not self.to_hub():
                break
        self.tell("I can see it, but I can't get square to it. Could you turn it, or move it nearer the middle?", "Sadness")
        return None

    def leaning(self) -> float:
        """Degrees he leans to one side, from the pull of gravity. Only right while he is still."""
        pull = self.cli.accel
        return math.degrees(math.atan2(pull.y, math.hypot(pull.x, pull.z))) if pull and (pull.x or pull.z) else 0.0

    def do_chin_ups(self, block: int | None = None) -> bool:
        """Hooks on the top of a block, press down, and his whole front comes up. Then down again, and so on, his wheels still throughout.

        He goes by the tilt he feels, not by a set height. Lets go if he is going over, leans over sideways or loses his grip.
        A new height only with clear desk behind him, and by himself only while the owner is about: on his back he can't get up again."""
        desk, began = self.desk, time.monotonic()
        block = self.square_to_loose(block, ROLLS[0][0])
        if block is None:
            return False
        past = [r for r in cozmo_learn.read(learner.path) if r["name"] == "chin up"]
        goal, clean = chin_goal(past), sum(r["worked"] for r in past)
        record = max((r.get("highest", 0.0) for r in past if r["worked"]), default=0.0)
        reps = min(CHIN_REPS[1], CHIN_REPS[0] + clean // 2)
        was_busy, was_handling, was_tilt, desk.busy, self.handling = desk.busy, self.handling, desk.driver.max_tilt, True, True
        done, highest, over, lowest, heights = 0, 0.0, "", CARRY, []
        try:
            self.face("Excitement")
            self.cli.set_head_angle(0.0, max_speed=3.0)
            self.cli.set_lift_height(CARRY, max_speed=4.0)
            time.sleep(0.8)
            why, gone, block = self.drive_onto(block, ROLLS[0][0])
            if why not in ("done", "bump"):
                desk.say(f"  chin-ups: couldn't get over the block ({why})")
                return False
            c, s = math.cos(desk.heading), math.sin(desk.heading)
            if goal > CHIN_SURE and (cozmo_desk.back_room(desk.x, desk.y, desk.heading) < CHIN_LANDING - cozmo_desk.BEHIND_MM
                                     or not fits(desk.x - CHIN_LANDING * c, desk.y - CHIN_LANDING * s, desk.heading, 0.0, OPEN_WALLS)):
                desk.say(f"  chin-ups: too little desk behind him to land on, so {CHIN_SURE:.0f} degrees, not {goal:.0f}")
                goal = CHIN_SURE
            if self.own_idea and goal > record - 1 and not listen.jarvis_home.ready().here:
                goal = max(CHIN_UP[0], record - 1)  # nobody to stand him up again
            desk.driver.may_rear, desk.driver.max_tilt = True, math.radians(goal + CHIN_OVER + 8)
            level = self.cli.pose_pitch.radians
            tipped = lambda: abs(math.degrees(self.cli.pose_pitch.radians - level))
            height, lean = CARRY, self.leaning()
            while height > block_finder.BLOCK_MM + HOOKS_LOW - 12 and tipped() < REARING:  # feel for the top of it
                height -= 2
                self.cli.set_lift_height(height, max_speed=2.0)
                time.sleep(0.15)
            felt = top = height

            def down() -> bool:
                """Ease his lift up until he stands level again. 3 mm was enough on the pretend desk and not on him (a9): his hooks stick a little."""
                nonlocal top
                rise = felt + 3
                while rise <= CARRY:
                    self.cli.set_lift_height(rise, max_speed=2.0)
                    end = time.monotonic() + 0.4
                    while time.monotonic() < end and tipped() > 1.5:
                        time.sleep(0.03)
                    if tipped() <= 1.5:
                        top = rise
                        return True
                    rise += 2
                top = CARRY
                return tipped() <= REARING

            if tipped() < REARING:
                over = "never felt the block"
            while not over and done < reps:
                if not down():
                    over = f"didn't come down level ({tipped():.1f} degrees)"
                    break
                time.sleep(0.25)
                height, best = top, 0.0
                aim = goal * (0.7 + 0.3 * done / max(1, reps - 1))  # each a little higher than the last
                while height > felt - CHIN_DOWN and best < aim:  # and up
                    height -= 1.5 if best < aim - 4 else 0.7  # gently near the top: at full speed he went 2 to 3 degrees past it (a10, a11)
                    self.cli.set_lift_height(height, max_speed=2.0)
                    time.sleep(0.07)
                    best = max(best, tipped())
                    if best > aim + CHIN_OVER:  # still coming up by himself
                        over = f"went {best:.0f} degrees"
                        break
                highest, lowest = max(highest, best), min(lowest, height)
                heights.append(f"{best:.0f}")
                if not over and best < 0.75 * aim:
                    over = f"only came up {best:.0f} degrees"
                if over:
                    break
                done += 1
                self.screen.show(str(done), 2.0, f"{best:.0f} degrees")
                time.sleep(0.35)
                if self.attention.heard:
                    over = "called"
                elif abs(self.leaning() - lean) > 7:  # one hook has slid off
                    over = "leaned over sideways"
            self.cli.set_lift_height(CARRY, max_speed=2.0)
            time.sleep(1.0)
            desk.say(f"  chin-ups: {done} of {reps}, up to {highest:.0f} degrees (aiming for {goal:.0f}), one by one {' '.join(heights)}, hooks at {felt:.0f} mm, level again at {top:.0f}, pressed to {lowest:.0f}" + (f", then he {over}" if over else ""))
            if tipped() > REARING:
                fell = tipped() > 30
                learner.note("chin up", False, goal, time.monotonic() - began, reps=done, of=reps, highest=round(highest, 1), over=over, tipped=fell)
                raise StopRun("he tipped over doing chin-ups" if fell else "he is still tipped up after a chin-up")
            desk.driver.fatal = None if (desk.driver.fatal or "").startswith("he is tilted") else desk.driver.fatal
            desk.driver.may_rear, desk.driver.max_tilt = False, was_tilt
            desk.driver.travel("back", max(60, gone), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)  # his lift stays up till he's clear of it
            time.sleep(0.3)
            desk.unseen += 1
            if over != "called":
                learner.note("chin up", done == reps, goal, time.monotonic() - began, reps=done, of=reps, highest=round(highest, 1), over=over)
            self.settle()
            self.look()
        finally:
            desk.busy, self.handling = was_busy, was_handling
            desk.driver.may_rear, desk.driver.max_tilt = False, was_tilt
        self.settle()
        if done:
            self.tell(f"{done} chin-up{'s' if done > 1 else ''}, {highest:.0f} degrees." + (" That's my best so far." if done == reps and round(highest) > round(record) > 0 else ""))
        return done == reps

    def do_lift_pair(self) -> bool:
        """Up to three goes at reaching the stack: beside the monitor he came in 16 degrees crooked and had no room to back off (a17)."""
        for go in range(3):
            done = self.lift_pair()
            if done is not None:
                return done
            self.desk.say(f"  lift both: go {go + 1} came in crooked, so he's lining up afresh")
            if not self.to_hub():
                break
        self.tell("I can't get in straight enough to lift both.", "Sadness")
        return False

    def lift_pair(self) -> bool | None:
        """None: he never got to it, so another go is worth it.

        Hook his stack by the bottom block, raise both a little at a time, and set them down again. His wheels are still while they're up.

        A try-out for three high (the owner). With his lift right up a block's underside is only 60 mm off the desk, and two blocks are 88 mm,
        so he can't put a third on top. Two together on to one needs only 44. What isn't known is whether two tip him on to his nose."""
        desk = self.desk
        if not self.stacked:
            self.spot_stack()
        if self.holding or not self.stacked:
            self.tell("I need two blocks stacked for that.", "Confusion")
            return False
        top, bottom = self.stacked
        self.sure_of_place()
        block, pulled = None, 0
        for attempt in range(5):
            found = self.find(self.others(bottom))
            if found is None:
                return False
            with self.by_monitor(found):
                block = self.square_up(found, PRESS + 18)
            if block:
                break
            if pulled < 2:  # by an edge, so he drags them in first
                pulled += 1
                if self.pull_in(*self.side_to_pull(found, PRESS + 30)):
                    self.sure_of_place()
                    continue
            if not self.to_hub():
                break
        if block is None:
            self.tell("I can't get square to the stack.", "Sadness")
            return False
        if not self.stays_on(block, PRESS + 30):
            desk.say("  lift both: the stack is too near the edge for that")
            self.tell("They're too near the edge for that.", "Sadness")
            return False
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        over, felt = "", []
        try:
            with self.by_monitor(block):
                why, gone, block = self.drive_onto(block, PRESS)
                if why not in ("done", "bump"):
                    desk.say(f"  lift both: couldn't reach the stack ({why})")
                    # The way he came, so it's clear. Where the fence had stopped him he couldn't turn, 11 mm from the monitor (a18)
                    desk.driver.travel("back", max(60.0, gone), lambda: desk.ok(-22.0), speed=SPEED)
                    return None
            level, straight = self.cli.pose_pitch.radians, self.leaning()
            tip = lambda: math.degrees(self.cli.pose_pitch.radians - level)
            raised = lambda: 45 + 66 * math.sin(self.cli.lift_position.height.mm)  # really radians, whatever pycozmo calls it

            def wrong(seconds: float) -> str:
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    if abs(tip()) > PAIR_TIP:
                        return f"he tipped {tip():+.0f} degrees"
                    time.sleep(0.03)
                return f"he leaned {self.leaning() - straight:+.0f} degrees sideways" if abs(self.leaning() - straight) > PAIR_TIP else ""

            for height in PAIR_STEPS:
                self.cli.set_lift_height(height, accel=2.0, max_speed=0.5)
                over = wrong(0.6)
                felt.append(f"{height}:{raised():.0f}/{tip():+.1f}")
                if not over and raised() < height - 7:
                    over = "his lift couldn't raise them any further"
                if over:
                    break
            if not over:
                over = wrong(1.5)
                self.snap("pair")
            self.cli.set_lift_height(32.0, accel=2.0, max_speed=0.6)
            time.sleep(0.5)
            self.lift_still(3.0)
            if abs(tip()) <= REARING and (desk.driver.fatal or "").startswith("he is tilted"):
                desk.driver.fatal = None  # he's level again
            desk.say(f"  lift both: {'all the way up' if not over else over}. Told:up/tip {' '.join(felt)}, and {tip():+.1f} once down")
            desk.driver.travel("back", max(75, gone), lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            time.sleep(0.3)
            desk.unseen += 1
            self.known = {n: k for n, k in self.known.items() if n not in (top, bottom)}
            self.look(8)
            desk.say(f"  on block {bottom} now: {self.tops.get(bottom)}")
        finally:
            desk.busy, self.handling = was_busy, was_handling
        self.settle()
        return not over

    def roll_once(self, block: int | None, reach: float, dip: float) -> bool | None:
        """Lift over its top rim, press down, and pull back. True if it has turned over, None if he couldn't get at it."""
        desk = self.desk
        block = self.square_to_loose(block, reach)
        if block is None:
            return None
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            before = self.facing.get(block.number)
            self.face("Excitement")
            self.cli.set_head_angle(0.0, max_speed=3.0)
            self.cli.set_lift_height(CARRY, max_speed=4.0)
            time.sleep(0.8)
            why, gone, block = self.drive_onto(block, reach)
            desk.say(f"  roll: reaching {reach} mm over it, {dip} down ({why})")
            if why in ("done", "bump"):
                self.snap("roll_over")
                desk.driver.may_rear = True
                size = block_finder.BLOCK_MM
                level = self.cli.pose_pitch.radians  # measured now: against how he stood on setting off he already read 3.3, so he 'felt' the block 2 cm above it
                tipped = lambda: math.degrees(self.cli.pose_pitch.radians - level)
                low, sent = size - dip + HOOKS_LOW, [CARRY]
                while sent[0] > low:  # feel for it: once his front starts to rise, his hooks are resting on something
                    sent[0] = max(low, sent[0] - 3)
                    self.cli.set_lift_height(sent[0], max_speed=2.0)
                    time.sleep(0.2)
                    if abs(tipped()) > REARING:
                        break
                time.sleep(0.3)
                lean = tipped()
                if abs(lean) > REARING:
                    sent[0] += 2
                    self.cli.set_lift_height(sent[0], max_speed=2.0)
                    time.sleep(0.3)
                touch_at, lower = sent[0], sent[0] - size  # how far his lift is above where the hooks are
                desk.say(f"  roll: told {touch_at:.0f} mm, tipped {lean:.1f} then {tipped():.1f} degrees")
                desk.say(f"  roll: pressing, his lift is at {45 + 66 * math.sin(self.cli.lift_position.height.mm):.0f} mm")  # pycozmo gives its angle here, not mm
                self.snap("roll_pressed")
                x0, y0, _ = desk.where()

                def follow() -> bool:
                    """The rim swings down in a quarter circle as the block tips, so his lift goes down with it."""
                    far = min(size, math.dist(desk.where()[:2], (x0, y0)))
                    height = max(32.0, math.sqrt(size * size - far * far) + lower)
                    if abs(height - sent[0]) > 1.5:
                        sent[0] = height
                        self.cli.set_lift_height(height, max_speed=4.0)
                    return desk.ok(BLOCK_ROOM - 4)

                try:
                    pulled, back = desk.driver.travel("back", ROLL_BACK, follow, speed=SPEED)
                    desk.say(f"  roll: pulled back {back:.0f} mm ({pulled})")
                except StopRun:  # tipped too far. His wheels are stopped, so let go, and only carry on if that sets him level
                    self.cli.set_lift_height(CARRY, max_speed=2.0)
                    time.sleep(1.5)
                    if not (desk.driver.fatal or "").startswith("he is tilted") or abs(tipped()) > REARING:
                        raise
                    desk.driver.fatal = None
                    desk.say("  roll: he tipped up, so he let go of it")
                    desk.driver.travel("back", ROLL_BACK, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
                time.sleep(0.5)
                desk.say(f"  roll: pulled, his lift is at {45 + 66 * math.sin(self.cli.lift_position.height.mm):.0f} mm")  # pycozmo gives its angle here, not mm
                self.snap("roll_pulled")
            desk.driver.may_rear = False
            self.settle()
            desk.driver.travel("back", max(85, gone) - ROLL_BACK, lambda: desk.ok(BLOCK_ROOM - 4), speed=SPEED)
            time.sleep(0.3)
            desk.unseen += 1
            self.facing.pop(block.number, None)
            self.plain.discard(block.number)
            self.forget(block.number)
            self.look()
            after = self.facing.get(block.number)
        finally:
            desk.busy, desk.driver.may_rear = was_busy, False
            self.handling = was_handling
        # Each roll brings a side with no bar round, or one with (r117). Lying on its side, all four look the same, so he can't tell.
        desk.say(f"  roll: {why}, the bar was {before}, now {after}")
        self.settle()
        return None not in (before, after) and before != after

    def to_the_middle(self, number: int | None = None) -> None:
        """Pull the block he'll stack on back from the mouse pad's side, a bit at a time. Only while it's bare."""
        for _ in range(3):
            left = [b for b, _ in self.known.values() if b.middle()[1] < CROWDED and number in (None, b.number)]
            if not left:
                return
            far = min(left, key=lambda b: b.middle()[1])
            self.desk.say(f"  block {far.number} is {-far.middle()[1] / 10:.0f} cm to the left, so he's pulling it nearer the middle")
            self.sure_of_place()
            found = self.find(self.others(far.number))
            if found is None or found.middle()[1] >= CROWDED or math.sin(found.way) > -0.7:  # he must pull it away from the mouse pad
                return
            if not self.pull_in(found):
                return

    def do_stack(self, block: int | None = None, pulls: int = 2, again: bool = True, push: bool = True) -> bool:
        """Put the block he holds on the other one, picking one up first if he needs to. again: he may line up a second time if he couldn't get there.
        push: he may push the bottom one straight, once."""
        desk = self.desk
        if pulls and not self.holding and not self.stacked:
            self.to_the_middle(block)
        wanted = block
        if self.holding == wanted:
            wanted = None
        if self.holding or not wanted:
            if not self.do_pick_up(self.holding or None):
                return False
        else:
            spares = [n for n in self.numbers if n != wanted and not (self.stacked and n in self.stacked)]
            if not any(self.do_pick_up(n) for n in sorted(spares, key=self.awkward)):  # the easiest to get at first
                return False
        top = self.holding
        if self.towed:  # in r177 he was 9 cm out after a pull, and ended up in beside the monitor
            self.towed = False
            self.sure_of_place()
            if not self.holding:  # he may put it down to get about
                return False
        for attempt in range(2):
            found = self.find(but=(top, *self.others(wanted), *(self.stacked or ())))
            if found is None or not self.still_holding():
                return False  # he keeps hold of it if he still has it, and has said what's wrong
            crowded = pulls > 0 and found.middle()[1] < CROWDED  # the one he now holds stood in the way of pulling this one in (r155)
            if crowded:
                desk.say(f"  block {found.number} is {-found.middle()[1] / 10:.0f} cm to the left, so he'll put this one down and pull that one in first")
            block = None if crowded else self.square_up(found)
            if block:
                break
            if crowded or attempt or not self.to_hub():
                if push and not crowded and self.push_straight(found.number):
                    return self.do_stack(wanted, pulls, again, False)
                if pulls:  # by an edge: put this one aside, pull that one in and start again (r125)
                    self.leave_open = found
                    try:
                        self.put_aside()
                    finally:
                        self.leave_open = None
                    if not self.holding and self.to_hub():
                        self.sure_of_place()
                        near = self.find(self.others(found.number))
                        if near is not None and self.pull_in(near):
                            return self.do_stack(wanted, pulls - 1)
                    if crowded and not self.holding:  # it wouldn't come, so stack on it where it is
                        return self.do_stack(wanted, 0)
                self.tell("I can see the other block, but I can't get square to it. Could you turn it a bit?", "Sadness")
                return False
        was_busy, was_handling, desk.busy, self.handling = desk.busy, self.handling, True, True
        try:
            # Just touching the lower block puts the held one straight above it.
            why, gone, block = self.drive_onto(block, 0.0)
            if why not in ("done", "bump"):
                desk.driver.travel("back", gone, desk.staying_in(), speed=SPEED)
                worked = None
            else:
                self.cli.set_lift_height(ON_TOP, max_speed=1.0)
                time.sleep(1.5)
                self.cli.set_lift_height(LET_GO, max_speed=1.0)
                time.sleep(0.8)
                self.holding = self.held_view = None
                cozmo_desk.body["holding"] = False
                desk.driver.travel("back", max(75, gone), desk.staying_in(), speed=SPEED)  # out before the lift comes down
                desk.unseen += 1
                self.settle()
                seen = self.look()
                if not self.tops.get(block.number):  # not in view, or can't tell: face where it should be and look again
                    x, y, _ = desk.where()
                    mx, my = block.middle()
                    desk.face_way(math.atan2(my - y, mx - x), BLOCK_ROOM)
                    seen = self.look(8)
                if not self.tops.get(block.number) and any(b.number == block.number for b in seen):
                    self.tops[block.number] = self.glance_up(block.number)
                on = self.tops.get(block.number, [])  # only if he sees it up there: in r84 he had turned away and saw nothing at all
                worked = any(b.number == block.number for b in seen) and sum(n is not None for n in on) * 2 >= max(1, len(on)) and bool(on)
                if not worked:
                    desk.say(f"  not stacked: he sees {[b.number for b in seen]}, on block {block.number}: {on or 'cannot tell'}")
                if worked:
                    self.stacked = (top, block.number)
                    self.note(block._replace(number=top))
                    self.share()
        finally:
            desk.busy, self.handling = was_busy, was_handling
        if worked is None and again and self.still_holding():
            desk.say("  couldn't reach the other block, so he's lining up once more")
            desk.unseen += 1
            self.settle()
            return self.do_stack(wanted, pulls, False)
        if worked is None:
            self.tell("I couldn't reach the other block.", "Sadness")
        elif worked:
            desk.say(f"  stacked block {top} on block {block.number}")
            self.noise("happy")
            self.tell("Stacked.", "Excitement")
            self.proud()
        elif not on:
            self.tell("I can't see whether that worked.", "Confusion")
        else:
            desk.say("  the top block is on the desk")
            self.tell("It fell off.", "Annoyance")
        self.settle()
        return bool(worked)
