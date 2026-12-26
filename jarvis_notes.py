"""What the owner asks him to remember, and his lists. Spoken words only, kept in jarvis_notes.json on this PC.

Like the timers, these are handled here by fixed rules and Claude gets no tool for them. It is only shown what is kept, so nothing
in an email or message can add to it. Never pass any of it to the web, look or orders runs.

Try:  .venv\\Scripts\\python.exe jarvis_notes.py "add milk and eggs to my shopping list"     (nothing is saved)
"""

import json
import re
import sys
import threading
import time
from pathlib import Path

from owner import NAME

SAVED = Path(__file__).resolve().with_name("jarvis_notes.json")
MAX_NOTES, MAX_ITEMS, MAX_CHARS = 60, 60, 200
SECRET = re.compile(r"\b(pass\s?words?|pass\s?codes?|pin( number)?|(card|account|sort|security|door|alarm|login|access|unlock|bike lock|lock|gate) "
                    r"(numbers?|codes?)|iban|cvv|pps( number)?)\b", re.IGNORECASE)
POLITE = r"^\W*(?:(?:hey |ok(?:ay)? )?jarvis\W+)?(?:(?:and|also|then|ok(?:ay)?|so)\W+)?(?:(?:please|can you|could you|will you|would you|i need you to|i want you to)\W+)*"
KEEP = re.compile(POLITE + r"(?:remember|make a note|take a note|note down|note|don't forget)\b\W*(?:that|of|down)?\b\W*(.+)", re.IGNORECASE)
NOT_KEEP = re.compile(r"^(when|what|where|who|how|why|if|the time|me|us)\b", re.IGNORECASE)
FORGET = re.compile(POLITE + r"forget\b\W*(.+)", re.IGNORECASE)
LIST = r"(?:(?:my|the|our|a)\s+)?(?:([\w'-]+(?:\s[\w'-]+)?)\s+)?list"
ADD = re.compile(POLITE + r"(?:add|put|stick|pop|write)\s+(.+?)\s+(?:to|on|onto|in)\s+" + LIST + r"\b", re.IGNORECASE)
OFF = re.compile(POLITE + r"(?:take|cross|tick|remove|delete|scratch|strike|check)\s+(?:off\s+)?(.+?)\s+(?:off|from|on)\s+(?:of\s+)?" + LIST + r"\b", re.IGNORECASE)
CLEAR = re.compile(POLITE + r"(?:clear|empty|wipe|delete)\s+(?:out\s+)?" + LIST + r"\b", re.IGNORECASE)
READ = re.compile(r"\b(?:what(?:'s| is| do i have| have i got)|read(?: me| out)?|tell me|anything|show me)\b.*?\b(?:on |in )?" + LIST + r"\b", re.IGNORECASE)
BUY = re.compile(POLITE + r"what (?:do i|have i|did i)(?: still)? (?:need|got|have|want) to (?:buy|get (?:in|from) the shops?)\W*$", re.IGNORECASE)
UNDO = re.compile(POLITE + r"(?:undo (?:that|it)|put (?:that|it|them) back)\W*$", re.IGNORECASE)
SMALL = set("a an the my your to of on in at for is was are and that about it i you me with thing one".split())


def to_him(text: str) -> str:
    """His words turned round to say back to him: "my bike" to "your bike"."""
    turn = {"i'm": "you're", "i am": "you are", "i've": "you've", "i'll": "you'll", "i'd": "you'd", "my": "your", "mine": "yours",
            "myself": "yourself", "me": "you", "i": "you", "am": "are"}
    return re.sub(r"\b(i am|i'm|i've|i'll|i'd|myself|mine|my|me|am|i)\b", lambda m: turn[m[0].lower()], text, flags=re.IGNORECASE)


def stem(word: str) -> str:
    return re.sub(r"(ing|es|s|ed)$", "", word) if len(word) > 4 else word


def words(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))} - SMALL


