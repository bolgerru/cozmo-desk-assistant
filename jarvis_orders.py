"""Turns what the owner says into moves for Cozmo, using AI, so new orders need no new code.

A separate Claude run does this. It has no tools at all and is given only the owner's spoken words and where Cozmo is:
never emails, messages, web pages or the main Claude's answers. Whatever it replies is checked here against a short list
of moves, with limits, and cozmo_alive.py drives them inside the desk fence with every safety stop on. So the worst a
misheard order can do is a harmless move. Ask the owner before adding a kind of move.

Try:  .venv\\Scripts\\python.exe jarvis_orders.py "come here and do a spin"     (prints the plan, moves nothing)
"""

import json
import re
import sys
import time
from collections import deque

from jarvis_ready import Ready
from jarvis_tools import no_tools_args
from owner import NAME, fill

MODEL = "haiku"
TIMEOUT_S = 25
MAX_MOVES = 6
MEMORY_S = 300

# Each move, and the limits on its number, if it has one.
MOVES = {
    "go": None, "come_here": None, "forward": (1, 40), "back": (1, 10), "turn": (-360, 360), "face_me": None,
    "nod": None, "shake_head": None, "look_up": None, "look_down": None, "lift": None, "wiggle": None, "dance": None,
    "find_block": None, "find_blocks": None, "push_block": (1, 15), "pick_up": None, "put_down": None, "stack": None, "unstack": None, "roll_block": None, "bring_in": None, "play": None, "wait": (1, 20),
    "stay": None, "keep_looking": None, "carry_on": None, "home": None, "out": None,
}
WHICH = {"find_block", "pick_up", "stack", "roll_block", "bring_in"}  # these may name a block by its number
GAMES = {"peekaboo", "sneak", "patrol", "guard", "compare", "nudge", "weights", "chinups", "deliver", "flip", "build", "doughnut", "eight", "sprint"}  # block_games.py
LAST = {"stay", "keep_looking", "carry_on", "home", "out"}  # these decide what he does next, so they end a plan
# Clearly questions, so not worth asking about. "Can you", "could you" and "will you" may be orders.
QUESTION = re.compile(r"\W*(what|who|whose|when(?! (you|he|it|they|that|those|the)\b)|why|how|which|is|are|am|do i|does|did|have|has|tell me|read|email|text|"
                      r"message|remind|add|book|send|reply|any)\b", re.IGNORECASE)

# About his screen, which the Claude that answers him draws on. This one took "draw a boat on your face" for a wiggle
ON_SCREEN = re.compile(r"\b(draw|sketch)\b|\b(show|write|put|display|spell)\b.*\b(faces?|screen|display|smiley|picture|word|name)\b", re.IGNORECASE)

# Exercises asked for by name, done at once and by rule: the small Claude took "do some chin-ups" for picking a block up.
EXERCISES = (
    ("chinups", "chin-ups", r"(chin|pull|chen|gin) ?ups?"),
    ("weights", "weights", r"weights?|weight ?lift(ing|s)?|lift(ing)? (some |your )?weights|curls"),
    ("sprint", "a sprint", r"sprints?"),
    ("doughnut", "a doughnut", r"(doughnut|donut)s?"),
    ("eight", "a figure of eight", r"figures? (of )?(eights?|8s?)"),
)
ASKED = (r"(((can|could|will|would) you|please|okay|ok|now|and|then|go on|let's|let me see|show me|jarvis|hey|go) )*"
         r"((do|try|start|doing|go|have|give me) )?((and|do|a go at|on with) )?((another|some more|some|more|a few|few|a|an|your|the|\d+|two|three|five|ten|set of|couple of) )*"
         r"({})( (again|please|now|for me|for us|jarvis|then|thanks|exercises?|on (the |a )?(block|cube)))*")


def exercise(heard: str) -> dict | None:
    """The plan for "do some chin-ups" and the like. Only short, direct ones: "don't do chin-ups" and "how many chin-ups" aren't."""
    text = " ".join(re.findall(r"[a-z0-9']+", heard.lower().replace("\u2019", "'")))
    for game, said, words in EXERCISES:
        if re.fullmatch(ASKED.format(words), text):
            return {"moves": [{"do": "play", "game": game}], "say": f"Okay, {said}."}
    return None


