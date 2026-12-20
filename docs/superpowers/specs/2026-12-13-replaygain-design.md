# ReplayGain tags for the library (short design)

## Intent
At the same player volume, every track should sound about as loud as the next, in
Feishin and in Symfonium on the phone. Both apply ReplayGain tags that Navidrome
passes on; today the library has none, so Feishin falls back on a weak guess.

## Goals / non-goals / anti-goals
- Goal: measure each library file's perceived loudness once (EBU R128, the
  ReplayGain 2 reference, -18 LUFS) and write `REPLAYGAIN_TRACK_GAIN` / `_PEAK`.
- Non-goals: album gain (builder's call: track gain does the job in Symfonium;
  album gain needs every track of an album measured first, later if asked), m4a/aac (libsndfile does not read them, same limit as the sound analysis).
- Anti-goals: never change the audio itself; never overwrite ReplayGain tags a file
  already has; never leave a file half-written (the existing verified tag writer).

## Approaches
1. **Tags only, written by the existing sound-analysis batch** (picked). It already
   walks the library in the background, one at a time, with a budget, an "Analyse
   now" button and a progress task; it gains a loudness measure and a tag write.
2. A separate loudness batch: same walk twice, a second lock, a second button. No gain.
3. Rewrite the audio louder/quieter: works with any player, but irreversible and lossy
   on MP3. Not needed: Symfonium and Feishin both apply the tags.

## Design
- `audio_tempo.loudness(path) -> (gain_db, peak) | None`: decodes the whole file
  (libsndfile, by blocks), K-weighting + 400 ms blocks + absolute and relative gating
  (BS.1770), in numpy. Gain = -18 - integrated LUFS; peak = sample peak.
- The sound batch, for each file it listens to: when the setting is on and the file
  has no ReplayGain tag, writes the two tags with `metadata_fix` (same safety, same
  writable formats), then stores the file's new mtime so it is not listened to again.
- Setting "Write ReplayGain tags" (library settings, off by default: it changes users'
  files; the owner turns it on). The status line counts files with ReplayGain.
- Navidrome picks the tags up at its next scan (the file's mtime changed).
- Help + notes 1.23.0: turn on ReplayGain "track" in Feishin / Symfonium.

## Left to the builder
Block size for decoding; where the setting lives among the existing settings.
