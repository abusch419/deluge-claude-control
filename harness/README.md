# Music harness: the hard blocks

Checks that run by themselves whenever Claude uses the Deluge tools, so the player's rules can't be forgotten. They are off until installed.

| Rule | What happens |
|---|---|
| Only change what was asked | A song can't go on the card until `song_check.py` has compared it with the copy it came from. Any changed track that wasn't named with `--asked` stops it. |
| Always have a backup | The same check saves the old song on the laptop first. |
| Leave it clean | It also stops empty tracks, the wrong order and the wrong colors. |
| No rejected sounds | It stops a new sound that is on the `never` list. Sounds already in the song are left alone. |
| One file per song | Saving under a new name is stopped. |
| Stay out of the way | While the Deluge plays: no song loads, no pads that sound notes, no mixer scripts. |
| "Stop" means now | `rules_guard.py stop` ends every running script at its next message and stops the Deluge. |

When the player does ask for something a block stops, put `PLAYER_ASKED="their words"` in front of the command. Each use is written to `overrides.log`. It doesn't work for loading a song during playback, or for skipping the song check.

## Turn on

1. `python3 install.py FOLDER` shows what it would change. `FOLDER` holds `deluge.py` and `tools/upload.py`. Git worktrees have their own copies, so do each one in use.
2. `python3 install.py FOLDER --on`. `--off` puts `upload.py` back exactly as it was.
3. Copy `config.example.json` to `~/.deluge-harness/config.json` and fill it in: `kinds` (part type per track name: drums, bass, pad, lead, guitar, vocal), `keep` (empty tracks that stay), `never` (rejected sounds).
4. For the mixer block, add this hook to that folder's `.claude/settings.local.json`:

```json
{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command",
  "command": "/path/to/venv/bin/python3 FOLDER/tools/mixer_hook.py"}]}]}}
```

## Change a song

1. Save on the Deluge, so unsaved changes are in the file, then fetch it.
2. Edit a copy.
3. `python3 tools/song_check.py BEFORE.XML AFTER.XML --asked "Track name"`
4. Upload with `--overwrite` within 15 minutes, then load.

## What it can't catch

- Edits made straight on the Deluge with buttons or `live.py`. They never pass through a song file.
- Knob turns and mutes on the Deluge itself during playback.
- A script that opens the USB port itself instead of using `tools/upload.py`.
- Whether the words given to `--asked` or `PLAYER_ASKED` are true.
- Taste, speed, or asking too many questions.

Tests: `python3 -m unittest test_harness` from this folder.
