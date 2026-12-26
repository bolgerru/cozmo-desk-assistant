"""What the voice helper may use while answering: a fixed list of read-only lookups.

Changes go through jarvis_actions.py instead, one approved call at a time.

Two layers: ALLOWED tools run without asking and everything else is refused (dontAsk), and known
write tools and unrelated services are removed so Claude never even sees them.
Ask the owner before adding anything to ALLOWED. Never pair these with web access: a hostile email
or message could then try to leak private information. Web questions go to a separate run (web_args)
that has web search and nothing else.

Check:  .venv\\Scripts\\python.exe jarvis_tools.py    (exit 0 if only ALLOWED tools are visible)
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

GMAIL = "mcp__claude_ai_Gmail__"
CALENDAR = "mcp__claude_ai_Google_Calendar__"
WHATSAPP = "mcp__whatsapp__"
BLACKBOARD = "mcp__blackboard__"

ALLOWED = (
    [GMAIL + t for t in ("search_threads", "get_thread", "get_message")]
    + [CALENDAR + t for t in ("list_calendars", "list_events", "search_events", "get_event")]
    + [WHATSAPP + t for t in ("bridge_status", "list_chats", "list_messages", "search_messages",
                              "recent_messages", "listen_voice", "view_photo", "list_drafts")]
    + [BLACKBOARD + t for t in ("blackboard_status", "get_due_items", "get_announcements", "get_grades",
                                "get_timetable", "list_courses", "list_course_content", "get_content_item",
                                "find_deadline_text")]
)

REMOVED = (
    [GMAIL + t for t in (
        "apply_sensitive_message_label", "apply_sensitive_thread_label", "create_draft", "create_label",
        "delete_draft", "delete_label", "download_gmail_attachment", "forward", "get_draft", "label_message",
        "label_thread", "list_drafts", "list_labels", "mark_message_spam", "mark_thread_spam", "reply",
        "send_message", "trash_message", "trash_thread", "unlabel_message", "unlabel_thread",
        "unmark_message_spam", "unmark_thread_spam", "untrash_message", "untrash_thread", "update_draft",
        "update_label", "update_message_labels")]
    + [CALENDAR + t for t in ("create_event", "delete_event", "respond_to_event", "suggest_time", "update_event")]
    + [WHATSAPP + t for t in ("note_to_self", "queue_message")]
    + [BLACKBOARD + t for t in (
        "blackboard_api_get", "blackboard_guide", "blackboard_login", "extract_images",
        "get_tracker_page", "save_settings", "scan_blackboard",
        "scan_status", "verify_tracker")]
    + ["mcp__claude_ai_Higgsfield", "mcp__claude_ai_Google_Drive", "mcp__claude_ai_Claude_Docs",
       "mcp__claude_ai_Microsoft_365"]
)


def blackboard_server() -> Path | None:
    """The Blackboard extension installed in the Claude desktop app."""
    base = Path(os.environ["LOCALAPPDATA"]) / "Claude-Data"
    found = sorted(base.glob("*/Claude Extensions/*blackboard-mcp/src/server.mjs"))
    return found[0] if found else None


def claude_env() -> dict:
    """Without an API key set, Claude Code uses the Pro login, never paid API credit."""
    return {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}


def claude_args(only: str | list[str] | None = None, blackboard: bool = True) -> list[str]:
    """Tool limits for a Claude run: the read-only list, or just the one tool named, or those. Blackboard can be left out."""
    allowed = [only] if isinstance(only, str) else [t for t in ALLOWED if t in only] if only else [t for t in ALLOWED if blackboard or not t.startswith(BLACKBOARD)]
    removed = [t for t in ALLOWED + REMOVED if t not in allowed]
    args = ["--tools", "", "--setting-sources", "user", "--permission-mode", "dontAsk",
            "--allowedTools", ",".join(allowed), "--disallowedTools", ",".join(removed)]
    server = blackboard_server() if blackboard else None
    if server:
        args += ["--mcp-config", json.dumps(
            {"mcpServers": {"blackboard": {"command": "node", "args": [str(server)]}}})]
    return args


def web_args() -> list[str]:
    """Tool limits for looking something up on the web: search only, with none of the owner's services."""
    return ["--tools", "WebSearch", "--setting-sources", "", "--permission-mode", "dontAsk",
            "--allowedTools", "WebSearch", "--disallowedTools", ",".join(ALLOWED + REMOVED),
            "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {}})]


def no_tools_args() -> list[str]:
    """For jarvis_orders.py: no tools at all."""
    return ["--tools", "", "--setting-sources", "", "--permission-mode", "dontAsk",
            "--disallowedTools", ",".join(ALLOWED + REMOVED),
            "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {}})]


def tools_seen(args: list[str]) -> set[str] | None:
    """The tools Claude really gets with these limits."""
    from cozmo_listen import find_claude
    with tempfile.TemporaryDirectory() as empty:
        out = subprocess.run(
            [find_claude(), "-p", "--model", "haiku", "--no-session-persistence", "--verbose",
             "--output-format", "stream-json", *args],
            input="Reply ok", cwd=empty, env=claude_env(), capture_output=True, text=True, encoding="utf-8", timeout=75)
    init = next((d for d in map(json.loads, out.stdout.splitlines()) if d.get("subtype") == "init"), None)
    if not init:
        print("FAIL: Claude didn't start.", out.stderr[:300])
        return None
    return set(init["tools"])


def main() -> int:
    seen, web = tools_seen(claude_args()), tools_seen(web_args())
    orders = tools_seen(no_tools_args())
    if seen is None or web is None or orders is None:
        return 1
    print("Orders run:", "no tools" if not orders else f"UNEXPECTED: {sorted(orders)}")
    print("Web run:", "search only" if web == {"WebSearch"} else f"UNEXPECTED: {sorted(web)}")
    for name in sorted(seen - set(ALLOWED)):
        print("UNEXPECTED:", name)
    for name in sorted(set(ALLOWED) - seen):
        print("MISSING:", name)
    print(f"{len(seen & set(ALLOWED))} of {len(ALLOWED)} read-only tools available.")
    return 0 if seen == set(ALLOWED) and web == {"WebSearch"} and not orders else 1


if __name__ == "__main__":
    sys.exit(main())
