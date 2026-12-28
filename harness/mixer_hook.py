"""Claude Code hook (PreToolUse, Bash): no mixer scripts while the Deluge plays.

The mixer scripts talk to the QU-16 directly, so rules_guard.py never sees them. This asks the Deluge
whether it's playing first. If the Deluge doesn't answer, the command goes through.
"""
import json
import os
import re
import subprocess
import sys

SCRIPTS = r"\b(phones|mixmute|snare_throw|echo_mode|tails|space|conduct|zoom_to_phones|mix_to_zoom)\.py\b"


def playing(state_command):
    try:
        out = subprocess.run(state_command, capture_output=True, text=True, timeout=8).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.startswith("playing") for line in out.splitlines())


def main():
    event = json.load(sys.stdin)
    command = (event.get("tool_input") or {}).get("command", "")
    if event.get("tool_name") != "Bash" or not re.search(SCRIPTS, command) or "PLAYER_ASKED=" in command:
        return 0
    deluge = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deluge.py")
    if playing([sys.executable, deluge, "state"]):
        print("BLOCKED: the player is playing. Don't touch the mixer until the Deluge stops. If the player asked for this "
              "change, put PLAYER_ASKED=\"their words\" in front of the command.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
