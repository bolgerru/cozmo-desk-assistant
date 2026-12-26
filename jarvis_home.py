"""Whether the owner is about, by whether their phone is in Bluetooth range (the owner asked).

The phone is paired with this PC once, in Windows' own settings, and its Bluetooth stays on. Then, now and then, Windows is asked to fetch the phone's list of
services afresh, which only works if it is near. Nothing is sent to the phone or shown on it, and it needs no app. Range is about 10 m and less through
walls, so this means "in or near the room", not "somewhere in the house".

This PC's Bluetooth shares its chip and radio band with Cozmo's Wi-Fi, so it never looks while he talks. The rest of the time is fine: looking every
3 s for 2 minutes, while he drove and turned a block, cost him no contact. Downstairs is out of range.
Only how things are now is kept, in memory. No record of comings and goings is written anywhere.

Set up:  .venv\\Scripts\\python.exe jarvis_home.py --find     (looks for a paired phone, tries it, and remembers it in phone.json)
Try:     .venv\\Scripts\\python.exe jarvis_home.py            (is it near? No robot either way.)
"""

import argparse
import asyncio
import json
import sys
import threading
import time
from pathlib import Path

SAVED = Path(__file__).with_name("phone.json")
POWER = Path(__file__).with_name("phone_power.json")  # whether it is on its charger, and since when. Only the latest
UP_FROM = 6  # the hour from which taking it off always means getting up
EARLY, SLEPT_S = 4, 2 * 3600  # and from this hour if it had been on that long. Less is only a look at it in the night
NEAR_S, GONE_S = 60, 20  # how often to look while it's here, and while it's away, when coming back should be noticed soon
MISSES = 3  # in a row before it counts as gone: a phone asleep in a pocket misses one now and then
SURE_S = 10 * 60  # how long having found it counts for. He doesn't look while he's out on the desk
GREET_S = 5 * 60  # later than this after coming back is too late for a welcome
AWAY_S = 20 * 60  # away for at least this long before coming back is worth anything
CHARGING_S = 14 * 3600  # on its charger for longer than this, the phone must have forgotten to say it was taken off
TRIP_S = 120  # less than this is only the phone missing a look or two


async def near(device_id: str) -> bool:
    """Whether the phone answers. Takes about a second if it's here and five or more if it isn't."""
    from winrt.windows.devices.bluetooth import BluetoothCacheMode, BluetoothDevice, BluetoothError
    device = await BluetoothDevice.from_id_async(device_id)
    if device is None:
        return False
    try:
        got = await device.get_rfcomm_services_async(BluetoothCacheMode.UNCACHED)
        found = list(got.services)
        for service in found:
            service.close()
        # With the phone out of reach Windows gives up after 5 s and still says "success", with nothing in the list (the owner went downstairs)
        return got.error == BluetoothError.SUCCESS and bool(found)
    finally:
        device.close()


async def phones() -> list[tuple[str, str]]:
    """(id, name) of each phone paired with this PC."""
    from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothMajorClass
    from winrt.windows.devices.enumeration import DeviceInformation
    found = []
    for info in await DeviceInformation.find_all_async_aqs_filter(BluetoothDevice.get_device_selector_from_pairing_state(True)):
        device = await BluetoothDevice.from_id_async(info.id)
        if device:
            if device.class_of_device.major_class == BluetoothMajorClass.PHONE:
                found.append((info.id, info.name))
            device.close()
    return found


