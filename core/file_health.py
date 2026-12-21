"""Check files: finds the files of the library whose audio is damaged, whose tags
lack a title, artist, album, cover or ReplayGain, and whose cover is small, then
fixes them on demand: damaged files downloaded again, missing tags filled in from
Deezer, ReplayGain measured, small covers replaced by Deezer's 1200 px ones.

A file is read again only when it changed since its last check: the first check
reads the whole library, later ones only what is new. Nothing is written during
a check."""
import logging
import os
import threading
import time
from io import BytesIO
from pathlib import Path

from core import config, mixes_db

logger = logging.getLogger(__name__)

# What libsndfile decodes to the end; other formats are not checked for damage.
DECODED = {".flac", ".mp3", ".ogg", ".opus", ".wav"}
GOOD_COVER = 1200
TAGS = ("title", "artist", "album")
# Files Navidrome shows before the embedded cover (its default CoverArtPriority).
FOLDER_COVERS = ("cover", "folder", "front")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png")
# Days between automatic checks; 0 = only when asked.
DAY_CHOICES = (0, 1, 3, 7, 14, 30)
DEFAULT_DAYS = 7
DURATION_SLACK_S = 3

_running = threading.Lock()


def is_running() -> bool:
    return _running.locked()


# --- Reading a file -----------------------------------------------------------

def damage(path, suffix=None) -> str:
    """Why the audio cannot be decoded to its end, or "" when it can, or when its
    format (`suffix`, else the file's) is not one checked here."""
    if (suffix or Path(path).suffix).lower() not in DECODED:
        return ""
    import soundfile

    try:
        with soundfile.SoundFile(str(path)) as audio:
            for _ in audio.blocks(blocksize=1 << 18, dtype="int16"):
                pass
    except Exception as e:
        return str(e).strip() or type(e).__name__
    return ""


def image_px(data) -> int:
    """The short side of an image, 0 when it is not one."""
    from PIL import Image

    try:
        with Image.open(BytesIO(data)) as image:
            return min(image.size)
    except Exception:
        return 0


def _embedded_pictures(audio) -> list:
    found = [p.data for p in getattr(audio, "pictures", None) or []]
    tags = audio.tags
    if tags is None:
        return found
    if hasattr(tags, "getall"):
        found += [frame.data for frame in tags.getall("APIC")]
    try:
        found += [bytes(cover) for cover in tags.get("covr") or []]
    except Exception:
        pass
    try:
        import base64

        from mutagen.flac import Picture

        found += [Picture(base64.b64decode(b)).data for b in tags.get("metadata_block_picture") or []]
    except Exception:
        pass
    return found


def folder_cover(path):
    """The image file Navidrome shows for this file's folder, if there is one."""
    folder = Path(path).parent
    try:
        names = {p.name.lower(): p for p in folder.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES}
    except OSError:
        return None
    for stem in FOLDER_COVERS:
        for suffix in IMAGE_SUFFIXES:
            if stem + suffix in names:
                return names[stem + suffix]
    return None


def cover_px(path, audio=None) -> int:
    """The short side of the cover Navidrome shows for this file, 0 without one."""
    outside = folder_cover(path)
    if outside is not None:
        try:
            return image_px(outside.read_bytes())
        except OSError:
            return 0
    if audio is None:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path)
    return max((image_px(data) for data in _embedded_pictures(audio)), default=0) if audio is not None else 0


def inspect(path, replaygain=False, decode=True) -> dict:
    """{"damaged": why or "", "missing": [...], "cover_px": n} of one file. `replaygain`:
    a file that could carry ReplayGain tags and has none counts as missing them.
    `decode` off skips reading the audio, for a file a verified write just proved intact."""
    from mutagen import File as MutagenFile

    from core import metadata_fix

    result = {"damaged": damage(path) if decode else "", "missing": [], "cover_px": 0}
    try:
        easy, audio = MutagenFile(path, easy=True), MutagenFile(path)
    except Exception as e:
        result["damaged"] = result["damaged"] or f"Unreadable tags: {e}"
        return result
    if easy is None or audio is None:
        result["damaged"] = result["damaged"] or "Unknown audio format"
        return result
    tags = easy.tags or {}
    result["missing"] = [key for key in TAGS if not "".join(tags.get(key) or []).strip()]
    result["cover_px"] = cover_px(path, audio)
    if not result["cover_px"]:
        result["missing"].append("cover")
    if replaygain and Path(path).suffix.lower() in metadata_fix.REPLAYGAIN_WRITABLE and not metadata_fix.has_replaygain(path):
        result["missing"].append("replaygain")
    return result


