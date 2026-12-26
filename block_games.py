"""Games Cozmo plays by himself with one spare block. Part of cozmo_alive.py, which mixes it into Character. Not a script.

Every game is made of moves he already had in block_play.py, so the fence, edge and bump stops all still apply.
He never plays with a block that is part of a stack, and plans his way round it like any other block.
"""

import json
import math
import random
import time
from pathlib import Path

import cozmo_curves
import cozmo_desk
import cozmo_learn
from block_play import CARRY, TOUCHING, way_in
from block_pyramid import PyramidPlay
from cozmo_desk import BLOCK_ROOM, HALF_WIDTH, NOSE, OPEN_WALLS, REAR, body_gap, fits, in_fence, plan_turn, view_of
from cozmo_explore import SPEED, Called, StopRun
from cozmo_learn import learner

PLAY_EVERY = (40, 90)  # seconds between games while he wanders
STACK_ROOM = 190  # mm a block must be from his stack before he'll touch it
CIRCLE_ROOM = 62  # mm from his body to the middle of a block while he drives in circles
NUDGE_ROOM = 70  # mm of open desk there must be round a block after a nudge
PRACTICE_LOG = Path(__file__).parent / "practice.jsonl"  # how every exercise went
PRACTICE = ("stack", "nudge", "weights", "deliver", "flip")  # and unstack, whenever there's a stack
BEYOND_S = 600  # a block he couldn't get at is left alone this long, unless it moves
PRACTICE_BELOW = 3.65  # volts: no new exercise under this, so he gets home with plenty left
GAMES = ("peekaboo", "sneak", "patrol", "guard", "compare", "nudge", "weights", "chinups", "deliver", "flip", "build", "doughnut", "eight", "sprint")
WORKOUT = ("weights", "chinups", "flip", "deliver", "build", "doughnut", "eight", "sprint")  # all he does by himself: "it should just treat them as weights"
REPS = 8
NO_BLOCK = ("doughnut", "eight", "sprint")  # he can play these with nothing at all
HANDS_OFF = ("peekaboo", "sneak", "patrol", "guard", "compare", "doughnut", "eight", "sprint")  # these don't need him to touch it, so just seeing it will do