class Home:
    def __init__(self):
        self.here = None  # True or False, or None while he doesn't know
        self.since = time.time()  # when that last changed
        self.missed, self.back_after, self.back_at = 0, 0.0, 0.0
        self.looked = 0.0  # when the phone was last found near
        self.trip = None  # the last time out: (when they went, when they were back). In memory only, like the rest
        self.may_look = lambda: False  # cozmo_alive.py says when it won't disturb him
        self.device_id = None
        try:
            self.device_id = json.loads(SAVED.read_text(encoding="utf-8"))["id"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError) as e:
            print(f"(phone: {e})", flush=True)
            return
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        while True:
            if self.may_look():
                try:
                    self.saw(asyncio.run(asyncio.wait_for(near(self.device_id), 30)))
                except Exception as e:  # Bluetooth switched off, say. Then he doesn't know, which isn't the same as nobody being there
                    if self.here is not None:
                        print(f"(phone: {type(e).__name__} {e})", flush=True)
                    self.here, self.missed = None, 0
            time.sleep(GONE_S if self.here is False or self.missed else NEAR_S)

    def saw(self, it: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if it:
            if self.here is False:
                self.back_after, self.back_at = now - self.since, now
                if now - self.since > TRIP_S:
                    self.trip = self.since, now
                print("The phone is back in range.", flush=True)
            if self.here is None:
                print("The phone is in range.", flush=True)
            if self.here is not True:
                self.since = now
            self.here, self.missed, self.looked = True, 0, now
            return
        self.missed += 1
        if self.missed >= MISSES and self.here is not False and not charging(now):
            self.here, self.since = False, now
            print("The phone is out of range.", flush=True)

    def out(self) -> bool:
        """Whether the owner is known to be away. Not knowing counts as being here."""
        return self.here is False

    def near(self, now: float | None = None) -> bool:
        """Whether the owner is known to be here. Not knowing counts as being away, and so does having been out on the desk too long to have looked."""
        now = time.time() if now is None else now
        return self.here is True and now - self.looked < SURE_S

    def came_back(self, now: float | None = None) -> float:
        """How many seconds they were away, if they have just come back after a good while, or 0. Stays so until greeted() or for GREET_S."""
        now = time.time() if now is None else now
        return self.back_after if self.here and self.back_after > AWAY_S and now - self.back_at < GREET_S else 0.0

    def greeted(self) -> None:
        self.back_after = 0.0

    def for_claude(self) -> str:
        if self.here is None:
            return ""
        at = f"{time.strftime('%H:%M', time.localtime(self.since))}"
        return "His phone is in Bluetooth range, so he is in or near the room. " if self.here else \
            f"His phone has been out of Bluetooth range since {at}, so he has probably gone out, or left it somewhere. "


def power(plugged: bool, now: float | None = None) -> None:
    """The phone says it has just been put on its charger or taken off. Bluetooth doesn't tell, so the phone itself sends it, through jarvis_app.py."""
    now, was = time.time() if now is None else now, kept_power()
    if was and was["plugged"] == bool(plugged):
        return  # told twice
    row = {"plugged": bool(plugged), "at": now}
    if not plugged and was:
        row["charged"] = round(now - was["at"])  # how long it had been on
    POWER.write_text(json.dumps(row), encoding="utf-8")


def kept_power() -> dict | None:
    try:
        kept = json.loads(POWER.read_text(encoding="utf-8"))
        return {"plugged": bool(kept["plugged"]), "at": float(kept["at"]), "charged": float(kept.get("charged", 0))}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def charging(now: float | None = None) -> bool:
    """Whether the phone is on its charger, by its own word. There it hasn't gone anywhere, though it drops out of range for minutes on end while its owner
    sleeps (seen at 04:34 and 04:39), which looked like going out and coming home."""
    was, now = kept_power(), time.time() if now is None else now
    return bool(was and was["plugged"] and 0 <= now - was["at"] < CHARGING_S)


def up(now: float | None = None) -> bool:
    """Whether the owner has got up today, going by the phone: taking it off its charger is the first thing they do (they said so).
    Not once it's back on the charger, as they may have gone back to sleep."""
    was, now = kept_power(), time.time() if now is None else now
    if not was or was["plugged"] or was["at"] > now or time.localtime(was["at"])[:3] != time.localtime(now)[:3]:
        return False
    hour = time.localtime(was["at"]).tm_hour
    return hour >= UP_FROM or hour >= EARLY and was["charged"] >= SLEPT_S


acted_on = 0.0


def just_up(now: float | None = None) -> bool:
    """True once, soon after they have got up."""
    global acted_on
    now = time.time() if now is None else now
    if not up(now) or (at := kept_power()["at"]) == acted_on or now - at > 600:
        return False
    acted_on = at
    return True


def slept() -> bool:
    """Whether the phone had been on its charger long enough for a sleep, when it was last taken off."""
    return bool((was := kept_power()) and not was["plugged"] and was["charged"] >= SLEPT_S)


home = None


def ready() -> Home:
    """Started the first time something asks, never by importing this."""
    global home
    if home is None or home.device_id is None and SAVED.exists():  # paired since he was started
        was, home = home, Home()
        home.may_look = was.may_look if was else home.may_look
    return home


def main() -> int:
    parser = argparse.ArgumentParser(description="Is the owner's phone near? No robot.")
    parser.add_argument("--find", action="store_true", help="look for a phone paired with this PC and remember it")
    args = parser.parse_args()
    if args.find:
        found = asyncio.run(phones())
        if len(found) != 1:
            print("No phone is paired with this PC." if not found else f"More than one phone is paired: {', '.join(n for _, n in found)}.")
            return 1
        began = time.monotonic()
        answers = asyncio.run(near(found[0][0]))
        SAVED.write_text(json.dumps({"id": found[0][0]}), encoding="utf-8")
        print(f"Remembered it. It {'answers' if answers else 'does not answer'} ({time.monotonic() - began:.1f} s).")
        return 0 if answers else 1
    if not SAVED.exists():
        print("No phone yet: pair it in Windows, then use --find.")
        return 1
    began = time.monotonic()
    answers = asyncio.run(near(json.loads(SAVED.read_text(encoding="utf-8"))["id"]))
    print(f"{'Near' if answers else 'Not near'} ({time.monotonic() - began:.1f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