def _mtime_ns(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def _save(conn, path, found) -> None:
    mtime = _mtime_ns(path)
    if mtime is None:
        conn.execute("DELETE FROM file_health WHERE path=?", (path,))
    else:
        conn.execute("INSERT OR REPLACE INTO file_health(path, mtime_ns, damaged, missing, cover_px, checked_at) VALUES (?,?,?,?,?,?)",
                     (path, mtime, found["damaged"], ",".join(found["missing"]), found["cover_px"], int(time.time())))
    conn.commit()


def _writes_replaygain() -> bool:
    from core.config import as_flag, load_config

    return as_flag(load_config().get("write_replaygain"), default=False)


# --- Checking -----------------------------------------------------------------

def check(conn, paths, progress=None, should_stop=None) -> dict:
    """Reads the files new or changed since their last check, and forgets those gone
    from the library. Returns {"checked": n, "cancelled": bool}."""
    paths = list(dict.fromkeys(paths))
    known = {r["path"]: r["mtime_ns"] for r in conn.execute("SELECT path, mtime_ns FROM file_health")}
    wanted = set(paths)
    gone = [path for path in known if path not in wanted]
    conn.executemany("DELETE FROM file_health WHERE path=?", [(path,) for path in gone])
    conn.commit()
    todo = [path for path in paths if known.get(path) is None or known[path] != _mtime_ns(path)]
    replaygain = _writes_replaygain()
    for index, path in enumerate(todo, start=1):
        if should_stop and should_stop():
            return {"checked": index - 1, "cancelled": True}
        try:
            _save(conn, path, inspect(path, replaygain))
        except Exception as e:
            logger.warning("Could not check %s: %s", path, e)
        if progress:
            progress(index, len(todo))
    mixes_db.set_meta(conn, "file_check_at", int(time.time()))
    return {"checked": len(todo), "cancelled": False}


def report(conn, library_root=None) -> dict:
    """What the last checks found. `missing_tags` leaves out ReplayGain and covers,
    which have their own fixes; `small_covers` are folders."""
    rows = conn.execute("SELECT path, damaged, missing, cover_px FROM file_health").fetchall()
    replaygain = _writes_replaygain()
    damaged, tags, gain, small = [], [], [], {}
    for row in rows:
        missing = [m for m in (row["missing"] or "").split(",") if m]
        if row["damaged"]:
            damaged.append({"path": row["path"], "error": row["damaged"]})
            continue
        if [m for m in missing if m != "replaygain"]:
            tags.append({"path": row["path"], "missing": [m for m in missing if m != "replaygain"]})
        if replaygain and "replaygain" in missing:
            gain.append(row["path"])
        if 0 < row["cover_px"] < GOOD_COVER:
            folder = str(Path(row["path"]).parent)
            small[folder] = min(small.get(folder, GOOD_COVER), row["cover_px"])
    return {
        "checked_at": mixes_db.get_meta(conn, "file_check_at"),
        "files": len(rows),
        "damaged": sorted(damaged, key=lambda d: d["path"]),
        "missing_tags": sorted(tags, key=lambda d: d["path"]),
        "missing_replaygain": sorted(gain),
        "small_covers": [{"folder": folder, "px": px} for folder, px in sorted(small.items())],
        "running": is_running(),
    }


def issue_count(found) -> int:
    return len(found["damaged"]) + len(found["missing_tags"]) + len(found["missing_replaygain"])


# --- Fixing -------------------------------------------------------------------

def _length(path):
    from mutagen import File as MutagenFile

    try:
        audio = MutagenFile(path)
        return float(audio.info.length) if audio is not None and audio.info.length else None
    except Exception:
        return None


def _tags_of(path, entry=None) -> dict:
    """The file's tags, the names in its file name standing in for missing ones."""
    from core import download_repair

    try:
        tags = download_repair._read_tags(Path(path))
    except Exception:
        tags = {"artist": "", "albumartist": "", "title": "", "album": "", "track": None, "disc": None, "deezer_id": ""}
    entry = entry or {}
    tags["artist"] = tags["artist"] or entry.get("parsed_artist") or ""
    tags["title"] = tags["title"] or entry.get("parsed_track_title") or entry.get("parsed_title") or ""
    return tags


def identify(path, finder, entry=None):
    """The Deezer track this file is, or None: its Deezer ID tag when it has one,
    else the first candidate from its tags whose length is the file's."""
    from core import deezer_dl

    tags = _tags_of(path, entry)
    if tags["deezer_id"]:
        try:
            return deezer_dl.fetch_track(tags["deezer_id"])
        except Exception:
            pass
    length = _length(path)
    for song in finder.candidates(tags):
        try:
            duration = float(song.get("DURATION") or 0)
        except (TypeError, ValueError):
            duration = 0
        if not length or not duration or abs(duration - length) <= DURATION_SLACK_S:
            return song
    return None


def _download(song, is_flac):
    """The decrypted audio of a Deezer track in the file's format, or None."""
    from core import deezer_dl, download_repair

    http = deezer_dl.session().http
    for sound_format in download_repair._formats(is_flac):
        try:
            url, source = deezer_dl._source(song, sound_format)
        except Exception:
            continue
        resp = http.get(url, timeout=120)
        resp.raise_for_status()
        return deezer_dl._decrypt(resp.content, deezer_dl._cipher_key(source["SNG_ID"]))
    return None


def redownload(conn, paths, entries=None, progress=None, should_stop=None) -> dict:
    """Replaces damaged MP3 and FLAC files with a fresh download of the same Deezer
    track. A file that cannot be identified, or whose download is damaged too, is
    left as it is."""
    from core import deezer_dl, download_repair
    from core.utils import FILES_LOCK

    entries = entries or {}
    done = {"fixed": [], "unknown": [], "errors": []}
    finder = download_repair._Finder()
    for index, path in enumerate(paths, start=1):
        if should_stop and should_stop():
            break
        if progress:
            progress(index, len(paths), path)
        suffix = Path(path).suffix.lower()
        if suffix not in download_repair.AUDIO_EXTENSIONS:
            done["unknown"].append(path)
            continue
        is_flac = download_repair.AUDIO_EXTENSIONS[suffix]
        temporary = Path(path).with_name(Path(path).name + ".redownload")
        try:
            song = identify(path, finder, entries.get(path))
            payload = song and _download(song, is_flac)
            if not payload:
                done["unknown"].append(path)
                continue
            temporary.write_bytes(payload)
            deezer_dl._write_tags(temporary, song, is_flac)
            if damage(temporary, suffix):
                done["errors"].append(f"{path}: the new download is damaged too")
                continue
            with FILES_LOCK:
                os.replace(temporary, path)
            done["fixed"].append(path)
            # Decoded above, as the temporary file.
            _save(conn, path, inspect(path, _writes_replaygain(), decode=False))
        except Exception as e:
            done["errors"].append(f"{path}: {e}")
        finally:
            temporary.unlink(missing_ok=True)
    return done


def fill_tags(conn, paths, entries=None, progress=None, should_stop=None) -> dict:
    """Adds the title, artist, album and cover a file lacks, from the Deezer track it
    is. Values the file has are kept."""
    from core import deezer_dl, download_repair, metadata_fix

    entries = entries or {}
    done = {"fixed": [], "unknown": [], "errors": []}
    finder = download_repair._Finder()
    for index, path in enumerate(paths, start=1):
        if should_stop and should_stop():
            break
        if progress:
            progress(index, len(paths), path)
        if Path(path).suffix.lower() not in metadata_fix.WRITABLE:
            done["unknown"].append(path)
            continue
        try:
            found = inspect(path)
            song = identify(path, finder, entries.get(path))
            if song is None:
                done["unknown"].append(path)
                continue
            values = {"title": deezer_dl.song_title(song), "artist": song.get("ART_NAME"), "album": song.get("ALB_TITLE")}
            added = {key: values[key] for key in found["missing"] if values.get(key)}
            wrote = False
            if added:
                def change(audio, added=added):
                    if audio.tags is None:
                        audio.add_tags()
                    for key, value in added.items():
                        audio[key] = value

                metadata_fix._apply(path, change, list(added), conn)
                wrote = True
            if "cover" in found["missing"]:
                cover = deezer_dl._cover(song)
                if cover and folder_cover(path) is None:
                    wrote = metadata_fix.write_cover(path, cover, conn) or wrote
            (done["fixed"] if wrote else done["unknown"]).append(path)
            _save(conn, path, inspect(path, _writes_replaygain(), decode=False))
        except Exception as e:
            done["errors"].append(f"{path}: {e}")
    return done


def measure_replaygain(conn, paths, progress=None, should_stop=None) -> dict:
    """Measures and writes ReplayGain, as the sound analysis does for new files."""
    from core import organise

    done = {"fixed": [], "unknown": [], "errors": []}
    for index, path in enumerate(paths, start=1):
        if should_stop and should_stop():
            break
        if progress:
            progress(index, len(paths), path)
        try:
            organise._replaygain(conn, path)
            state = conn.execute("SELECT state FROM track_loudness WHERE path=?", (path,)).fetchone()
            (done["fixed"] if state and state["state"] == "written" else done["unknown"]).append(path)
            _save(conn, path, inspect(path, True, decode=False))
        except Exception as e:
            done["errors"].append(f"{path}: {e}")
    return done


def _album_cover(path, finder, entry=None):
    """Deezer's 1200 px cover of the album this file is from, or None."""
    from core import deezer_dl

    song = identify(path, finder, entry)
    return deezer_dl._cover(song) if song else None


def upgrade_covers(conn, folders, entries=None, progress=None, should_stop=None, in_folder=None) -> dict:
    """Gives each folder Deezer's 1200 px cover: in its cover file when it has one,
    else in a new cover.jpg (`in_folder`, the setting by default) or in the tags of
    each file, which rewrites them. A folder whose album is not found, or whose
    Deezer cover is no bigger, is left as it is."""
    from core import download_repair, metadata_fix
    from core.utils import FILES_LOCK

    entries = entries or {}
    done = {"fixed": [], "unknown": [], "errors": []}
    finder = download_repair._Finder()
    in_folder = cover_folder_setting() if in_folder is None else in_folder
    small = {}
    for row in conn.execute("SELECT path, cover_px FROM file_health WHERE damaged='' AND cover_px > 0 AND cover_px < ?",
                            (GOOD_COVER,)):
        small.setdefault(str(Path(row["path"]).parent), []).append(row)
    for index, folder in enumerate(folders, start=1):
        if should_stop and should_stop():
            break
        if progress:
            progress(index, len(folders), folder)
        files = [r["path"] for r in small.get(folder, [])]
        if not files:
            continue
        try:
            cover = _album_cover(files[0], finder, entries.get(files[0]))
            size = image_px(cover) if cover else 0
            if size <= min(r["cover_px"] for r in small[folder]):
                done["unknown"].append(folder)
                continue
            # Navidrome shows a cover file before the embedded cover.
            outside = folder_cover(files[0]) or (Path(folder) / "cover.jpg" if in_folder else None)
            if outside is not None:
                # Deezer's cover is a JPEG: a PNG cover file gives way to a .jpg one.
                target = outside.with_suffix(".jpg")
                temporary = outside.with_name(outside.name + ".new")
                temporary.write_bytes(cover)
                with FILES_LOCK:
                    os.replace(temporary, target)
                    if target != outside:
                        outside.unlink(missing_ok=True)
            for path in files:
                if outside is None:
                    metadata_fix.write_cover(path, cover, conn)
                _save(conn, path, inspect(path, _writes_replaygain(), decode=False))
            done["fixed"].append(folder)
        except Exception as e:
            done["errors"].append(f"{folder}: {e}")
    return done


# --- Tasks --------------------------------------------------------------------

FIXES = {
    "damaged": "Download damaged files again",
    "tags": "Fill in missing tags",
    "replaygain": "Add missing ReplayGain",
    "covers": "Replace small covers",
}


def days_setting() -> int:
    from core.config import load_config

    try:
        days = int(load_config().get("file_check_days", DEFAULT_DAYS))
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return days if days in DAY_CHOICES else DEFAULT_DAYS


def cover_folder_setting() -> bool:
    from core.config import as_flag, load_config

    return as_flag(load_config().get("cover_in_folder"), default=False)


def autofix_setting() -> bool:
    from core.config import as_flag, load_config

    return as_flag(load_config().get("file_check_autofix"), default=False)


def _entries():
    from core import mix_builder

    return {entry["path"]: entry for entry in mix_builder.library_entries() if entry.get("path")}


def _fix(conn, what, entries, found, say, stop) -> str:
    """Runs one fix on what the report lists; returns its summary."""
    def progress(index, total, path):
        say(f"{FIXES[what]}: {index}/{total} {Path(path).name}", round(index * 100 / max(total, 1)))

    if what == "damaged":
        done = redownload(conn, [d["path"] for d in found["damaged"]], entries, progress, stop)
    elif what == "tags":
        done = fill_tags(conn, [d["path"] for d in found["missing_tags"]], entries, progress, stop)
    elif what == "replaygain":
        done = measure_replaygain(conn, found["missing_replaygain"], progress, stop)
    else:
        done = upgrade_covers(conn, [c["folder"] for c in found["small_covers"]], entries, progress, stop)
    parts = [f"{len(done['fixed'])} fixed"]
    if done["unknown"]:
        parts.append(f"{len(done['unknown'])} not found on Deezer, left as they are")
    if done["errors"]:
        parts.append(f"{len(done['errors'])} errors")
        for error in done["errors"][:20]:
            logger.warning("%s: %s", FIXES[what], error)
    return f"{FIXES[what]}: {', '.join(parts)}"


def _summary(found) -> str:
    parts = []
    if found["damaged"]:
        parts.append(f"{len(found['damaged'])} damaged")
    if found["missing_tags"]:
        parts.append(f"{len(found['missing_tags'])} missing tags")
    if found["missing_replaygain"]:
        parts.append(f"{len(found['missing_replaygain'])} without ReplayGain")
    if found["small_covers"]:
        count = len(found["small_covers"])
        parts.append(f"{count} album{'s' if count != 1 else ''} with a small cover")
    return ", ".join(parts) or "nothing to fix"


def start(task_id, fixes=(), account=None, check_first=True) -> bool:
    """Checks the library (unless `check_first` is off), then runs `fixes`. With none
    asked and the automatic repair on, the check fixes what it found, except covers.
    False when a check or fix already runs."""
    if not _running.acquire(blocking=False):
        return False

    def say(message, progress=None, **kw):
        config.push_task_event(task_id, message, progress=progress, stage=kw.pop("stage", "files"), check_cancel=False, **kw)

    def stop():
        return config.cancel_requested(task_id)

    def runner():
        from core import deezer_dl

        conn = mixes_db.connect()
        try:
            entries = _entries()
            if check_first:
                result = check(conn, list(entries), should_stop=stop,
                               progress=lambda i, n: say(f"Checking files: {i}/{n}", round(i * 100 / max(n, 1))))
                if result["cancelled"]:
                    config.finish_cancelled(task_id, f"Cancelled after {result['checked']} files: those stay checked")
                    return
            found = report(conn)
            wanted = list(fixes) or (["damaged", "tags", "replaygain"] if autofix_setting() else [])
            no_deezer = "Add a Deezer account first, in Settings → Deezer accounts: it finds the files on Deezer"
            if not deezer_dl.download_arl(account) and set(wanted) - {"replaygain"}:
                # Finding a file's Deezer track takes a signed-in account.
                wanted = [w for w in wanted if w == "replaygain"]
                if fixes and not wanted:
                    say(no_deezer, stage="error", done=True, error=True)
                    return
                say(f"Only ReplayGain is fixed. {no_deezer}")
            summaries = []
            with deezer_dl.using(account):
                for what in wanted:
                    if stop():
                        break
                    summaries.append(_fix(conn, what, entries, found, say, stop))
                    found = report(conn)
            if stop():
                config.finish_cancelled(task_id, "Cancelled: what was fixed stays fixed")
                return
            if summaries:
                message = "; ".join(summaries) + ". Refresh the library so Navidrome reads them again"
            else:
                message = f"Checked {found['files']} files: {_summary(found)}"
                if issue_count(found) or found["small_covers"]:
                    message += ". Fix them in Settings → Maintenance → Check files"
            say(message, 100, stage="done", done=True)
        except Exception as e:
            logger.error("Check files stopped: %s", e)
            say(f"Stopped: {e}", stage="error", done=True, error=True)
        finally:
            conn.close()
            _running.release()

    threading.Thread(target=runner, daemon=True, name="file-health").start()
    return True


def tick() -> bool:
    """From the scheduler: starts the automatic check when it is due."""
    days = days_setting()
    if not days or is_running():
        return False
    conn = mixes_db.connect()
    try:
        last = mixes_db.get_meta(conn, "file_check_at") or 0
    finally:
        conn.close()
    if time.time() - last < days * 86400:
        return False
    from core import deezer_accounts

    task_id = config.create_task("Check files", kind="library", cancellable=True)
    return start(task_id, account=deezer_accounts.download_id())
