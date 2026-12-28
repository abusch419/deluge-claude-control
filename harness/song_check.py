"""Compare a changed Deluge song with the copy it was made from, before it goes on the card.

Refuses the song if a track nobody asked about changed, a track is empty, the order or colors are
off, or a sound on the "never" list came in. A pass is recorded, and rules_guard.py only lets songs with
a fresh pass onto the card. The "before" copy is backed up on the laptop every time.

  song_check.py BEFORE.XML AFTER.XML --asked "Vocal guitar" --asked "Lead 2"
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter

HOME = os.environ.get("DELUGE_HARNESS_HOME", os.path.expanduser("~/.deluge-harness"))

# Rows count from the bottom of the pads, so the last track in the file is the top one.
ORDER = {"drums": 0, "bass": 1, "pad": 2, "lead": 2, "guitar": 3, "vocal": 4}
HUES = {"drums": 2, "guitar": 14, "lead": 32, "vocal": 64, "bass": 128, "pad": 160}
COLOUR_SLACK = 10
# First match wins, so "Vocal guitar" is a guitar.
WORDS = (("guitar", "guitar"), ("vocal|vox|voice", "vocal"), ("drum|fill|perc|kit", "drums"), ("bass", "bass"),
         ("lead", "lead"), ("pad|swell|harp|strings|organ|clav|piano", "pad"))
# How the song is being looked at, not how it sounds.
VIEW = {"colour", "colourOffset", "selected", "beingEdited", "preview", "previewNumPads", "inArrangementView",
        "arrangementAutoScrollOn", "affectEntire", "activeModFunction", "modFXCurrentParam", "currentFilterType",
        "sessionLayout", "songGridScrollX", "songGridScrollY", "xScroll", "xZoom", "yScroll", "yScrollKeyboard"}
VIEW_PREFIXES = ("xScroll", "xZoom", "yScroll")


def config():
    path = os.path.join(HOME, "config.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def plain(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def read_song(path):
    """The Deluge writes two things that aren't valid XML: MIDI tracks use bare numbers as names, and & isn't escaped."""
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        text = f.read()
    text = re.sub(r'(?<=\s)(\d+)(?==")', r"cc\1", text)
    text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)", "&amp;", text)
    return ET.fromstring(text.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))


def is_view(name):
    return name in VIEW or name.startswith(VIEW_PREFIXES)


def canonical(e, skip=()):
    attrs = sorted((k, v) for k, v in e.attrib.items() if not is_view(k) and k not in skip)
    return (e.tag, attrs, (e.text or "").strip(), [canonical(c) for c in e])


def digest(value):
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def output_name(e):
    if e.tag == "audioTrack":
        return e.get("name", "")
    if e.get("presetName") is not None:
        return e.get("presetName")
    if e.get("presetSlot") is not None:
        return f"{e.tag} {e.get('presetSlot')}"
    return f"{e.tag} channel {int(e.get('channel', 0)) + 1}"


def output_key(e):
    if e.tag == "audioTrack":
        return ("audio", e.get("name", ""))
    if e.tag in ("sound", "kit"):
        return (e.tag, e.get("presetFolder", ""), e.get("presetName") or e.get("presetSlot", ""))
    return (e.tag, e.get("channel", ""), e.get("suffix") or e.get("subChannel") or "")


def clip_owner(clip, tracks):
    """The track a clip plays on, matched the way the Deluge does it on load."""
    if clip.tag == "audioClip":
        wanted = [t for t in tracks if t.key == ("audio", clip.get("trackName", ""))]
    elif clip.get("instrumentPresetName") is not None or clip.get("instrumentPresetSlot") is not None:
        tag = "kit" if clip.find("kitParams") is not None else "sound"
        name = clip.get("instrumentPresetName") or clip.get("instrumentPresetSlot")
        wanted = [t for t in tracks if t.key == (tag, clip.get("instrumentPresetFolder", ""), name)]
    else:
        tag, channel = next(((t, clip.get(a)) for a, t in (("midiChannel", "midi"), ("cvChannel", "cvChannel"))
                             if clip.get(a) is not None), (None, None))
        wanted = [t for t in tracks if t.key[0] == tag and t.key[1] == channel]
    return wanted[0] if len(wanted) == 1 else None


def clip_notes(clip):
    out = []
    for row in clip.iter("noteRow"):
        if any(k.startswith("noteData") and len(v) > 2 for k, v in row.attrib.items()):
            out.append(row)
    return out


def clip_is_empty(clip):
    if clip.tag == "audioClip":
        return not clip.get("filePath")
    return not clip_notes(clip)


class Track:
    def __init__(self, e):
        self.e, self.name, self.key, self.clips = e, output_name(e), output_key(e), []

    def files(self):
        parts = [self.e] + self.clips
        return {v for p in parts for x in p.iter() for k, v in x.attrib.items() if k in ("fileName", "filePath") and v}


class Song:
    def __init__(self, path):
        self.root = read_song(path)
        if self.root.tag != "song":
            raise ValueError(f"{path} is not a Deluge song")
        self.tracks = [Track(e) for e in self.root.find("instruments")]
        self.session = list(self.root.find("sessionClips") if self.root.find("sessionClips") is not None else [])
        arranger = self.root.find("arrangementOnlyTracks")
        self.arranger = list(arranger if arranger is not None else [])
        self.lost, self.session_owner = [], []
        for clip in self.session + self.arranger:
            owner = clip_owner(clip, self.tracks)
            if owner is None:
                self.lost.append(clip)
            else:
                owner.clips.append(clip)
            if len(self.session_owner) < len(self.session):
                self.session_owner.append(owner)

    def blocks(self, track):
        """Arranger blocks as (position, length, clip). None where a block points at nothing or another track."""
        data = (track.e.get("clipInstances") or "0x")[2:]
        out = []
        for i in range(0, len(data) - 23, 24):
            pos, length, code = (int(data[i + j:i + j + 8], 16) for j in (0, 8, 16))
            if code == 0xFFFFFFFF:
                out.append((pos, length, "empty"))
                continue
            pool, index = (self.arranger if code >> 31 else self.session), code & 0x7FFFFFFF
            clip = pool[index] if index < len(pool) else None
            out.append((pos, length, clip if any(clip is c for c in track.clips) else None))
        return out

    def print_of(self, track):
        """What a track holds, no matter where it sits in the file."""
        blocks = [(p, n, digest(canonical(c)) if isinstance(c, ET.Element) else c) for p, n, c in self.blocks(track)]
        source = int(track.e.get("outputRecordingIndex", -1))
        source = str(self.tracks[source].key) if 0 <= source < len(self.tracks) else ""
        clips = sorted(digest(canonical(c)) for c in track.clips)
        return digest([canonical(track.e, ("clipInstances", "outputRecordingIndex")), blocks, clips, source])

    def settings(self):
        """Tempo, swing, key and song effects: everything that isn't a track or a clip."""
        rest = [canonical(c) for c in self.root if c.tag not in
                ("instruments", "sessionClips", "arrangementOnlyTracks")]
        return digest([sorted((k, v) for k, v in self.root.attrib.items() if not is_view(k)), rest])


