import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

os.environ["DELUGE_HARNESS_HOME"] = tempfile.mkdtemp()
import rules_guard as guard
import install
import song_check as sc

NOTE = "0x000000000000018040401400000000"


def synth(name, colour, blocks="", extra=""):
    return (f'<sound presetName="{name}" presetFolder="SYNTHS" colour="{colour}" clipInstances="0x{blocks}" {extra}>'
            f'<osc1 fileName="" /></sound>')


def audio(name, colour, blocks=""):
    return f'<audioTrack name="{name}" outputRecordingIndex="-1" colour="{colour}" clipInstances="0x{blocks}" />'


def synth_clip(name, hue, y=60, note=NOTE, offset=None):
    offset = -hue * 3 // 8 - y if offset is None else offset
    data = f'noteDataWithSplitProb="{note}"' if note else ""
    return (f'<instrumentClip instrumentPresetName="{name}" instrumentPresetFolder="SYNTHS" length="384" '
            f'colourOffset="{offset}" section="0"><soundParams volume="0x1" /><noteRows><noteRow y="{y}" {data} />'
            f'</noteRows></instrumentClip>')


def audio_clip(name, hue, path="SAMPLES/A.WAV"):
    return (f'<audioClip trackName="{name}" filePath="{path}" length="384" colourOffset="{-hue * 3 // 8}" '
            f'section="0" />')


def block(pos, clip):
    return f"{pos:08X}{384:08X}{clip:08X}"


def song(instruments, clips, tempo="19"):
    return (f'<song timePerTimerTick="{tempo}" xScroll="0"><instruments>{"".join(instruments)}</instruments>'
            f'<sessionClips>{"".join(clips)}</sessionClips></song>')


# Bottom of the pads first: vocal, lead, bass, drums on top.
TRACKS = [audio("Vocal", 64, block(0, 0)), synth("Big Lead", 32, block(0, 1)), synth("Low Bass", 128, block(384, 2)),
          audio("Drums", 2, block(0, 3))]
CLIPS = [audio_clip("Vocal", 64), synth_clip("Big Lead", 32), synth_clip("Low Bass", 128, 40), audio_clip("Drums", 2)]


def load(xml):
    path = os.path.join(tempfile.mkdtemp(), "s.xml")
    with open(path, "w") as f:
        f.write(xml)
    return path


def problems(after, asked=(), cfg=None, before=None):
    return sc.check(sc.Song(load(before or song(TRACKS, CLIPS))), sc.Song(load(after)), asked, cfg or {})


def swap(items, i, new):
    return items[:i] + ([new] if new else []) + items[i + 1:]


class SongCheck(unittest.TestCase):
    def test_clean_song_passes(self):
        self.assertEqual(problems(song(TRACKS, CLIPS)), [])

    def test_unasked_note_change_is_caught_and_asked_one_is_not(self):
        louder = swap(CLIPS, 1, synth_clip("Big Lead", 32, note=NOTE.replace("4040", "7F40")))
        self.assertIn('"Big Lead" was changed', problems(song(TRACKS, louder))[0])
        self.assertEqual(problems(song(TRACKS, louder), ["big lead"]), [])

    def test_moved_arranger_block_is_caught(self):
        moved = swap(TRACKS, 2, synth("Low Bass", 128, block(768, 2)))
        self.assertIn('"Low Bass" was changed', problems(song(moved, CLIPS))[0])

    def test_reorder_and_recolor_need_no_ask(self):
        messy_tracks = [TRACKS[3].replace('"2"', '"99"'), TRACKS[0], TRACKS[1], TRACKS[2]]
        messy = song(messy_tracks, CLIPS)
        self.assertEqual(problems(song(TRACKS, CLIPS), before=messy), [])
        self.assertTrue(any("out of order" in p for p in problems(messy)))
        self.assertTrue(any("wrong color" in p for p in problems(messy)))

    def test_clips_moved_without_fixing_blocks(self):
        flipped = CLIPS[:2][::-1] + CLIPS[2:]
        self.assertTrue(any("wrong clip" in p for p in problems(song(TRACKS, flipped))))

    def test_removed_and_added_tracks(self):
        gone = song(TRACKS[1:], [c for c in CLIPS[1:]])
        self.assertTrue(any('"Vocal" was removed' in p for p in problems(gone)))
        self.assertTrue(any('"Vocal" was added' in p for p in problems(song(TRACKS, CLIPS), before=gone)))

    def test_empty_track(self):
        quiet = song(TRACKS, swap(CLIPS, 1, synth_clip("Big Lead", 32, note="")))
        self.assertTrue(any("is empty" in p for p in problems(quiet, ["Big Lead"])))
        self.assertEqual(problems(quiet, ["Big Lead"], {"keep": ["Big Lead"]}), [])

    def test_deluge_quirks_in_the_file(self):
        midi = '<midi channel="0" colour="128"><midiDevice><ccLabels 0="" 74="Cutoff" /></midiDevice></midi>'
        quirky = load(song([midi, audio("Drums & Fills", 2)], []))
        self.assertEqual([t.name for t in sc.Song(quirky).tracks], ["midi channel 1", "Drums & Fills"])

    def test_tempo(self):
        self.assertIn("tempo", problems(song(TRACKS, CLIPS, "20"))[0])
        self.assertEqual(problems(song(TRACKS, CLIPS, "20"), ["song settings"]), [])

    def test_never_list_only_stops_new_sounds(self):
        cfg = {"never": ["Big Lead"]}
        self.assertEqual(problems(song(TRACKS, CLIPS), cfg=cfg), [])
        without = song([TRACKS[0]] + [t.replace(block(384, 2), block(384, 1)).replace(block(0, 3), block(0, 2))
                                      for t in TRACKS[2:]], [CLIPS[0]] + CLIPS[2:])
        found = problems(song(TRACKS, CLIPS), ["Big Lead"], cfg, before=without)
        self.assertEqual(len(found), 1)
        self.assertIn("never list", found[0])

    def test_unknown_kind_has_to_be_named(self):
        named = [t.replace("Big Lead", "Zorp") for t in TRACKS]
        clips = [c.replace("Big Lead", "Zorp") for c in CLIPS]
        self.assertTrue(any("what kind" in p for p in problems(song(named, clips), before=song(named, clips))))
        self.assertEqual(problems(song(named, clips), cfg={"kinds": {"Zorp": "lead"}}, before=song(named, clips)), [])


