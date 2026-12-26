"""Claude started while the owner is still talking, so an answer comes 2 to 3 s sooner. It sees nothing until the question is sent.

Also notices when the Blackboard login has expired. The extension then tries for a minute to sign itself in, on every question
(measured), so it's left out until he signs in again or OUT_S has passed.
"""

import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from jarvis_tools import claude_args, claude_env

KEEP_S = 60  # a started one that nobody used is let go after this
OUT_S = 6 * 3600
NOTE = Path(__file__).resolve().with_name("blackboard_out.json")
SESSION = Path.home() / ".blackboard-mcp"  # its saved login changes when he signs in


def session_time() -> float:
    """When Blackboard's saved login last changed. Only its date is read."""
    try:
        return max(f.stat().st_mtime for f in SESSION.glob("*session*.json"))
    except (OSError, ValueError):
        return 0.0


def signed_out(path: Path = NOTE) -> str | None:
    """The time Blackboard was found signed out, or None if it's worth asking it."""
    try:
        note = json.loads(path.read_text(encoding="utf-8"))
        if note["login"] == session_time() and time.time() - note["at"] < OUT_S:
            return time.strftime("%H:%M", time.localtime(note["at"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def read_events(out: str) -> tuple[str | None, bool]:
    """Claude's answer (None if it failed), and whether Blackboard said it is signed out."""
    answer, out_now = None, False
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result" and not event.get("is_error"):
            answer = event.get("result", "")
        elif event.get("type") == "user" and isinstance(event.get("message", {}).get("content"), list):
            for part in event["message"]["content"]:
                if isinstance(part, dict) and part.get("type") == "tool_result":
                    text = json.dumps(part.get("content")).replace("\\", "").replace(" ", "")
                    out_now = out_now or '"signedInAs":null' in text and "Notsignedin" in text
    return answer, out_now


class Ready:
    """One kind of Claude run, started ahead. args() gives its tool limits, fixed at the moment it starts."""

    def __init__(self, model: str, system: str, args):
        self.model, self.system, self.args = model, system, args
        self.lock, self.waiting = threading.Lock(), None  # (process, its folder, when)

    def start(self, claude: str):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        run = subprocess.Popen(
            [claude, "-p", "--model", self.model, "--no-session-persistence", "--verbose", "--input-format", "stream-json",
             "--output-format", "stream-json", "--system-prompt", self.system, *self.args()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=folder.name, env=claude_env(),
            text=True, encoding="utf-8", errors="replace")
        return run, folder, time.monotonic()

    def warm(self, claude: str) -> None:
        """Have one ready. Quick, and never raises: ask() starts its own if this failed."""
        with self.lock:
            if self.waiting and self.waiting[0].poll() is None and time.monotonic() - self.waiting[2] < KEEP_S / 2:
                return
            old, self.waiting = self.waiting, None
            try:
                self.waiting = self.start(claude)
                timer = threading.Timer(KEEP_S, self.drop, (self.waiting,))
                timer.daemon = True
                timer.start()
            except OSError:
                pass
        self.end(old)

    def drop(self, which=None) -> None:
        """Let go of the one waiting (or only that one, if it's still waiting)."""
        with self.lock:
            if which is not None and self.waiting is not which:
                return
            old, self.waiting = self.waiting, None
        self.end(old)

    @staticmethod
    def end(old) -> None:
        if not old:
            return

        def close() -> None:
            run, folder, _ = old
            try:
                run.communicate(timeout=10)  # with nothing asked it ends by itself, and its helpers with it
            except (OSError, ValueError, subprocess.TimeoutExpired):
                run.kill()
                run.wait()
            folder.cleanup()
        threading.Thread(target=close, daemon=True).start()

    def ask(self, claude: str, prompt: str, timeout: float, files: list[dict] = ()) -> str:
        """files: what jarvis_files.blocks() made of any the owner attached in the app."""
        with self.lock:
            got, self.waiting = self.waiting, None
        if got and got[0].poll() is not None:
            self.end(got)
            got = None
        run, folder, _ = got or self.start(claude)
        message = {"type": "user", "message": {"role": "user", "content": [*files, {"type": "text", "text": prompt}]}}
        try:
            out, _ = run.communicate(json.dumps(message) + "\n", timeout=timeout)
        except subprocess.TimeoutExpired:
            run.kill()
            run.communicate()
            raise
        finally:
            folder.cleanup()
        answer, out_now = read_events(out)
        if out_now:
            NOTE.write_text(json.dumps({"at": time.time(), "login": session_time()}), encoding="utf-8")
        if answer is None:
            raise RuntimeError(out.strip()[-300:] or "Claude gave no answer")
        return answer.strip()


def main_args() -> list[str]:
    """The read-only tools, without Blackboard while it's signed out."""
    return claude_args(blackboard=signed_out() is None)
