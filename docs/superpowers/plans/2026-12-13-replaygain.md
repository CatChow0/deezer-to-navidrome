# ReplayGain tags Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The library's sound-analysis batch measures each file's loudness (EBU R128) and writes ReplayGain track tags, when the owner turns the setting on.

**Architecture:** A pure loudness measure in `core/audio_tempo.py`; a tag writer beside `write_tags` in `core/metadata_fix.py` (same verified write); the existing batch in `core/organise.py` (`_listen`) does one more step per file, remembered in a new `track_loudness` table; one boolean setting wired like `auto_refresh_library`.

**Tech Stack:** Python 3.13, numpy, soundfile (libsndfile), mutagen, Flask; Android Compose for the setting.

**Spec:** `docs/superpowers/specs/2026-12-13-replaygain-design.md`

## Global Constraints

- Reference level -18 LUFS (ReplayGain 2). Tags: `REPLAYGAIN_TRACK_GAIN` = `"%+.2f dB"`, `REPLAYGAIN_TRACK_PEAK` = `"%.6f"`.
- The audio is never changed; a file with any `REPLAYGAIN_*` tag is never written.
- Only `metadata_fix.WRITABLE` formats (.flac .mp3 .ogg .opus) are written; others are skipped.
- Setting `write_replaygain`, env `WRITE_REPLAYGAIN`, default off.
- No commit before the owner tests (project protocol): the "Commit" steps are replaced by running the suite.

## Review Focus