class Fake:
    def __init__(self, **state):
        self.state, self.sent = state, []

    def call(self, cmd):
        guard.before_call(self, cmd)
        self.sent.append(next(iter(cmd)))
        return self.state if "getState" in cmd else {"ok": 1}


class Guard(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("PLAYER_ASKED", None)
        if os.path.exists(guard.STOP):
            os.remove(guard.STOP)

    def test_load(self):
        with self.assertRaises(guard.Blocked):
            Fake(play=1).call({"loadSong": {"path": "SONGS/A.XML"}})
        Fake(play=0).call({"loadSong": {"path": "SONGS/A.XML"}})

    def test_pads(self):
        pad = {"pad": {"x": 3, "y": 1}}
        with self.assertRaises(guard.Blocked):
            Fake(play=1, root="instrument_clip").call(pad)
        Fake(play=1, root="session").call(pad)
        Fake(play=0, root="instrument_clip").call(pad)

    def test_stop_halts_everything_but_files_and_releases(self):
        os.makedirs(sc.HOME, exist_ok=True)
        open(guard.STOP, "w").close()
        d = Fake(play=0)
        for cmd in ({"writeNotes": {}}, {"press": {"button": "PLAY"}}, {"knob": {"name": "X"}}):
            with self.assertRaises(guard.Blocked):
                d.call(cmd)
        d.call({"write": {}})
        d.call({"press": {"button": "SHIFT", "up": 1}})

    def test_new_song_file(self):
        new = {"saveSong": {"path": "SONGS/B.XML"}}
        with self.assertRaises(guard.Blocked):
            Fake().call(new)
        Fake().call({"saveSong": {"path": "SONGS/B.XML", "overwrite": 1}})
        os.environ["PLAYER_ASKED"] = "new song please"
        Fake().call(new)
        with open(os.path.join(sc.HOME, "overrides.log")) as f:
            self.assertIn("new song please", f.read())

    def test_upload_needs_a_fresh_pass_for_these_exact_bytes(self):
        before = load(song(TRACKS, CLIPS))
        after = load(song(TRACKS, swap(CLIPS, 3, audio_clip("Drums", 2, "SAMPLES/B.WAV"))))
        remote = "/SONGS/A.XML"
        with self.assertRaises(guard.Blocked):
            guard.before_upload(after, remote, True)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sc.main([before, after]), 1)
            with self.assertRaises(guard.Blocked):
                guard.before_upload(after, remote, True)
            self.assertEqual(sc.main([before, after, "--asked", "Drums"]), 0)
        guard.before_upload(after, remote, True)
        self.assertEqual(len(os.listdir(os.path.join(sc.HOME, "backups"))), 1)
        guard.before_upload(before, "SAMPLES/A.WAV", False)
        receipt = os.path.join(sc.HOME, "passes", sc.sha(after) + ".json")
        with open(receipt, "w") as f:
            json.dump({"time": 0}, f)
        with self.assertRaises(guard.Blocked):
            guard.before_upload(after, remote, True)


class Install(unittest.TestCase):
    def test_on_off_round_trip(self):
        folder = tempfile.mkdtemp()
        os.makedirs(os.path.join(folder, "tools"))
        target = os.path.join(folder, "tools", "upload.py")
        text = ("class Deluge:\n    def call(self, cmd, data=None):\n        return cmd\n\n\n"
                "def upload(local, remote, overwrite=False):\n    return local\n")
        with open(target, "w") as f:
            f.write(text)
        with redirect_stdout(io.StringIO()):
            install.main([folder])
            self.assertEqual(open(target).read(), text)
            install.main([folder, "--on"])
            install.main([folder, "--on"])
        self.assertEqual(open(target).read().count("music harness"), 2)
        compile(open(target).read(), target, "exec")
        with redirect_stdout(io.StringIO()):
            install.main([folder, "--off"])
        self.assertEqual(open(target).read(), text)


class MixerHook(unittest.TestCase):
    def run_hook(self, command, state):
        folder = tempfile.mkdtemp()
        os.makedirs(os.path.join(folder, "tools"))
        with open("mixer_hook.py") as src, open(os.path.join(folder, "tools", "mixer_hook.py"), "w") as out:
            out.write(src.read())
        with open(os.path.join(folder, "deluge.py"), "w") as f:
            f.write(f"print({state!r})")
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run([sys.executable, os.path.join(folder, "tools", "mixer_hook.py")], input=event, text=True,
                              capture_output=True).returncode

    def test_hook(self):
        busy = "view session (root session)\nplaying clip pos 3, record off"
        self.assertEqual(self.run_hook("python3 phones.py setup", busy), 2)
        self.assertEqual(self.run_hook("python3 phones.py setup", "stopped, record off"), 0)
        self.assertEqual(self.run_hook("PLAYER_ASKED='kick up' python3 phones.py set kick 60", busy), 0)
        self.assertEqual(self.run_hook("python3 deluge.py state", busy), 0)


if __name__ == "__main__":
    unittest.main()
