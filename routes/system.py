import json
import threading
import time

from flask import (
    Blueprint,
    Response,
    flash,
    jsonify,
    redirect,
    request,
    send_from_directory,
    url_for,
)
from core.config import (
    COVERS_DIR,
    LIBRARY_CACHE_FILE,
    PLAYLIST_IDS_FILE,
    PREVIEW_STATE_FILE,
    TASKS,
    as_flag,
    clear_dedup_choices_file,
    clear_dedup_report_file,
    clear_library_cache_file,
    clear_playlists_and_covers,
    clear_preview_state_file,
    create_task,
    data_file,
    follow_task,
    kept_config_keys,
    load_config,
    mark_whats_new_seen,
    cancel_requested,
    finish_cancelled,
    list_tasks,
    request_cancel,
    push_task_event,
    push_task_payload,
    push_task_row_update,
    save_config,
)
from core.version import get_app_version, get_latest_available_version
from core import deezer_dl
from core import download_queue
from core import scheduler
from routes.auth import my_download_account
from core import users
from routes.auth import admin_only, me, refused
from routes.playlists import playlist_refused, render_app

system_bp = Blueprint("system", __name__)


@system_bp.get("/favicon.ico")
def favicon():
    return "", 204


@system_bp.get("/covers/<path:filename>")
def serve_cover(filename):
    # Covers are named after the playlist ID and rarely change: let the browser keep them for a day.
    return send_from_directory(COVERS_DIR, filename, max_age=86400)


@system_bp.get("/health")
def health():
    return jsonify({"ok": True})


@system_bp.get("/api/version")
def version_route():
    return jsonify({"version": get_app_version()})


@system_bp.get("/api/latest-version")
def latest_version_route():
    result = get_latest_available_version()
    return jsonify({
        "current_version": get_app_version(),
        "latest_version": result["version"],
        "url": result["url"],
        "source": result["source"],
        "update_available": result["version"] is not None,
    })


# Each stream is closed after this long; the browser reconnects and resumes
# after the last event it got. Reverse proxies often cut long-lived responses.
STREAM_SEGMENT_SECONDS = 45


def may_see(task) -> bool:
    """A task is its starter's, and an Admin's; one the app started itself (no owner) is everyone's,
    unless it is about a playlist: then it is the playlist's."""
    owner, pid = task.get("owner"), task.get("playlist_id")
    if not owner and not pid:
        return True
    if owner and owner == (me() or {}).get("id") or users.can(me(), "admin"):
        return True
    if owner:
        return False
    from core import account_context
    from core.deezer import accounts_for

    return account_context.may_see_playlist({"accounts": accounts_for(pid)})


def task_of(task_id):
    """The task, or None when there is none or it is another account's."""
    task = TASKS.get(task_id)
    return task if task and may_see(task) else None


