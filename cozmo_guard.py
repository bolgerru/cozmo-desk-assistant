"""Stops Cozmo if the program driving him dies.

He only gives up on a silent connection after 5 seconds, and until then he carries on with the last thing he was told: a program
was cut off while he was reversing, and he went on for 13 cm, into what stands behind the charger. So every program that may drive him starts this one beside it
(robot() in cozmo_say.py does it). It listens to them on this PC. If one goes without a goodbye while his wheels may be turning, it connects and stops
him. It can only stop him, never drive.

He listens to nobody new until those 5 seconds are up, even on the same port (tested: 5.7 and 5.2 s). So the main program sends a copy of
everything it sends him, and the guard carries on in its place: it sends the last few messages again, in case one was lost, then "stop" as the next.
"""

import math
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "guard.log"
PORT = 47553  # on this PC only. 47551 is taken by talking (cozmo_say.py) and 47552 by listening (cozmo_listen.py)
ROBOT = ("172.31.1.1", 5551)
SURE_S = 0.5  # goes on telling him this long after he has answered, in case he answered before he had all of it. He ignores repeats
IDLE_S = 90  # with nobody to watch, it ends itself
DETACHED, OWN_GROUP, BREAK_AWAY = 0x08, 0x200, 0x01000000  # so that whatever ends the main program doesn't end this too


class Guard:
    """The main program's end of it."""

    def __init__(self):
        self.line, self.told, self.cli, self.lock = None, None, None, threading.Lock()
        began, asked = time.monotonic(), -math.inf
        while time.monotonic() - began < 12:
            try:
                self.line = socket.create_connection(("127.0.0.1", PORT), timeout=0.5)
                self.line.settimeout(None)
                self.line.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if self.line.recv(1) == b"r":  # it is ready
                    return
            except OSError:
                self.line = None
            if time.monotonic() - asked > 3:  # by way of a go-between that ends at once. As this program's own child it would be ended along with it.
                # Again if need be: once the old guard was just ending itself, so the new one found the port taken and went
                asked = time.monotonic()
                launch("--start")
            time.sleep(0.1)
        print("(no guard to stop him if this program dies)", flush=True)
        self.line = None

    def tell(self, moving: bool) -> None:
        """Called for every order to his wheels, so it only writes when something has changed."""
        if self.line is None or moving == self.told:
            return
        self.told = moving
        self.write(b"m" if moving else b"s")

    def write(self, kind: bytes, what: bytes = b"") -> None:
        with self.lock:
            try:
                self.line.sendall(kind + struct.pack("<H", len(what)) + what)
            except (OSError, AttributeError):
                self.line = None

    def goodbye(self) -> None:
        if self.line is not None:
            self.write(b"q")
        if self.line is not None:
            self.line.close()
            self.line = None

    def follow(self, cli) -> None:
        """Listen in on every order to his wheels."""
        self.cli, sender = cli, cli.conn.send_thread
        send = sender._send_raw_frame

        def send_raw_frame(raw):  # everything that goes to him, however it was asked for
            send(raw)
            if self.line is not None:
                try:
                    port = cli.conn.sock.getsockname()[1]
                except OSError:
                    port = 0
                self.write(b"f", struct.pack("<H", port) + raw)

        sender._send_raw_frame = send_raw_frame
        drive, stop = cli.drive_wheels, cli.stop_all_motors

        def drive_wheels(*args, **more):
            self.tell(True)  # before he starts
            return drive(*args, **more)

        def stop_all_motors(*args, **more):
            done = stop(*args, **more)
            self.tell(False)
            return done

        cli.drive_wheels, cli.stop_all_motors = drive_wheels, stop_all_motors


def launch(how: str) -> None:
    command = [sys.executable, str(Path(__file__).resolve()), how]
    for flags in (DETACHED | OWN_GROUP | BREAK_AWAY, DETACHED | OWN_GROUP):
        try:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=HERE, creationflags=flags,
                             close_fds=True)
            return
        except OSError:
            pass