- Read-only library mount: the write raises OSError → that file is recorded as failed, the batch goes on (no crash, no retry loop each pass until the file's mtime changes).
- File already analysed by Reorder before the setting was on: still gets its tags (the to-do list must include files with no `track_loudness` row, not only files new to `track_sound`).
- Writing the tags changes the file's mtime: the sound profile must not be measured twice (write first, then `known_sound`).
- Silent or < 0.4 s file: `loudness` returns None, recorded, not retried.
- Setting off: the batch writes nothing and records nothing in `track_loudness`.

---

### Task 1: `loudness(path)` — EBU R128 integrated loudness and peak

**Files:**
- Modify: `core/audio_tempo.py`
- Test: `tests/test_audio_tempo.py`

**Interfaces:**
- Produces: `loudness(path) -> tuple[float, float] | None` — `(gain_db, peak)`, gain = `-18 - integrated_lufs` rounded to 2 decimals, peak = max |sample| over all channels; None when unreadable, silent or shorter than one 400 ms block.

- [ ] **Step 1: Write the failing tests** (write synthetic WAVs with `soundfile.write` in a temp dir, as the existing tempo tests do)
  - `test_loudness_of_a_full_scale_sine`: 1 kHz sine, amplitude 1.0, 48 kHz mono, 10 s → integrated ≈ -3.01 LUFS, so `gain ≈ -14.99` (assertAlmostEqual, delta 0.1); `peak ≈ 1.0` (delta 0.001).
  - `test_quieter_file_gets_more_gain`: same sine at amplitude 0.1 → gain larger by 20.0 (delta 0.1).
  - `test_stereo_counts_both_channels`: the same sine on 2 channels is 3.01 LU louder than mono (gain smaller by 3.01, delta 0.1).
  - `test_silence_and_too_short_have_no_loudness`: 5 s of zeros → None; 0.2 s sine → None; a missing path → None.
- [ ] **Step 2: Run** `python -m unittest tests.test_audio_tempo -k loudness` — FAIL (no attribute).
- [ ] **Step 3: Implement.** Read by blocks of ~10 s with `soundfile.SoundFile.blocks(...)` (never the whole file in memory), `always_2d=True`. Algorithm (ITU-R BS.1770-4):
  - K-weighting in the frequency domain (scipy is not a dependency, and a per-sample IIR loop in Python is too slow): for each 400 ms block, rFFT each channel and weight the power spectrum by |H_shelf(f)·H_hp(f)|², the two BS.1770 filters' analog responses (shelf: f0=1681.97 Hz, G=+3.99984 dB, Q=0.7071752; high-pass: f0=38.1355 Hz, Q=0.5003270) evaluated at each bin; Parseval gives the block's weighted mean square. Exact enough for gating, which only uses block energies. `shortcut: frequency-domain K-weighting, within ~0.2 LU of BS.1770 on music; switch to a time-domain filter if a reference check disagrees.`
  - 400 ms blocks, 75 % overlap; per-block loudness `-0.691 + 10·log10(Σ_channels mean_square)` (channel weights 1.0, mono/stereo only; more channels: sum the first two).
  - Absolute gate -70 LUFS, then relative gate (mean of kept blocks' energy) − 10 LU; integrated = loudness of the mean energy of blocks above both gates.
- [ ] **Step 4: Run** the tests — PASS.

### Task 2: `write_replaygain(path, gain_db, peak, conn=None) -> bool` and `has_replaygain(path) -> bool`

**Files:**
- Modify: `core/metadata_fix.py`
- Test: `tests/test_metadata_fix.py` (existing file; reuse its temp FLAC/MP3 fixtures)

**Interfaces:**
- Produces: `has_replaygain(path) -> bool` (any tag key starting `replaygain_`, case-insensitive; mutagen easy tags for mp3 do not expose RG, so read raw: ID3 `TXXX:REPLAYGAIN_*`, Vorbis comments `replaygain_*`); `write_replaygain(path, gain_db, peak, conn=None) -> bool` — False when the format is not in WRITABLE, else writes the two tags through `_apply` (same verification) and returns True; raises WriteRefused/OSError like `write_tags`.

- [ ] **Step 1: Failing tests**
  - `test_replaygain_is_written_and_read_back_on_flac_and_mp3`: write `-6.5, 0.98` → `has_replaygain` True; FLAC Vorbis `REPLAYGAIN_TRACK_GAIN == ["-6.50 dB"]`, `REPLAYGAIN_TRACK_PEAK == ["0.980000"]`; MP3 `TXXX:REPLAYGAIN_TRACK_GAIN` text `["-6.50 dB"]`; audio bytes unchanged (the module's existing audio-compare helper).
  - `test_replaygain_skips_formats_it_cannot_verify`: an `.m4a` path → False, file untouched.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** The `change(audio)` callback: for ID3 (`mutagen.id3.ID3` tags) add `TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=...)`; for Vorbis-comment formats set the keys. `_apply` is given `keys=["replaygain_track_gain","replaygain_track_peak"]`. Check `_apply`'s verification compares "other tags intact" by key list — pass these keys so it allows them.
- [ ] **Step 4: Run** — PASS, and the whole `tests.test_metadata_fix` still passes.

### Task 3: the batch writes the tags, behind the `write_replaygain` setting

**Files:**
- Modify: `core/mixes_db.py` (`_SCHEMA`), `core/organise.py` (`_listen`, `_status`), `core/config.py` (default from env), `routes/system.py` (form read/save, lines ~163 and ~214), `routes/api_v1/settings.py` (bool validation, as `auto_refresh_library`), `docs/api/openapi.yaml` (settings schema, next to `auto_refresh_library`), `templates/_settings.html` (a select after "Refresh the library after downloads"), Android `data/SettingsModels.kt` (both classes), `ui/settings/SettingsViewModels.kt`, `ui/settings/SettingsScreens.kt` (toggle next to `autoRefreshLibrary`), `android/.../testutil/FakeD2nApi.kt` if it lists settings.
- Test: `tests/test_organise.py` (class `AnalyseNow` pattern: real threads, wait on `sound_status()["running"]`), `tests/test_api_v1_resources.py` (`test_reading_and_changing_some_settings`, `test_settings_it_refuses`).

**Interfaces:**
- Consumes: `audio_tempo.loudness`, `metadata_fix.has_replaygain`, `metadata_fix.write_replaygain`.
- Produces: table `track_loudness(path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, state TEXT NOT NULL, gain_db REAL, peak REAL)`, `state ∈ {"written","own","none","unsupported","failed"}`; `sound_status()` gains `"replaygain": {"written": int, "own": int}` (counts from the table, read when the batch starts and kept in `_status`).

- [ ] **Step 1: Failing tests** (in `tests/test_organise.py`, mocking `audio_tempo.loudness`, `metadata_fix.has_replaygain`, `metadata_fix.write_replaygain`, `sound_profile`; real temp files so mtimes exist)
  - `test_setting_off_writes_nothing`: setting off → `write_replaygain` never called, `track_loudness` empty.
  - `test_files_without_replaygain_get_it_once`: setting on, 3 files, one `has_replaygain` True → write called for the 2 others with `(gain, peak)` from `loudness`; rows `written`,`written`,`own`; a second batch calls nothing.
  - `test_files_listened_to_before_the_setting_still_get_tags`: run once off, then on → the 3 files are written although `track_sound` already knows them.
  - `test_a_refused_write_is_recorded_and_the_batch_goes_on`: `write_replaygain` raises OSError on file 1 → row `failed`, file 2 still `written`; second batch does not retry file 1 (mtime unchanged).
  - `test_the_profile_is_measured_once_after_the_write`: `sound_profile` called once per file, and the `track_sound` mtime equals the file's mtime after the write (touch the file inside the mocked write).
  - Settings API: `write_replaygain` read back (default False), set True, `"yes"` refused with 400.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
  - `_listen`: when `load_config().get("write_replaygain")` is truthy (read once per batch), `todo` = paths whose `track_sound` mtime differs **or** whose `track_loudness` mtime differs from the file's. Per path, before `known_sound`: if the loudness row is stale → `_replaygain(conn, path)`: `has_replaygain` → `own`; suffix not in WRITABLE → `unsupported`; `loudness` None → `none`; else `write_replaygain` → `written` (OSError/WriteRefused → `failed`, logged at warning). Store the row with the file's mtime **after** the write. Then `known_sound` as today. Setting off: today's behaviour exactly.
  - Progress text, when the setting is on: `"Listening: {a} of {b} files, {w} given ReplayGain"`; final "Done" text likewise.
  - Settings: copy every `auto_refresh_library` touch point; label "Write ReplayGain tags", options "Off (default)" / "On: the sound analysis adds them to files that have none"; help line "Players like Feishin and Symfonium then play every track at the same loudness. The audio is not changed."
- [ ] **Step 4: Run** `python -m unittest discover -s tests -t .` — all pass except the known `/music` PermissionError; Android `testDebugUnitTest lintDebug` in Docker — BUILD SUCCESSFUL.

### Task 4: help, notes, and a check on real files

**Files:** `templates/help/playlists.html` or the library help page that explains the sound analysis (grep "Analyse now"), `templates/notes/1.23.0.html`, `README.md` settings table if it lists `AUTO_REFRESH_LIBRARY`, `DOCKERHUB_README.md` likewise.

- [ ] **Step 1:** Help: what it does, that Navidrome picks the tags up at its next scan, and to set ReplayGain to "Track" in Feishin and Symfonium. Notes: one line (keep `core/patch_notes.py` at 3 highlights).
- [ ] **Step 2:** `tests.test_docs`, `tests.test_new_and_help` pass.
- [ ] **Step 3:** On 3–4 real files (a quiet and a loud track, flac and mp3) copied to the scratchpad: `loudness` gives gains within ±1 dB of `ffmpeg -af ebur128` if ffmpeg is available locally, else of `rsgain`/foobar values the owner knows.
