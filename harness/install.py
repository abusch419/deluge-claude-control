"""Turn the blocks on or off in a folder that has the Deluge tools (deluge.py and tools/upload.py).

  install.py FOLDER          show what would change
  install.py FOLDER --on     turn on
  install.py FOLDER --off    turn off
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ("rules_guard.py", "song_check.py", "mixer_hook.py")
MARK = "  # music harness"
LINES = (("    def call(self, cmd, data=None):\n", f"        __import__('rules_guard').before_call(self, cmd){MARK}\n"),
         ("def upload(local, remote, overwrite=False):\n",
          f"    __import__('rules_guard').before_upload(local, remote, overwrite){MARK}\n"))


def turned_off(text):
    return "".join(line for line in text.splitlines(True) if not line.endswith(MARK + "\n"))


def turned_on(text):
    text = turned_off(text)
    for anchor, line in LINES:
        if text.count(anchor) != 1:
            sys.exit(f"tools/upload.py has changed, can't find: {anchor.strip()}")
        text = text.replace(anchor, anchor + line)
    return text


def main(argv):
    if len(argv) not in (1, 2) or argv[1:] not in ([], ["--on"], ["--off"]):
        sys.exit(__doc__)
    tools = os.path.join(argv[0], "tools")
    target = os.path.join(tools, "upload.py")
    with open(target) as f:
        text = f.read()
    new = turned_off(text) if argv[1:] == ["--off"] else turned_on(text)
    if argv[1:] == []:
        print(f"would add {len(LINES)} lines to {target} and copy {', '.join(FILES)} into {tools}")
        return
    if argv[1] == "--on":
        for name in FILES:
            there = os.path.join(tools, name)
            if os.path.exists(there) and MARK not in text:
                sys.exit(f"{there} is already there and isn't ours, not replacing it")
        for name in FILES:
            shutil.copyfile(os.path.join(HERE, name), os.path.join(tools, name))
    with open(target, "w") as f:
        f.write(new)
    print("on" if argv[1] == "--on" else "off")


if __name__ == "__main__":
    main(sys.argv[1:])