def note(text: str) -> None:
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def stop_now(port: int, frames: list[bytes]) -> bool:
    """As the caller he already knows: the last few messages again, then "stop" as the next. True if he answered that he has it."""
    from pycozmo.frame import Frame
    from pycozmo.protocol_ast import FrameType
    from pycozmo.protocol_declaration import MAX_SEQ
    from pycozmo.protocol_encoder import StopAllMotors
    numbered = [f for f in frames if len(f) > 14 and f[7] == FrameType.ENGINE.value]
    if not port or not numbered:
        return False
    latest = numbered[-1]
    for raw in numbered[-20:]:  # the last one sent may have been an old one sent again
        if 0 < (struct.unpack_from("<H", raw, 10)[0] - struct.unpack_from("<H", latest, 10)[0]) % MAX_SEQ < MAX_SEQ // 2:
            latest = raw
    last = struct.unpack_from("<H", latest, 10)[0]  # as they are on the wire, one more than pycozmo's own numbers
    number = last % MAX_SEQ  # pycozmo's number for the one after it
    stop = Frame(FrameType.ENGINE, number, number, (struct.unpack_from("<H", numbered[-1], 12)[0] - 1) % 0x10000, [StopAllMotors()]).to_bytes()
    began, line, answered = time.monotonic(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM), 0.0
    try:
        line.bind(("0.0.0.0", port))
        line.settimeout(0.05)
        while time.monotonic() - (answered or began) < (SURE_S if answered else 1.5):
            for raw in (*numbered, stop):
                line.sendto(raw, ROBOT)
            end = time.monotonic() + (0.05 if answered else 0.1)
            while time.monotonic() < end:
                try:
                    answer = line.recv(2048)
                except (TimeoutError, ConnectionError):
                    continue
                if not answered and len(answer) >= 14 and struct.unpack_from("<H", answer, 12)[0] == number + 1:  # he has had everything up to it
                    answered = time.monotonic()
                    note(f"the main program died while he was moving, so he was stopped {answered - began:.2f} s after")
    finally:
        line.close()
    return bool(answered)


def stop_him(port: int, frames: list[bytes]) -> None:
    began = time.monotonic()
    try:
        if stop_now(port, frames):
            return
        note(f"he didn't answer the quick stop (port {port}, {len(frames)} messages kept), so connecting afresh")
    except Exception as e:
        note(f"the quick stop failed: {type(e).__name__} {e}")
    import pycozmo
    while time.monotonic() - began < 12:
        cli = pycozmo.Client()
        try:
            cli.start()
            cli.connect()
            end = time.monotonic() + 2.5
            while time.monotonic() < end and cli.conn.state != cli.conn.CONNECTED:
                time.sleep(0.01)
            if cli.conn.state == cli.conn.CONNECTED:
                for _ in range(3):
                    cli.stop_all_motors()
                    time.sleep(0.05)
                note(f"the main program died while he was moving, so he was stopped {time.monotonic() - began:.2f} s after")
                time.sleep(0.5)
                return
        except Exception as e:
            note(f"trying to stop him: {type(e).__name__} {e}")
        finally:
            try:
                cli.disconnect()
                cli.stop()
            except Exception:
                pass
        time.sleep(0.2)
    note("the main program died while he was moving, and he couldn't be reached to stop him")


def watch(line: socket.socket) -> None:
    """One program, until it says goodbye or dies."""
    moving, port, frames, said = False, 0, deque(maxlen=24), b""
    try:
        line.sendall(b"r")
        while True:
            more = line.recv(65536)
            if not more:
                break
            said += more
            while len(said) >= 3 and len(said) >= 3 + struct.unpack_from("<H", said, 1)[0]:
                kind, size = said[:1], struct.unpack_from("<H", said, 1)[0]
                what, said = said[3:3 + size], said[3 + size:]
                if kind == b"q":
                    return
                if kind == b"f":
                    port = struct.unpack_from("<H", what)[0] or port
                    frames.append(what[2:])
                else:
                    moving = kind == b"m"
    except OSError:  # the way a killed program's connection usually ends
        pass
    if moving:
        stop_him(port, list(frames))


def serve() -> None:
    import pycozmo  # noqa: F401  now, as it takes a second and there'd be no time later
    door = socket.socket()
    try:
        door.bind(("127.0.0.1", PORT))
    except OSError:
        return  # there's one already
    door.listen(4)
    door.settimeout(IDLE_S)
    while True:
        try:
            line, _ = door.accept()
        except TimeoutError:
            return
        with line:
            line.settimeout(None)
            watch(line)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        serve()
    elif "--start" in sys.argv:
        launch("--serve")
    else:
        print(__doc__)
