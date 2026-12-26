"""Cozmo's little movements: shakes, lift moves, nods and reactions. Part of cozmo_alive.py.

Try them on his charger, with his wheels still:  .venv\\Scripts\\python.exe cozmo_moods.py
Dry rather than cute: the owner wants him "more mature, it's not a kid". Only shake() uses the wheels, and only out on the
desk with room to turn. With a block on his lift, nothing here moves the lift.
"""
import math
import random
import sys
import time

DOWN = 32.0  # mm, where his lift normally rests
SHAKE = math.radians(9)


class Moods:
    """Needs from Character: cli, desk, holding, face(), noise(), head()."""

    last_mood = None

    def lift(self, height: float, wait: float = 0.25, speed: float = 6.0) -> None:
        if not self.holding:
            self.cli.set_lift_height(height, accel=20.0, max_speed=speed)
        time.sleep(wait)

    def shake(self, times: int = 2) -> bool:
        """A quick shake of his whole body, ending the way he faced. False if there's no room, or he's on his charger."""
        from cozmo_desk import plan_turn

        desk = self.desk
        if desk is None or desk.parked or self.holding:
            return False
        x, y, heading = desk.where()
        if x < 60 or any(plan_turn(x, y, heading, heading + a) is None for a in (2 * SHAKE, -2 * SHAKE)):
            return False
        driver = desk.driver
        try:
            for i in range(2 * times + 1):  # short bursts: measured turns took 5 s (r108)
                way = 1 if i % 2 else -1
                if not driver.start("turn", -90.0 * way, 90.0 * way):
                    break
                end = time.monotonic() + (0.1 if i in (0, 2 * times) else 0.2)
                while time.monotonic() < end:
                    time.sleep(0.02)
                    driver.check()
                    desk.where()
        finally:
            driver.stop()
        time.sleep(0.15)
        desk.face(heading)  # however far those really went
        return True

    # The ones he does by himself now and then.
    def drum(self) -> None:
        """Taps his lift on the desk, waiting for something to happen."""
        self.face("Boredom")
        for beat in (0.16, 0.16, 0.3, 0.16, 0.16, 0.3):
            self.lift(42.0, 0.12, 10.0)
            self.lift(DOWN, beat, 10.0)

    def weights(self) -> None:
        """Three slow lifts, then a look to see who noticed."""
        self.face("Anger")
        for _ in range(3):
            self.lift(66.0, 0.75, 1.5)
            self.lift(DOWN, 0.6, 2.0)
        self.face("Happiness")
        self.head(32, 0.7)

    def shrug(self) -> None:
        self.face("Skepticism")
        self.cli.set_head_angle(math.radians(14), max_speed=3.0)
        self.lift(56.0, 0.45, 5.0)
        self.cli.set_head_angle(math.radians(-4), max_speed=3.0)
        self.lift(DOWN, 0.45, 5.0)

    def sneeze(self) -> None:
        self.face("Surprise")
        self.head(14, 0.35)
        self.head(28, 0.5)
        self.cli.set_head_angle(math.radians(-18), max_speed=8.0)
        self.noise("surprised")
        self.lift(46.0, 0.12, 10.0)
        self.lift(DOWN, 0.5, 10.0)
        self.face("Skepticism")
        self.head(6, 0.5)

    def shiver(self) -> None:
        """Shakes himself off like a dog, or just his lift and head where there's no room."""
        self.face("Excitement")
        if not self.shake():
            for _ in range(4):
                self.cli.set_head_angle(math.radians(10), max_speed=8.0)
                self.lift(39.0, 0.1, 10.0)
                self.cli.set_head_angle(math.radians(3), max_speed=8.0)
                self.lift(DOWN, 0.1, 10.0)

    def groove(self) -> None:
        """Head and lift to a beat only he can hear."""
        self.face("Happiness")
        for _ in range(4):
            self.cli.set_head_angle(math.radians(12), max_speed=5.0)
            self.lift(48.0, 0.27)
            self.cli.set_head_angle(math.radians(-2), max_speed=5.0)
            self.lift(DOWN, 0.27)

    def suspicious(self) -> None:
        """Narrows his eyes, leans down slowly, then up again fast."""
        self.face("Skepticism")
        self.cli.set_head_angle(math.radians(-14), max_speed=0.6)
        time.sleep(1.1)
        self.cli.set_head_angle(math.radians(24), max_speed=7.0)
        time.sleep(0.6)

    # Reactions to how something went.
    def proud(self) -> None:
        self.face("Happiness")
        self.noise("happy")
        for _ in range(2):
            self.lift(58.0, 0.2, 9.0)
            self.lift(DOWN, 0.2, 9.0)
        self.shake(1)

    def fed_up(self) -> None:
        self.face("Anger")
        for _ in range(2):
            self.lift(44.0, 0.12, 10.0)
            self.lift(DOWN, 0.16, 10.0)
        self.face("Annoyance")
        self.head(-15, 0.7)

    FIDGETS = ("drum", "weights", "shrug", "sneeze", "shiver", "groove", "suspicious")

    def fidget(self, others=()) -> None:
        """One of them, not the same twice running. others are Character's own, which the older code has."""
        names = [n for n in (*self.FIDGETS, *others) if n != self.last_mood]
        if self.holding:
            names = [n for n in names if n in ("suspicious", "look_about")]
        self.last_mood = random.choice(names or ["suspicious"])
        getattr(self, self.last_mood)()


def main() -> int:
    from cozmo_alive import Character
    from cozmo_say import robot, talking_lock
    from cozmo_test import on_cozmo_network

    if not on_cozmo_network():
        return 2
    with talking_lock(wait=8), robot() as cli:
        cli.set_head_angle(0.1)
        cli.set_lift_height(DOWN)
        time.sleep(4)  # connecting can make him find his head and lift again
        if not cli.robot_on_charger:
            print("He isn't on his charger.")
            return 1
        me = Character.__new__(Character)  # only what the movements need: no microphone, no driving
        me.cli, me.desk, me.holding = cli, None, None
        me.noise = lambda name: None
        for name in sys.argv[1:] or (*Moods.FIDGETS, "proud", "fed_up"):
            start = time.monotonic()
            getattr(me, name)()
            print(f"{name}: {time.monotonic() - start:.1f} s, head {math.degrees(cli.head_angle.radians):+.0f}, "
                  f"lift {cli.lift_position.height.mm:.0f}, {'on' if cli.robot_on_charger else 'OFF'} his charger", flush=True)
            cli.set_head_angle(0.1)
            cli.set_lift_height(DOWN)
            time.sleep(0.8)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