def spoken(items: list[str]) -> str:
    items = [to_him(i) for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


class Notes:
    def __init__(self, path: Path | None = SAVED):
        self.path, self.lock, self.before = path, threading.Lock(), None
        self.latest = None, 0.0  # the list last talked about, and when, for "add oat milk to it"
        self.kept, self.lists = [], {}  # [when, what he said], name -> items
        self.read_at = None  # the file as it was when last read, as the phone app (jarvis_app.py) and his own program both change it
        self.fresh()

    def fresh(self) -> None:
        """Read the file again if the other program has changed it."""
        try:
            stamp = self.path.stat().st_mtime_ns if self.path else None
        except OSError:
            return
        if stamp == self.read_at:
            return
        path, self.read_at = self.path, stamp
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.kept = [[float(when), str(what)] for when, what in saved["kept"]]
            self.lists = {str(n): [str(i) for i in items] for n, items in saved["lists"].items()}
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            pass

    def change(self, kept: list, lists: dict) -> None:
        """Every change goes through here, so the last one can be undone. The file is swapped in whole."""
        self.before = self.kept, self.lists
        self.kept, self.lists = kept, {n: i for n, i in lists.items() if i}
        self.save()

    def save(self) -> None:
        if self.path:
            fresh = self.path.with_suffix(".new")
            fresh.write_text(json.dumps({"kept": self.kept, "lists": self.lists}, indent=1, ensure_ascii=False), encoding="utf-8")
            fresh.replace(self.path)
            self.read_at = self.path.stat().st_mtime_ns

    def which(self, name: str | None) -> str:
        """The list he means. "My list" is the to-do list."""
        name = re.sub(r"\W+", " ", (name or "").lower()).strip()
        name = re.sub(r"^(my|the|our)\b ?", "", name)
        if name in ("", "to do", "todo", "task", "tasks", "jobs", "job", "do", "2 do", "two do", "to do to do"):
            return "to-do"
        return {"groceries": "shopping", "grocery": "shopping", "food": "shopping"}.get(name, name)

    def about(self, name: str) -> str:
        self.latest = name, time.time()
        return name

    def hear(self, text: str) -> str | None:
        """What to answer, if this was about his notes or lists. None if it wasn't."""
        text = " ".join(text.replace("’", "'").split())
        with self.lock:
            self.fresh()
            return self.undo(text) or self.on_list(text) or self.remember(text) or self.forget(text)

    def undo(self, text: str) -> str | None:
        if not UNDO.match(text) or not self.before:
            return None
        (self.kept, self.lists), self.before = self.before, None
        self.save()
        return "Okay, that's back the way it was."

    def on_list(self, text: str) -> str | None:
        if self.latest[0] and time.time() - self.latest[1] < 120 and not re.search(r"\b(block|cube|charger)s?\b", text, re.IGNORECASE):
            text = re.sub(r"\b(to|on|onto|off|from) (it|there|that( one)?)(?=\W*(please\W*)?$)", lambda m: f"{m[1]} my {self.latest[0]} list", text, flags=re.IGNORECASE)
        if added := ADD.match(text):
            what, name = added[1].strip(" ,.\"'"), self.about(self.which(added[2]))
            if what.lower() in ("that", "it", "this", "them", "those"):
                return None  # Claude knows what "that" was, and will ask him to say it in full
            if SECRET.search(what) and re.search(r"\d", what):
                return "Better not. I don't keep codes or passwords."
            parts = [p.strip() for p in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", what)] if name == "shopping" else [what]
            had = self.lists.get(name, [])
            new = [p[:MAX_CHARS] for p in parts if p and p.lower() not in [h.lower() for h in had]]
            if not new:
                return f"That's already on your {name} list."
            if len(had) + len(new) > MAX_ITEMS:
                return f"Your {name} list is full. Take something off first."
            self.change(self.kept, {**self.lists, name: had + new})
            return f"Added {spoken(new)} to your {name} list."
        if off := OFF.match(text):
            name = self.about(self.which(off[2]))
            had = self.lists.get(name, [])
            if off[1].lower() in ("everything", "it all", "all of it"):
                return self.clear(name)
            best = max(had, key=lambda i: len(words(i) & words(off[1])), default=None)
            if best is None or not words(best) & words(off[1]):
                return f"I can't find that on your {name} list."
            self.change(self.kept, {**self.lists, name: [i for i in had if i != best]})
            left = len(had) - 1
            return f"Took off {to_him(best)}. " + (f"{left} left." if left else "That's the list done.")
        if clear := CLEAR.match(text):
            return self.clear(self.which(clear[1]))
        if BUY.search(text):
            text = "what's on my shopping list"
        if read := READ.search(text):
            asked = self.which(read[1])
            name = next((n for n in self.lists if n == asked), None)
            if name is None:
                if asked in ("to-do", "shopping"):
                    self.about(asked)
                    return f"Your {asked} list is empty."
                return None  # "what's on the guest list" may be something else entirely
            items = self.lists[self.about(name)]
            return f"On your {name} list: {spoken(items[:10])}" + (f", and {len(items) - 10} more." if len(items) > 10 else ".")
        return None

    # For the phone app's buttons.
    def show(self) -> dict:
        with self.lock:
            self.fresh()
            return {"lists": self.lists, "kept": self.kept}

    def put(self, name: str, item: str) -> None:
        with self.lock:
            self.fresh()
            had, item = self.lists.get(name, []), item[:MAX_CHARS]
            if len(had) < MAX_ITEMS and item.lower() not in [h.lower() for h in had] and not (SECRET.search(item) and re.search(r"\d", item)):
                self.change(self.kept, {**self.lists, name: had + [item]})

    def take_off(self, name: str, item: str) -> None:
        with self.lock:
            self.fresh()
            if item in self.lists.get(name, []):
                self.change(self.kept, {**self.lists, name: [i for i in self.lists[name] if i != item]})

    def clear(self, name: str) -> str:
        if not self.lists.get(name):
            return f"Your {name} list is already empty."
        count = len(self.lists[name])
        self.change(self.kept, {**self.lists, name: []})
        return f"Cleared {count} thing{'' if count == 1 else 's'} from your {name} list. Say undo that if you didn't mean it."

    def remember(self, text: str) -> str | None:
        found = KEEP.match(text)
        if not found or NOT_KEEP.match(found[1]) or re.match(r"\W*((do|did) (you|i)|(can|could) i) remember\b", text, re.IGNORECASE):
            return None
        what = found[1].strip(" ,.!?\"'")[:MAX_CHARS]
        if len(words(what)) < 1 or what.lower() in ("it", "that", "this", "about it", "about that"):
            return None
        if SECRET.search(what) or re.search(r"\b(code|combination|login)\b", what, re.IGNORECASE) and re.search(r"\d", what):
            return "Better not. I don't keep codes or passwords, so put that in your password manager."
        if re.match(r"to\s+\w", what, re.IGNORECASE):  # "remember to ring the bank" is a job
            return self.on_list(f"add {what[3:]} to my list")
        if len(self.kept) >= MAX_NOTES:
            return "My memory's full. Tell me something to forget first."
        self.change(self.kept + [[time.time(), what]], self.lists)
        return f"Okay, I'll remember that {to_him(what)}."

    def forget(self, text: str) -> str | None:
        found = FORGET.match(text)
        if not found:
            return None
        what = re.sub(r"^(about|that|what i (said|told you) about)\b\W*", "", found[1].strip(" ,.!"), flags=re.IGNORECASE)
        if re.fullmatch(r"(everything|all of it|it all)( (you know|you remember|i (said|told you)))?", what, re.IGNORECASE):
            return "I won't drop everything at once. Tell me which thing to forget."
        if re.fullmatch(r"(the )?last (thing|one)( i (said|told you))?", what, re.IGNORECASE) and self.kept:
            best = self.kept[-1]
        else:
            if not words(what):
                return None  # "forget it"
            best = max(self.kept, key=lambda k: len(words(k[1]) & words(what)), default=None)
            if best is None or len(words(best[1]) & words(what)) * 2 < len(words(what)):
                return "I don't think I was keeping anything about that."
        self.change([k for k in self.kept if k is not best], self.lists)
        return f"Forgotten: {to_him(best[1])}."

    def for_claude(self) -> str:
        """What the main Claude run is shown. Never for the web, look or orders runs."""
        self.fresh()
        told = []
        if self.kept:
            told.append(f"Things {NAME} asked you to remember, in his words:\n" + "\n".join(
                f"- {what} (said {time.strftime('%d %B %Y', time.localtime(when))})" for when, what in self.kept))
        if self.lists:
            told.append("His lists: " + "; ".join(f"{name}: {', '.join(items)}" for name, items in self.lists.items()))
        return "\n".join(told)


if __name__ == "__main__":
    print(Notes(None).hear(" ".join(sys.argv[1:])) or "Nothing here for that.")