def changed_tracks(before, after):
    def prints(song):
        out = {}
        for t in song.tracks:
            out.setdefault(t.key, (t.name, []))[1].append(song.print_of(t))
        return out
    a, b = prints(before), prints(after)
    out = []
    for key in list(a) + [k for k in b if k not in a]:
        if key not in b:
            out.append((a[key][0], "removed"))
        elif key not in a:
            out.append((b[key][0], "added"))
        elif Counter(a[key][1]) != Counter(b[key][1]):
            out.append((a[key][0], "changed"))
    return out


def kind_of(track, cfg):
    for name, kind in cfg.get("kinds", {}).items():
        if plain(name) == plain(track.name):
            return kind
    if track.e.tag == "kit":
        return "drums"
    return next((kind for words, kind in WORDS if re.search(words, track.name.lower())), None)


def hue_gap(a, b):
    d = (a - b) % 192
    return min(d, 192 - d)


def clip_colour_ok(clip, hue):
    offset = int(clip.get("colourOffset", 0))
    if clip.tag == "audioClip":
        return hue_gap(-offset * 8 / 3, hue) <= COLOUR_SLACK
    notes = [int(r.get("y")) for r in clip_notes(clip) if r.get("y") is not None]
    # Every note has its own shade, so the color only has to land somewhere inside the part.
    return not notes or any(hue_gap(-(y + offset) * 8 / 3, hue) <= COLOUR_SLACK
                            for y in range(min(notes), max(notes) + 1))


