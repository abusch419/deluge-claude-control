"""Stops Claude's Deluge tools from breaking the player's rules.

install.py makes the USB tools call before_call() for every message and before_upload() for every
file, so no script can skip the checks by forgetting them.

  rules_guard.py stop    end every running script at its next message, and stop the Deluge
  rules_guard.py go      let scripts run again
"""
import json
import os
import sys
import time

import song_check
from song_check import HOME

STOP = os.path.join(HOME, "STOP")
PASS_LIFETIME = 15 * 60
# File traffic makes no sound, and cutting a file copy short would leave a broken song on the card.
SILENT = {"session", "ping", "open", "read", "write", "close", "dir", "getState", "getSong", "getNotes", "getLeds",
          "getPads"}


class Blocked(SystemExit):
    def __init__(self, why):
        super().__init__(f"BLOCKED: {why}")


def player_asked(what):
    """PLAYER_ASKED="their words" lets one command through. Every use is logged."""
    words = os.environ.get("PLAYER_ASKED", "").strip()
    if not words:
        return False
    os.makedirs(HOME, exist_ok=True)
    with open(os.path.join(HOME, "overrides.log"), "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "what": what, "words": words}) + "\n")
    return True


def is_song(path):
    p = path.upper().removeprefix("0:").lstrip("/")
    return p.startswith("SONGS/") and p.endswith(".XML")


def before_call(d, cmd):
    name = next(iter(cmd))
    args = cmd[name] or {}
    if name in SILENT:
        return
    # Letting go of a held button must always work, or it stays down.
    if os.path.exists(STOP) and not args.get("up") and not os.environ.get("DELUGE_GUARD_STOPPING"):
        raise Blocked("the player said stop. Run 'rules_guard.py go' once they want you back on it")
    if name == "loadSong" and d.call({"getState": {}}).get("play"):
        raise Blocked("the Deluge is playing, and loading now can hang it. Stop it first, then load")
    if name == "pad" and args.get("x", 0) != 16 and not args.get("up"):
        st = d.call({"getState": {}})
        # In the song view and the arranger the main pads launch and place clips. In a clip they sound notes.
        if st.get("play") and st.get("root") not in ("session", "arranger") and not player_asked(f"pad {args}"):
            raise Blocked("the Deluge is playing, and pads in a clip sound out loud. Use writeNotes, or stop first")
    if name == "saveSong" and not args.get("overwrite") and not player_asked(f"new song {args.get('path')}"):
        raise Blocked("that makes another song file. One file per track: save over the current one")


def before_upload(local, remote, overwrite):
    if not is_song(remote):
        return
    if not overwrite and not player_asked(f"new song {remote}"):
        raise Blocked("that makes another song file. One file per track: save over the current one")
    path = os.path.join(HOME, "passes", song_check.sha(local) + ".json")
    if not os.path.exists(path):
        raise Blocked(f"run song_check.py on {local} first")
    with open(path) as f:
        if time.time() - json.load(f)["time"] > PASS_LIFETIME:
            raise Blocked("that check is over 15 minutes old. Fetch the song again, in case the player changed it")


def stop():
    os.makedirs(HOME, exist_ok=True)
    open(STOP, "w").close()
    os.environ["DELUGE_GUARD_STOPPING"] = "1"
    from upload import Deluge
    d = Deluge()
    try:
        if d.call({"getState": {}}).get("play"):
            d.call({"press": {"button": "PLAY"}})
            print("Deluge stopped")
        else:
            print("Deluge was already stopped")
    finally:
        d.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        stop()
    elif sys.argv[1:] == ["go"]:
        if os.path.exists(STOP):
            os.remove(STOP)
        print("scripts can run again")
    else:
        sys.exit(__doc__)