SYSTEM = fill("""You turn what OWNER says to Cozmo, his small desk robot, into moves. Reply with JSON only, no other words.

If it isn't asking Cozmo himself to move or do something physical (a question, a chat, email, calendar, messages, a
reminder, anything to look up, or asking what he can see), reply {"moves": null}. If unsure, reply {"moves": null}.
What OWNER himself is doing or going to do (skiing, going out, eating) isn't for Cozmo either: {"moves": null}.
A name, a place, a time, a yes or a no by itself is an answer to something, not an order: {"moves": null}.
Otherwise reply {"moves": [...], "say": "..."}: up to six moves in order, and a short plain spoken line, with no jokes or cute remarks (under 12 words,
plain English, never the word Jarvis). He speaks it before he starts, so never say something is done, held or found.
The line about blocks is what he really knows. Go by it, not by what was said earlier. If OWNER says it's wrong, believe
OWNER: "pick it up" always means pick_up, and he checks for himself.

Moves:
{"do":"go","out":cm,"right":cm} drive to a spot on the desk map
{"do":"come_here"} drive as near to OWNER as he can and face him
{"do":"forward","cm":n} or {"do":"back","cm":n} straight on, or a little backwards (10 at most)
{"do":"turn","degrees":n} on the spot; positive is to his own left; a spin is 360
{"do":"face_me"} turn to OWNER    {"do":"nod"} {"do":"shake_head"} {"do":"look_up"} {"do":"look_down"}
{"do":"lift"} raise and lower his arms    {"do":"wiggle"} {"do":"dance"}
{"do":"find_blocks"} find all his blocks (he has two or three, and lifts them as weights): he searches everywhere by himself, so never add turns to help him look
{"do":"find_block"} find one and drive up to it    {"do":"push_block","cm":n} find it and push it
{"do":"pick_up"} find a block and lift it up    {"do":"put_down"} put it back on the desk
{"do":"bring_in"} carry a block to the middle of his area and put it down there. Also for "bring a block to the charger" or near it, as right beside
it the block would shut him in: then say it's going as near as he can still get past
{"do":"roll_block"} tip a block over towards himself with his lift: rotate, roll, flip or tip the block all mean this
{"do":"stack"} put the block he holds on the other one ("put it on that block"). It picks one up first if he isn't holding one,
so don't add pick_up
{"do":"unstack"} take the top block off his stack and hold it. Add put_down if OWNER wants it on the desk
{"do":"play"} play a game by himself with a spare block. If OWNER names one, add "game": peekaboo, sneak (creep up on it),
patrol (circle round it), guard, compare (look from one block to the other and pick one), nudge, weights (lift it up and down), chinups (hang on to it and pull his own front up), deliver
(carry it somewhere), flip, build (stack two loose blocks), doughnut (drive in a circle), eight (a figure of eight) or
sprint (race there and back against his own record). "Do some chin-ups", "do your weights" and the like are always play with that game, never pick_up
The blocks are numbered 1 to 3. If OWNER names one, add "block":n to find_block, pick_up, roll_block or stack (for stack it's the
one underneath). To put block 1 on block 2: {"do":"pick_up","block":1}, {"do":"stack","block":2}. Leave "block" out otherwise.
He finds blocks by himself, so never add go before pick_up, stack or roll_block.
To move a block somewhere: pick_up, then go (or turn), then put_down.
{"do":"wait","seconds":n}
Only as the last move: {"do":"stay"} stay put, {"do":"keep_looking"} keep watching OWNER's face, {"do":"carry_on"} go back
to wandering, {"do":"home"} park on his charger, {"do":"out"} leave the charger.

The map, in cm: "out" is the distance from the front of the charger towards OWNER, "right" is to OWNER's right as he
sits facing the charger (his left is negative). Cozmo's middle can be at out 14 to 34 and right 6 down to -24; but
right below -6 needs out of at least 25, because the monitor is there. The mouse pad is past right -32. The front edge
of the desk is at out 41 and the right edge at right 13. OWNER sits past the front edge, at about right -30.
"Left", "right" and "over there" for places mean OWNER's left and right. "Turn left" means Cozmo's own left.
He can't leave this area or climb. If asked to, do the nearest sensible thing or say so in "say" with
"moves": [].""")


class Interpreter:
    """Remembers the last few orders, so "a bit more" or "the other way" makes sense."""

    def __init__(self):
        self.recent = deque(maxlen=4)
        self.ready = Ready(MODEL, SYSTEM, no_tools_args)  # can be started while he is still talking

    def plan(self, claude: str, heard: str, place: str) -> dict | None:
        """The checked plan for what was heard, or None if it isn't an order."""
        if QUESTION.match(heard) or ON_SCREEN.search(heard):
            return None
        plan = exercise(heard)
        if plan:
            self.recent.append((time.monotonic(), heard, plan))
            return plan
        while self.recent and time.monotonic() - self.recent[0][0] > MEMORY_S:
            self.recent.popleft()
        past = "".join(f"Earlier he said: {h}\nYou replied: {json.dumps(p)}\n" for _, h, p in self.recent)
        try:
            plan = check(self.ready.ask(claude, f"{place}\n{past}He says now (from speech recognition, may have small mistakes): {heard}", TIMEOUT_S))
        except RuntimeError:
            plan = None
        if plan:
            self.recent.append((time.monotonic(), heard, plan))
        return plan


def number(value, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError("not a number")
    return float(max(low, min(high, value)))


def check(reply: str, extra: tuple = ()) -> dict | None:
    """Only known moves with sensible numbers get through. Anything odd means no order at all. extra: more moves, for the command line only."""
    try:
        found = re.search(r"\{.*\}", reply, re.DOTALL)
        plan = json.loads(found.group(0))
        if not isinstance(plan.get("moves"), list):
            return None
        moves = []
        for move in plan["moves"][:MAX_MOVES]:
            do = move["do"]
            limits = None if do in extra else MOVES[do]
            clean = {"do": do}
            if do == "go":
                clean.update(out=number(move["out"], 0, 45), right=number(move["right"], -35, 15))
            elif limits:
                name = {"turn": "degrees", "wait": "seconds"}.get(do, "cm")
                clean[name] = number(move[name], *limits)
            if do in WHICH and move.get("block") in (1, 2, 3) and not isinstance(move["block"], bool):
                clean["block"] = int(move["block"])
            if do == "play" and move.get("game") in GAMES:
                clean["game"] = move["game"]
            moves.append(clean)
            if do in LAST:
                break
        say = plan.get("say")
        say = " ".join(re.sub(r"[^\w\s.,!?'-]", "", say).split())[:120] if isinstance(say, str) else ""
        return {"moves": moves, "say": re.sub(r"jarvis", "", say, flags=re.IGNORECASE).strip() or "Okay."}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


if __name__ == "__main__":
    from cozmo_listen import find_claude
    start = time.monotonic()
    print(Interpreter().plan(find_claude(), " ".join(sys.argv[1:]), f"Cozmo is at out 17, right 0, facing {NAME}."),
          f"{time.monotonic() - start:.1f} s")