@system_bp.get("/tasks/<task_id>/stream")
def task_stream(task_id):
    # EventSource sends Last-Event-ID when it reconnects by itself; "from" is
    # used when the page has to open a new stream.
    last_id = request.headers.get("Last-Event-ID", "")
    from_arg = request.args.get("from", "")
    start = int(last_id) + 1 if last_id.isdigit() else int(from_arg) if from_arg.isdigit() else 0

    seen = task_of(task_id) is not None  # asked here: the stream below runs after the request

    def generate():
        yield "retry: 1500\n\n"
        if not seen:
            yield 'data: {"type":"status","message":"Task not found","done":true,"error":true}\n\n'
            return
        deadline = time.monotonic() + STREAM_SEGMENT_SECONDS
        for index, event in follow_task(task_id, start=start, keepalive=10):
            if event is None:
                yield ": keepalive\n\n"
            else:
                # The page's clock may differ from the server's: elapsed time and speed
                # are worked out from these, also when a reload replays the events.
                task = TASKS.get(task_id) or {}
                enriched = {**event, "server_now": time.time(), "created_at": task.get("created_at"),
                            "finished_at": task.get("finished_at"), "cancellable": task.get("cancellable", False)}
                yield f"id: {index}\ndata: {json.dumps(enriched, ensure_ascii=False)}\n\n"
            if time.monotonic() > deadline:
                return

    return Response(generate(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@system_bp.post("/api/tasks/<task_id>/cancel")
def cancel_task_route(task_id):
    if task_of(task_id) is None:
        return jsonify({"ok": False, "error": "Unknown task"}), 404
    if not request_cancel(task_id):
        return jsonify({"ok": False, "error": "This task cannot be stopped"}), 409
    return jsonify({"ok": True})


@system_bp.get("/api/tasks")
def tasks_route():
    return jsonify({"ok": True, "tasks": list_tasks(allow=may_see)})


# What Settings edits, for the form and the API.
SETTINGS_KEYS = ("scan_dirs", "playlists_base_dir", "playlist_ids_file", "library_cache_file", "preview_state_file",
                 "host_to_navidrome_roots", "deezer_dl_dir", "library_workers_per_dir", "match_workers",
                 "release_refresh_hours", "download_workers", "metadata_workers", "auto_refresh_library",
                 "write_replaygain", "file_check_days", "file_check_autofix",
                 "cover_in_folder")
# key: (default, lowest)
_NUMBERS = {"library_workers_per_dir": (2, 1), "match_workers": (4, 1), "release_refresh_hours": (24, 0),
            "download_workers": (4, 1), "metadata_workers": (4, 1), "file_check_days": (7, 0)}
# What the menus of Settings offer; the API takes the same values.
SETTING_CHOICES = {
    "library_workers_per_dir": (1, 2, 4, 6, 8, 12, 16),
    "download_workers": (1, 2, 4, 6, 8),
    "metadata_workers": (1, 2, 4, 6, 8, 12, 16),
    "match_workers": (1, 2, 4, 6, 8, 12, 16),
    "release_refresh_hours": (6, 12, 24, 48, 168, 0),
    "file_check_days": (1, 3, 7, 14, 30, 0),
}


def settings_values() -> dict:
    cfg = load_config()
    return {key: cfg.get(key) for key in SETTINGS_KEYS}


def save_settings_values(values: dict) -> dict:
    """Saves the settings, from the form or the API, and returns them. A value
    that should be a number and is not raises ValueError."""
    deezer_dl_dir = str(values.get("deezer_dl_dir") or "").strip()
    if "://" in deezer_dl_dir:
        # The address of the old separate downloader: not a folder.
        deezer_dl_dir = ""
    mappings = []
    for mapping in values.get("host_to_navidrome_roots") or []:
        if isinstance(mapping, dict):
            host, navidrome = str(mapping.get("host") or "").strip(), str(mapping.get("navidrome") or "").strip()
            if host and navidrome:
                mappings.append({"host": host, "navidrome": navidrome})
    numbers = {}
    for key, (default, lowest) in _NUMBERS.items():
        raw = values.get(key)
        try:
            number = max(lowest, int(raw if raw not in (None, "") else default))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{key} must be a number") from None
        # No more than the menu offers, from the form as from the API: each
        # worker is a thread.
        numbers[key] = min(number, max(SETTING_CHOICES[key]))
    cfg = {
        "scan_dirs": [str(x).strip() for x in values.get("scan_dirs") or [] if str(x).strip()],
        "playlists_base_dir": str(values.get("playlists_base_dir") or "").strip(),
        # Inside DATA_DIR only: the app rewrites and deletes these files.
        "playlist_ids_file": str(data_file(str(values.get("playlist_ids_file") or "").strip(), PLAYLIST_IDS_FILE)),
        "library_cache_file": str(data_file(str(values.get("library_cache_file") or "").strip(), LIBRARY_CACHE_FILE)),
        "preview_state_file": str(data_file(str(values.get("preview_state_file") or "").strip(), PREVIEW_STATE_FILE)),
        "host_to_navidrome_roots": mappings,
        "deezer_dl_dir": deezer_dl_dir,
        "auto_refresh_library": as_flag(values.get("auto_refresh_library")),
        "write_replaygain": as_flag(values.get("write_replaygain"), default=False),
        "file_check_autofix": as_flag(values.get("file_check_autofix"), default=False),
        "cover_in_folder": as_flag(values.get("cover_in_folder"), default=False),
        **numbers,
        **kept_config_keys(),
    }
    save_config(cfg)
    scheduler.restart()
    return settings_values()


@system_bp.route("/config", methods=["GET", "POST"])
def config_view():
    if request.method == "POST":
        if not users.can(me(), "admin"):
            return refused("Only an Admin changes the server's settings.")
        form = request.form
        values = {
            "scan_dirs": form.get("scan_dirs", "").splitlines(),
            "host_to_navidrome_roots": [{"host": h, "navidrome": n} for h, n in
                                        zip(form.getlist("mapping_host[]"), form.getlist("mapping_navidrome[]"))],
            **{key: form.get(key, "") for key in SETTINGS_KEYS if key not in ("scan_dirs", "host_to_navidrome_roots")},
        }
        try:
            save_settings_values(values)
        except ValueError as e:
            # Settings saves with fetch: a redirect would read as saved.
            return jsonify({"ok": False, "error": str(e)}), 400
        flash("Configuration saved")
        return redirect(url_for("system.config_view"))

    return render_app("settings")


@system_bp.get("/api/scheduler/status")
def scheduler_status():
    from flask import session

    from core import account_context
    from core.deezer import load_playlists

    account = account_context.resolve(request, session)
    # An account without a profile has no playlists (as on the dashboard), not all of them.
    playlists = [p for p in load_playlists() if account and (not p.get("accounts") or account in p["accounts"])]
    state = scheduler.get_status()
    result = []
    enabled_count = 0
    for pl in playlists:
        pid = pl["id"]
        s = state.get(pid, {})
        enabled = bool(pl.get("auto_scan_enabled"))
        if enabled:
            enabled_count += 1
        result.append({
            "id": pid,
            "title": pl.get("title", ""),
            "auto_scan_enabled": enabled,
            "auto_scan_interval_minutes": pl.get("auto_scan_interval_minutes") or 60,
            "auto_download_after_scan": bool(pl.get("auto_download_after_scan")),
            "next_run_at": s.get("next_run_at"),
            "last_run_at": s.get("last_run_at"),
        })
    return jsonify({"playlists": result, "enabled_count": enabled_count})


def _clear_all():
    clear_playlists_and_covers()
    clear_library_cache_file()


# Reset data, in Settings and the API: what each one clears, and what it says.
CLEARS = {
    "library-cache": (clear_library_cache_file, "music_library_cache cleared"),
    "preview-state": (clear_preview_state_file, "playlist_preview_state cleared"),
    "playlists": (clear_playlists_and_covers, "Playlists, covers and playlist_preview_state cleared"),
    "all": (_clear_all, "All cleared: playlists, covers, playlist_preview_state and music_library_cache"),
    "dedup-report": (clear_dedup_report_file, "dedup_report cleared"),
    "dedup-choices": (clear_dedup_choices_file, "dedup_choices cleared"),
}


def clear(what) -> str:
    action, message = CLEARS[what]
    action()
    return message


def _clear_route(what):
    flash(clear(what))
    return redirect(url_for("system.config_view"))


@system_bp.post("/admin/clear/library-cache")
@admin_only
def clear_library_cache_route():
    return _clear_route("library-cache")


@system_bp.post("/admin/clear/preview-state")
@admin_only
def clear_preview_state_route():
    return _clear_route("preview-state")


@system_bp.post("/admin/clear/playlists")
@admin_only
def clear_playlists_route():
    return _clear_route("playlists")


@system_bp.post("/admin/clear/all")
@admin_only
def clear_all_route():
    return _clear_route("all")


@system_bp.post("/admin/clear/dedup-report")
@admin_only
def clear_dedup_report_route():
    return _clear_route("dedup-report")


@system_bp.post("/admin/clear/dedup-choices")
@admin_only
def clear_dedup_choices_route():
    return _clear_route("dedup-choices")


KIND_NAMES = {"track": "track", "album": "album", "artist": "discography"}


def _push_download(task_id, stage, message, progress=None, short=None, done=False, error=False, summary=None):
    payload = {
        "type": "status",
        "stage": stage,
        "message": message,
        "progress": progress,
        "short": short,
        "done": done,
        "error": error,
        "timestamp": int(time.time()),
    }
    if summary is not None:
        payload["summary"] = summary
    push_task_payload(task_id, payload)


def _final_message(kind, summary):
    label = summary.get("label") or ""
    if kind == "track":
        if summary.get("already"):
            return f"Already downloaded: {label}"
        note = summary.get("note")
        return f"Downloaded: {label}{f' ({note[0].lower()}{note[1:]})' if note else ''}"
    saved, total, failed = summary.get("saved", 0), summary.get("total", 0), summary.get("failed") or []
    replaced = len(summary.get("replaced") or [])
    extra = f", {replaced} from another release" if replaced else ""
    if failed:
        return f"{label}: {saved}/{total} tracks saved{extra}, {len(failed)} failed ({', '.join(failed[:3])}{'…' if len(failed) > 3 else ''})"
    return f"Downloaded: {label} ({saved} track{'s' if saved != 1 else ''}{extra})"


def _start_download(kind, music_id, label="", playlist_id=None, deezer_account=None):
    """Queues a download and follows it in a task visible in Activity."""
    label = (label or "").strip()[:120] or f"{KIND_NAMES[kind]} {music_id}"
    task_id = create_task(f"Download: {label}", kind="download", playlist_id=playlist_id)
    _push_download(task_id, "queued", "Queued", short="Queued")

    def on_progress(stage, message, progress, short):
        _push_download(task_id, stage, message, progress, short)

    def on_done(_task, summary, error):
        if error:
            _push_download(task_id, "error", f"Download failed: {error}", done=True, error=True)
            return
        if playlist_id and kind == "track":
            # The drawer row shows the track as downloaded right away.
            from core.deezer import mark_preview_rows_downloaded

            for row in mark_preview_rows_downloaded(playlist_id, {str(music_id)}):
                push_task_row_update(task_id, row)
        _push_download(
            task_id, "done", _final_message(kind, summary), 100, done=True, summary=summary,
        )

    download_queue.enqueue_download(kind, music_id, on_done=on_done, on_progress=on_progress, deezer_account=deezer_account)
    return task_id


def _download_request(kind, music_id):
    data = request.get_json(silent=True) or {}
    if kind not in KIND_NAMES:
        return jsonify({"error": "invalid type"}), 400
    if not str(music_id).isdigit():
        return jsonify({"error": "invalid id"}), 400
    account = my_download_account()
    if not deezer_dl.download_arl(account):
        return jsonify({"error": "No Deezer account for the downloads: add one in Settings → Deezer accounts."}), 400
    playlist_id = str(data.get("playlist_id") or "").strip() or None
    if playlist_id and playlist_refused(playlist_id):  # the body is not covered by the URL guard
        return jsonify({"error": "This playlist is not on your profiles."}), 403
    task_id = _start_download(kind, str(music_id), str(data.get("label") or ""), playlist_id, account)
    return jsonify({"task_id": task_id})


@system_bp.post("/api/whats-new/seen")
def whats_new_seen_route():
    mark_whats_new_seen()
    return jsonify({"ok": True})


def _albums_message(albums):
    """What sorting the album folders did, in one sentence part."""
    parts = []
    if albums["sorted"]:
        parts.append(f"{len(albums['sorted'])} mixed folder{'s' if len(albums['sorted']) != 1 else ''} sorted")
    if albums["tagged"]:
        parts.append(f"{albums['tagged']} clean file{'s' if albums['tagged'] != 1 else ''} tagged")
    if albums["refill"]:
        parts.append(f"{len(albums['refill'])} album{'s' if len(albums['refill']) != 1 else ''} queued for their missing tracks")
    if albums["left"]:
        parts.append(f"{len(albums['left'])} left in place (already in the other folder)")
    if albums["errors"]:
        parts.append(f"{len(albums['errors'])} folder errors")
    return f"albums: {', '.join(parts)}" if parts else "albums: none mixed"


@system_bp.post("/deezer-dl/repair/start")
def repair_downloads_start():
    """Finds the files the faulty decryption of 1.10.0 to 1.11.0 broke, and
    downloads them again; then sorts the album folders where two releases with
    one name were mixed before 1.21.1 (core/download_sort.py)."""
    from core import download_repair, download_sort

    account = my_download_account()
    if not deezer_dl.download_arl(account):
        return jsonify({"ok": False, "error": "Add a Deezer account first, in Settings → Deezer accounts: the files are downloaded again"}), 400
    if download_repair.is_running() or download_sort.is_running():
        return jsonify({"ok": False, "error": "A repair is already running"}), 409
    task_id = create_task("Repair downloads", kind="download", cancellable=True)
    threading.Thread(target=_run_repair, args=(task_id, account), daemon=True).start()
    return jsonify({"task_id": task_id})


def _run_repair(task_id, account):
    from core import download_repair, download_sort

    def progress(message, percent):
        push_task_event(task_id, message, stage="repair", progress=percent, check_cancel=False)

    albums = None
    try:
        with deezer_dl.using(account):
            summary = download_repair.repair_downloads(progress=progress, should_stop=lambda: cancel_requested(task_id))
            if not summary.get("cancelled"):
                albums = download_sort.sort_albums(progress=progress, should_stop=lambda: cancel_requested(task_id))
    except Exception as e:
        push_task_event(task_id, f"Repair failed: {e}", stage="error", done=True, error=True)
        return
    # A sorted folder is no longer mixed, so a later click would not queue
    # its albums: they are queued now, even when the rest was cancelled.
    for album in (albums or {}).get("refill") or []:
        _start_download("album", album["id"], album["label"], deezer_account=account)
    repaired, unknown, errors = summary["repaired"], summary["unknown"], summary["errors"]
    if summary.get("cancelled"):
        finish_cancelled(task_id, f"Cancelled: {summary['fine'] + len(repaired)} files checked, {len(repaired)} repaired. Click again to go on from there")
        return
    if albums["cancelled"]:
        finish_cancelled(task_id, f"Cancelled while sorting the albums: {_albums_message(albums)}. Click again to go on from there")
        return
    parts = [f"{len(repaired)} repaired", f"{summary['fine']} already fine"]
    if unknown:
        parts.append(f"{len(unknown)} not found on Deezer")
    if errors:
        parts.append(f"{len(errors)} errors")
    message = f"Checked {summary['checked']} files: {', '.join(parts)}; {_albums_message(albums)}"
    if repaired or albums["moved"] or albums["tagged"]:
        message += ". Refresh the library so Navidrome reads them again"
    push_task_event(task_id, message, stage="done", progress=100, done=True,
                    error=bool(errors or albums["errors"]) and not (repaired or albums["sorted"]))


# --- Check files (core/file_health.py) ----------------------------------------

FILES_SHOWN = 100


@system_bp.get("/api/files/health")
def files_health_route():
    """What the last check found; each list cut to its first entries, with its full count."""
    from core import file_health, mixes_db

    conn = mixes_db.connect()
    try:
        found = file_health.report(conn)
    finally:
        conn.close()
    for key in ("damaged", "missing_tags", "missing_replaygain", "small_covers"):
        found[key + "_count"] = len(found[key])
        found[key] = found[key][:FILES_SHOWN]
    found["deezer"] = bool(deezer_dl.download_arl(my_download_account()))
    return jsonify(found)


@system_bp.post("/api/files/health/check")
def files_health_check():
    """Checks the files new or changed since the last check."""
    return _files_health_start("Check files", (), check_first=True)


@system_bp.post("/api/files/health/fix")
def files_health_fix():
    """Runs the fixes asked for, {"fixes": [...]}, on what the last check found."""
    from core import file_health

    fixes = (request.get_json(silent=True) or {}).get("fixes")
    if not isinstance(fixes, list) or not fixes or not set(fixes) <= set(file_health.FIXES):
        return jsonify({"ok": False, "error": f"fixes must list some of: {', '.join(file_health.FIXES)}"}), 400
    return _files_health_start(file_health.FIXES[fixes[0]] if len(fixes) == 1 else "Fix files", fixes, check_first=False)


def _files_health_start(title, fixes, check_first):
    from core import download_repair, file_health

    if file_health.is_running() or download_repair.is_running():
        return jsonify({"ok": False, "error": "A check or a repair of the files is already running"}), 409
    task_id = create_task(title, kind="library", cancellable=True)
    if not file_health.start(task_id, fixes, my_download_account(), check_first):
        return jsonify({"ok": False, "error": "A check of the files is already running"}), 409
    return jsonify({"ok": True, "task_id": task_id})


@system_bp.route("/deezer-dl/track/<track_id>", methods=["POST"])
def deezer_dl_track(track_id):
    return _download_request("track", track_id)


@system_bp.get("/deezer-dl/queue")
def deezer_dl_queue():
    """The downloads in progress and the ones already done.

    Same shape as the queue of the separate downloader, so the pages reading
    it did not have to change."""
    # Each account sees the downloads of its own Deezer account; an Admin sees all.
    mine = my_download_account()
    allow = None if users.can(me(), "admin") else (lambda task: task.deezer_account == mine)
    return jsonify(download_queue.queue_snapshot(allow))


@system_bp.post("/deezer-dl/download/start")
def deezer_dl_download_start():
    data = request.get_json(silent=True) or {}
    kind = str(data.get("type") or "").strip().lower()
    return _download_request(kind, str(data.get("music_id") or "").strip())