def order_problem(kinds, what):
    """kinds is listed bottom to top."""
    ranks = [ORDER[k] for k in kinds if k]
    if ranks != sorted(ranks, reverse=True):
        return f"{what} are out of order: top to bottom must be drums, bass, keys, guitar, vox"


def check(before, after, asked, cfg):
    problems = []
    asked = {plain(a) for a in asked}
    for name, how in changed_tracks(before, after):
        if plain(name) not in asked:
            problems.append(f'"{name}" was {how}, and nobody asked for that')
    if before.settings() != after.settings() and "song settings" not in asked:
        problems.append("tempo, key, swing or song effects changed, and nobody asked for that")

    if after.lost:
        problems.append(f"{len(after.lost)} clips belong to no track")
    for t in after.tracks:
        if any(c is None for _, _, c in after.blocks(t)):
            problems.append(f'"{t.name}" has arranger blocks that point at the wrong clip')

    keep = {plain(k) for k in cfg.get("keep", [])}
    for t in after.tracks:
        if plain(t.name) not in keep and all(clip_is_empty(c) for c in t.clips):
            problems.append(f'"{t.name}" is empty: remove it')

    kinds = {id(t): kind_of(t, cfg) for t in after.tracks}
    for t in after.tracks:
        kind = kinds[id(t)]
        if kind not in ORDER:
            problems.append(f'"{t.name}": say what kind of part it is, under "kinds" in {HOME}/config.json')
            continue
        if hue_gap(int(t.e.get("colour", 0)), HUES[kind]) > COLOUR_SLACK or t.e.get("colour", "0") == "0" or (
                t.e.tag != "kit" and not all(clip_colour_ok(c, HUES[kind]) for c in t.clips)):
            problems.append(f'"{t.name}" has the wrong color for {kind}')
    ranked = {k: v if v in ORDER else None for k, v in kinds.items()}
    problems += filter(None, (
        order_problem([ranked[id(t)] for t in after.tracks], "arranger tracks"),
        order_problem([ranked[id(t)] for t in after.session_owner if t], "song view clips")))

    had = {plain(x) for t in before.tracks for x in {t.name} | t.files()}
    for t in after.tracks:
        for sound in sorted({t.name} | t.files()):
            bad = next((n for n in cfg.get("never", []) if plain(n) in plain(sound)), None)
            if bad and plain(sound) not in had:
                problems.append(f'"{t.name}" brings in "{bad}", which is on the never list')
    return problems


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def back_up(path):
    folder = os.path.join(HOME, "backups")
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(path))
    out = os.path.join(folder, f"{stem} {sha(path)[:8]}{ext}")
    if not os.path.exists(out):
        shutil.copyfile(path, out)
    if sha(out) != sha(path):
        raise IOError(f"backup differs from the original: {out}")
    return out


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("before", help="the song as it is on the Deluge now")
    p.add_argument("after", help="the changed song")
    p.add_argument("--asked", action="append", default=[],
                   help='a track the player asked to change, or "song settings" (repeat for more)')
    a = p.parse_args(argv)
    if sha(a.before) == sha(a.after):
        sys.exit("both files are the same: compare against the copy from before the change")
    print("backup:", back_up(a.before))
    problems = check(Song(a.before), Song(a.after), a.asked, config())
    if problems:
        print("NOT READY")
        for line in problems:
            print(" -", line)
        return 1
    folder = os.path.join(HOME, "passes")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, sha(a.after) + ".json"), "w") as f:
        json.dump({"time": time.time(), "after": os.path.abspath(a.after), "asked": a.asked}, f)
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
