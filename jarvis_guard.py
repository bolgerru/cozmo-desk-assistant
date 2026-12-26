"""PreToolUse hook for jarvis_actions.py: allow only the exact call the owner approved, once.

Usage: jarvis_guard.py <approved.json>, with the hook's JSON on stdin. Exit 0 allows, exit 2 blocks.
"""

import json
import os
import sys
from pathlib import Path


def guard(ticket: Path) -> int:
    try:
        call = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        used = ticket.with_suffix(".used")
        os.rename(ticket, used)  # single use: a second call finds no ticket
        approved = json.loads(used.read_text(encoding="utf-8"))
        if call["tool_name"] == approved["tool"] and call["tool_input"] == approved["args"]:
            return 0
        reason = "This is not the approved action."
    except Exception as e:
        reason = f"No approval for this: {type(e).__name__}"
    print(reason, file=sys.stderr)
    return 2



if __name__ == "__main__":
    sys.exit(guard(Path(sys.argv[1])) if len(sys.argv) == 2 else 2)