class BlockGames(PyramidPlay):
    played = ()  # the last few games, so he doesn't repeat himself
    next_play = 0.0
    beyond = None  # {block: (where it was, when)} for ones he couldn't get at

    def out_of_reach(self, number: int) -> bool:
        """Whether he has just found he can't get at this block, and it hasn't moved since."""
        place, when = (self.beyond or {}).get(number, (None, 0.0))
        return place is not None and time.monotonic() - when < BEYOND_S and math.dist(place, self.known[number][0].middle()) < 15

    def spare(self) -> int | None:
        """The nearest block he knows of that he may play with. One he can't get at comes last."""
        x, y, _ = self.desk.where()
        free = [n for n in self.known if not (self.stacked and n in self.stacked)]
        return min(free, key=lambda n: (self.out_of_reach(n), math.dist(self.known[n][0].middle(), (x, y))), default=None)

    def furthest_in(self, number: int) -> int:
        """Of the blocks he may play with, one he has a clear way to, with plenty of desk between it and a drop. This one if he can't get at any other.

        Going only by the drops he picked the one beside the monitor, behind the other, and got nowhere 4 times out of 5 (pretend desk)."""
        here = self.desk.where()
        front, right = max(x for x, _ in OPEN_WALLS), max(y for _, y in OPEN_WALLS)
        free = [n for n in self.known if not (self.stacked and n in self.stacked) and not self.out_of_reach(n)]
        room = lambda n: min(front - self.known[n][0].middle()[0], right - self.known[n][0].middle()[1])

        def clear(n: int) -> bool:
            block = self.known[n][0]
            others = [b for b in self.desk.blocks if math.dist(b, block.middle()) > 50]
            return any(way_in(*here, block[:2], block.way, others, room=r, touching=TOUCHING) for r in (0.0, BLOCK_ROOM))

        return max(free, key=lambda n: (clear(n), min(room(n), 120), -math.dist(here[:2], self.known[n][0].middle())), default=number)

    def beside(self, number: int, around: float, far=(120, 145, 170)) -> bool:
        """Go and stand on this side of a block, facing it. False if there's no way there."""
        desk = self.desk
        bx, by = self.known[number][0].middle()
        for d in far:
            spot = bx + d * math.cos(around), by + d * math.sin(around)
            if not all(fits(*spot, a, BLOCK_ROOM, OPEN_WALLS) for a in (around + math.pi, around + 2.5, around - 2.5)) or any(
                    math.dist(spot, b) < 80 for b in desk.blocks):
                continue
            here = desk.where()
            if math.dist(here[:2], spot) > 12 and desk.way_round(*here, *spot) is None:
                continue
            if math.dist(here[:2], spot) > 12:
                if desk.go_to(*spot) != "done" and math.dist(desk.where()[:2], spot) > 45:
                    return False
                desk.unseen += 1
            x, y, heading = desk.where()
            way = math.atan2(by - y, bx - x)
            return desk.face_way(way, BLOCK_ROOM) or abs(math.remainder(way - heading, math.tau)) < 0.35  # near enough to see it
        return False

    def get_near(self, number: int) -> bool:
        """In front of the block, close, from wherever he is."""
        if number not in self.known:
            return self.do_find_block(number)
        x, y, _ = self.desk.where()
        bx, by = self.known[number][0].middle()
        if math.dist((x, y), (bx, by)) < 190:
            return self.do_find_block(number)
        straight = math.atan2(y - by, x - bx)
        for go in range(2):
            if any(self.beside(number, straight + a) for a in (0, 0.5, -0.5, 1.0, -1.0, 1.6, -1.6, 2.2, -2.2, math.pi)):
                return self.do_find_block(number)
            if go or not self.to_hub():
                break
        return False

    def in_sight(self, number: int) -> bool:
        """In front of it if he can get there, or else anywhere he can see it from."""
        if self.get_near(number):
            return True
        if number not in self.known:
            return False
        block = self.known[number][0].middle()
        view = view_of(*self.desk.where(), *block, [b for b in self.desk.blocks if math.dist(b, block) > 30])
        return bool(view) and self.go_view(view) and any(b.number == number for b in self.look(4))

    def clear_of_stack(self, number: int) -> bool:
        """Whether there's room to handle this block without brushing against his stack (r36: he squeezed past it)."""
        if not self.stacked:
            return True
        stack = self.known.get(self.stacked[1])
        return bool(stack and number in self.known) and math.dist(stack[0].middle(), self.known[number][0].middle()) > STACK_ROOM

    def quip(self, text: str, face: str = "Happiness") -> None:
        """How it went, for whoever asked for it. By himself he says nothing (tell() in block_play.py)."""
        if self.quiet:
            self.face(face)
        else:
            self.tell(text, face)

    def play_time(self) -> bool:
        """While he wanders: a game now and then. True if he had one."""
        now = time.monotonic()
        if now < self.next_play or self.holding:
            return False
        if self.spare() is None:  # nothing to play with, but he can still race himself
            self.next_play = now + random.uniform(*PLAY_EVERY)
            self.own_idea = True
            try:
                return any(getattr(self, "game_" + g)() for g in random.sample(NO_BLOCK, 3))
            finally:
                self.own_idea = False
        self.next_play = now + random.uniform(*PLAY_EVERY)  # first, so being called away doesn't start it again
        self.own_idea = True
        try:
            self.do_play()
        finally:
            self.own_idea = False
        self.next_play = time.monotonic() + random.uniform(*PLAY_EVERY)
        return True

    def do_play(self, game: str | None = None) -> bool:
        """Play one game with a spare block."""
        if self.holding:
            self.do_put_down()
        number = self.spare()
        if number is None and game not in NO_BLOCK and self.stacked and not self.own_idea and len(self.numbers) <= 2:
            if not self.do_unstack():  # told to play, and both are in his stack. By himself he leaves it alone
                return False
            self.do_put_down(aside=True)
            number = self.spare()
        if number is None and game not in NO_BLOCK:
            in_stack = self.stacked or ()
            found = self.find(but=in_stack)
            number = found and self.spare()
            if number is None:
                return False
        allowed = NO_BLOCK if number is None else GAMES if self.clear_of_stack(number) and not self.out_of_reach(number) else HANDS_OFF
        if game not in allowed:
            # The owner asked to be told before the next set, and going higher each time hasn't been tried: 8 was the old way
            if self.own_idea and not any(r["worked"] and r.get("way", 0) > 9 for r in cozmo_learn.read(learner.path) if r["name"] == "chin up"):
                allowed = [g for g in allowed if g != "chinups"]  # not by himself until it has gone well with somebody there
            fits_now = [g for g in allowed if (g in WORKOUT or not self.own_idea) and (g not in ("compare", "build") or self.other(number))]
            if len(self.played) < 3:  # a stack leaves him nothing to play with if there are only two, so other games come first
                fits_now = [g for g in fits_now if g != "build"]
            game = random.choice([g for g in fits_now if g not in self.played] or fits_now)
            if self.own_idea and "weights" in fits_now and self.played[-1:] != ("weights",) and random.random() < 0.5:
                game = "weights"  # what the blocks are for
        if game == "chinups":  # it tips him up, so with the block that has most desk round it, not the nearest
            number = self.furthest_in(number)
        self.played = (*self.played, game)[-3:]
        self.desk.say(f"  playing {game}" + ("" if game in NO_BLOCK else f" with block {number}"))
        began = time.monotonic()
        self.sure_of_place()
        worked = getattr(self, "game_" + game)(number)
        learner.note(game, worked, took=time.monotonic() - began)
        if not worked and game not in HANDS_OFF and not self.holding and number in self.known:
            self.beyond = {**(self.beyond or {}), number: (self.known[number][0].middle(), time.monotonic())}
            game = random.choice(NO_BLOCK if self.own_idea else HANDS_OFF)
            self.desk.say(f"  he can't get at it, so {game} instead")
            worked = getattr(self, "game_" + game)(number)
        self.settle()
        self.breather()
        x, y, heading = self.desk.where()
        if not all(fits(x, y, heading + step * math.pi / 6, 0.0, OPEN_WALLS) for step in range(12)):
            self.desk.make_room()  # back to where he can turn freely
        self.desk.say(f"  {game}: {'done' if worked else 'gave up'} after {time.monotonic() - began:.0f} s")
        return bool(worked)

    def do_practice(self, what: str = "all") -> bool:
        """Exercise after exercise, writing down how each went. The ones that go wrong most come up most. The owner asked for
        this. He stops for a low battery or three failures in a row, and run_plan() then sends him home."""
        wanted = None if what == "all" else what.split(",")
        failed = 0
        while failed < 3 and (wanted is None or wanted):
            if self.cli.battery_voltage < PRACTICE_BELOW:
                self.desk.say(f"  practice: battery {self.cli.battery_voltage:.2f} V, so home")
                break
            if self.desk.driver.called():
                raise Called  # answered in do_plan(), and then he carries on
            if self.holding:
                self.put_aside()
            name = wanted.pop(0) if wanted is not None else self.exercise()
            self.desk.say(f"  practice: {name}")
            began = time.monotonic()
            if name == "stack":
                worked = self.do_stack()
            elif name == "unstack":
                worked = self.do_unstack()
            else:
                number = self.spare()
                if number is None and self.find(self.stacked or ()):
                    number = self.spare()
                worked = number is not None and self.clear_of_stack(number) and bool(getattr(self, "game_" + name)(number))
            took = time.monotonic() - began
            self.put_aside()
            self.settle()
            failed = 0 if worked else failed + 1
            self.desk.say(f"  practice: {name} {'worked' if worked else 'failed'} after {took:.0f} s")
            with open(PRACTICE_LOG, "a", encoding="utf-8") as log:
                log.write(json.dumps(dict(at=time.time(), name=name, worked=bool(worked), took=round(took), side=self.side,
                                          volts=round(self.cli.battery_voltage, 2), stacked=self.stacked)) + "\n")
        return True

    def exercise(self) -> str:
        """What to practise next: take a stack apart, or else whatever has gone wrong most lately."""
        if self.stacked:
            return "unstack"
        names = PRACTICE if len(self.known) > 1 else PRACTICE[1:]  # nothing to stack with only one block about
        rows = []
        try:
            rows = [json.loads(line) for line in PRACTICE_LOG.read_text(encoding="utf-8").splitlines()]
        except (OSError, ValueError):
            pass
        weights = []
        for name in names:
            last = [r["worked"] for r in rows if r["name"] == name][-8:]
            weights.append((0.4 + (1 + last.count(False)) / (2 + len(last))) * (0.3 if rows and rows[-1]["name"] == name else 1)
                           * (2 if name == "stack" else 1))  # stacking gives him something to take apart
        return random.choices(names, weights)[0]

    def game_peekaboo(self, number: int) -> bool:
        """Look away from it, then whip round."""
        desk = self.desk
        if not self.in_sight(number):
            return False
        x, y, facing = desk.where()
        away = next((a for a in (1.2, -1.2, 0.8, -0.8) if plan_turn(x, y, facing, facing + a) is not None), None)
        for go in range(2):
            self.face("Asleep")
            if away is None or go:  # one spin is enough: each costs him a little of his sense of place
                self.head(-20, 0.8)
            else:
                desk.face(facing + away)
                time.sleep(0.6)
                desk.face(facing)
            self.head(5, 0.2)
            self.face("Surprise")
            self.noise("surprised")
            time.sleep(0.5)
        return True

    def game_sneak(self, number: int) -> bool:
        """Creep up on it, then lose his nerve."""
        desk = self.desk
        if not self.in_sight(number):
            return False
        _, room = desk.driver.travel("back", 50, desk.staying_in())  # with a drop behind him he won't, and then he mustn't creep up either: he'd shove it
        self.face("Skepticism")
        for _ in range(3):
            if room >= 15:
                desk.driver.travel("forward", min(18, room / 3), desk.staying_in(), speed=SPEED)
            self.head(-10, 0.3)
            self.head(5, 0.3)
        self.face("Surprise")
        self.noise("surprised")
        if room >= 15:
            desk.driver.travel("back", 60, desk.staying_in())
        desk.unseen += 1
        return True

    def game_patrol(self, number: int) -> bool:
        """Inspect it from every side he can get to."""
        desk = self.desk
        if not self.in_sight(number) or number not in self.known:
            return False
        middle = self.known[number][0].middle()
        x, y, _ = desk.where()
        start, sides = math.atan2(y - middle[1], x - middle[0]), 0
        for step in range(8):
            if number not in self.known:
                break  # it has gone
            around = start + step * math.pi / 4
            if self.beside(number, around):
                sides += 1
                self.noise("curious")
                self.head(-8, 0.3)
                self.head(8, 0.3)
        if not sides:  # no way round it, so a good stare from here
            sides = 1
            self.noise("curious")
            self.head(-8, 0.4)
            self.head(12, 0.4)
        if sides:
            self.quip(f"I've checked it from {sides} sides." if sides > 1 else "I've checked it.")
        return sides > 0

    def game_guard(self, number: int) -> bool:
        """Stand in front of it and keep watch."""
        desk = self.desk
        if not self.in_sight(number):
            return False
        x, y, facing = desk.where()
        out = next((facing + a for a in (math.pi, 2.4, -2.4, 1.7, -1.7) if plan_turn(x, y, facing, facing + a) is not None), None)
        if out is None:
            return False
        desk.face(out)
        self.face("Anger")
        for degrees in (25, 0, 25):
            self.head(degrees, 0.7)
        self.noise("curious")
        return True

    def game_nudge(self, number: int) -> bool:
        """A little shove, then see where it went."""
        if self.stacked and number in self.stacked or not self.get_near(number) or number not in self.known:
            return False
        x, y, _ = self.desk.where()
        bx, by = self.known[number][0].middle()
        way, cm = math.atan2(by - y, bx - x), random.choice((3, 4, 5))
        ends = bx + cm * 10 * math.cos(way), by + cm * 10 * math.sin(way)
        if not all(in_fence(ends[0] + NUDGE_ROOM * math.cos(a), ends[1] + NUDGE_ROOM * math.sin(a), OPEN_WALLS) for a in range(7)) or any(
                math.dist(ends, b) < 100 for b in self.desk.blocks if math.dist(b, (bx, by)) > 30):
            return self.game_sneak(number)  # it would end up in a corner, where he can't get round it
        return self.do_push_block(cm, number)

    def game_weights(self, number: int) -> bool:
        """Lift it up and down like a barbell, counting on his screen."""
        if not self.do_pick_up(number):
            return False
        for count in range(1, REPS + 1):
            self.cli.set_lift_height(CARRY - 13, accel=5.0, max_speed=1.5)
            time.sleep(0.9)
            self.cli.set_lift_height(CARRY, accel=5.0, max_speed=1.5)
            time.sleep(0.9)
            self.screen.show(str(count), 2.2, "reps" if count > 1 else "rep")
            self.breather()
        if not self.still_holding():
            return False
        self.put_aside()  # not in front of his charger
        self.quip(f"{REPS} reps done.")
        return not self.holding

    def game_chinups(self, number: int) -> bool:
        return self.do_chin_ups(number)

    def game_deliver(self, number: int) -> bool:
        """Carry it somewhere else on the desk, as if it mattered."""
        if not self.do_pick_up(number):
            return False
        self.breather()
        x, y, _ = self.desk.where()
        spots = [s for s in cozmo_desk.CELLS.tolist() if 120 < math.dist(s, (x, y)) and not (abs(s[1]) < 110 and s[0] < 260)
                 and all(math.dist(s, b) > 140 for b in self.desk.blocks)]
        if spots:
            self.go_near(*random.choice(spots))
        if not self.still_holding():
            return False
        self.put_aside()  # here if there's room, but never in front of his charger
        if self.holding:
            return False
        self.quip("Moved it.")
        return True

    def other(self, number: int) -> int | None:
        """Another loose block he knows of."""
        return next((n for n in self.known if n != number and not (self.stacked and n in self.stacked)), None)

    def game_compare(self, number: int) -> bool:
        """Look from one block to another and back, like a judge, then pick one."""
        second = self.other(number)
        if second is None:
            return self.game_peekaboo(number)
        desk = self.desk
        if not self.in_sight(number):
            return False
        looked = 0
        for n in (second, number, second, number):
            if n not in self.known:
                continue
            x, y, _ = desk.where()
            bx, by = self.known[n][0].middle()
            if not desk.face_way(math.atan2(by - y, bx - x), BLOCK_ROOM):
                continue
            looked += 1
            self.face("Skepticism")
            self.head(-6, 0.4)
            self.head(8, 0.4)
            time.sleep(0.4)
        if looked < 2:
            return False
        self.noise("curious")
        self.quip(f"I'd pick block {random.choice((number, second))}.")
        return True

    # Three that use his curves, thought up when the owner asked for new ways he can play by himself. They need no block.
    # A lap round a block would be nice, but he needs 29 cm for one and the desk has 22.

    def circles(self, two: bool) -> bool:
        """Drive a full circle in the open without stopping, or two joined in a figure of eight. False if there's no room."""
        desk = self.desk
        if not desk.curves:
            return False
        self.sure_of_place()
        here, tries = desk.where(), 0
        for r in (70, 60, 50, 44):
            found = []
            for cx in range(80, 340, 15):
                for cy in range(-20, 41, 10):
                    for lie in (i * math.pi / 4 for i in range(8)):  # which way the first circle is from where he starts
                        for way in (1, -1):
                            start = cx, cy, lie - way * math.pi / 2  # so that the first circle is on that side of him
                            points = cozmo_curves.trace(start, (math.tau * 0.98, 0.0, math.tau * 0.98 if two else 0.0, way, -way if two else way), r)
                            if (all(fits(x, y, h, 11.0, OPEN_WALLS) for x, y, h, _ in points[::3])
                                    and all(body_gap(*p[:3], b) > CIRCLE_ROOM for p in points[::3] for b in desk.blocks)):
                                found.append((math.dist(here[:2], (cx, cy)), start, way))
            for _, (x, y, facing), way in sorted(found)[:6]:
                if math.dist(here[:2], (x, y)) > 10 and desk.way_round(*here, x, y) is None:
                    continue
                if tries == 2:
                    desk.say("  circles: no luck getting to a good spot")
                    return False
                tries += 1
                desk.unseen += 1
                there = desk.go_to(x, y, facing)
                here = desk.where()
                if there != "done" or not desk.face_way(facing):
                    desk.say(f"  circles: couldn't get to the start ({there})")
                    continue
                here = desk.where()
                legs = (math.tau * 0.98, 0.0, math.tau * 0.98 if two else 0.0, way, -way if two else way)
                points, length = cozmo_curves.trace(here, legs, r), r * (legs[0] + legs[2])
                if not all(fits(x, y, h, 7.0, OPEN_WALLS) and all(body_gap(x, y, h, b) > CIRCLE_ROOM - 8 for b in desk.blocks) for x, y, h, _ in points):
                    desk.say("  circles: too tight from where he ended up")
                    continue
                seconds = length / cozmo_curves.cruise_for(1 / r, desk.driver.cruise, desk.grip)
                why, gone = desk.drive_curve(cozmo_curves.Path(points, length, seconds, False, r))
                desk.unseen += 2
                if why == "edge":
                    desk.driver.travel("back", min(30, gone))
                    raise StopRun("he met an edge inside the fence, so he isn't where he thinks he is")
                desk.say(f"  circles: {why} after {gone:.0f} of {length:.0f} mm, {r} mm wide each side")
                return why == "done"
        return False

    def game_doughnut(self, number: int | None = None) -> bool:
        """Right round in one go, for no reason at all."""
        self.face("Excitement")
        if not self.circles(False):
            return False
        self.quip("Done.")
        return True

    def game_eight(self, number: int | None = None) -> bool:
        """A figure of eight."""
        self.face("Excitement")
        if not self.circles(True):
            return False
        self.quip("Done.")
        return True

    def game_sprint(self, number: int | None = None) -> bool:
        """As fast as he may go to somewhere and back, against his own record."""
        desk = self.desk
        self.sure_of_place()
        here = desk.where()
        back = here[:2]
        spots = [s for s in cozmo_desk.CELLS.tolist() if 120 < math.dist(s, back) < 260 and s[0] > 60 and desk.reachable(*here, *s)
                 and desk.reachable(*s, math.atan2(s[1] - back[1], s[0] - back[0]), *back)
                 and all(cozmo_desk.path_distance(*back, *s, *b) > cozmo_desk.AVOID_MM for b in desk.blocks)]  # one straight run there, and back
        if not spots:
            return False
        there = random.choice(sorted(spots, key=lambda s: -math.dist(s, back))[:6])
        far = math.dist(back, there)
        self.face("Excitement")
        self.lift(42.0, 0.15)
        self.lift(32.0, 0.25)
        began = time.monotonic()
        for spot in (there, back):
            desk.unseen += 1
            if desk.go_to(*spot) != "done":
                return False
        speed = 2 * far / (time.monotonic() - began) / 10
        best = max((r["cm_s"] for r in cozmo_learn.read(learner.path) if r["name"] == "sprint run" and r.get("cm_s")), default=0.0)
        learner.note("sprint run", True, cm_s=round(speed, 1), far=round(far))
        desk.say(f"  sprint: {2 * far / 10:.0f} cm at {speed:.1f} cm a second, best so far {best:.1f}")
        self.screen.show(f"{speed:.1f}", 3.0, "cm a second")
        self.quip(f"{speed:.1f} centimetres a second" + (", my best so far." if speed > best else f". My best is {best:.1f}."))
        return True

    def game_build(self, number: int) -> bool:
        """Two loose blocks and nobody asking: so he stacks them. It never takes a stack apart."""
        second = self.other(number)
        if self.stacked or second is None:
            return self.game_sneak(number)
        return self.do_stack(second)

    def game_flip(self, number: int) -> bool:
        return self.do_roll_block(number)
