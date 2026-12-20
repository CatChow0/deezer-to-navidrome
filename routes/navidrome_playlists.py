"""The playlists a Navidrome user made by hand: their cover and their tracks, read
from Navidrome as that user, and Reorder, the one change the app makes to them, when
the user publishes it. A playlist of another user is never shown nor changed, even
to an account that is an admin in Navidrome."""
import threading

from flask import Blueprint, Response, g, jsonify, request

from core import account_context, crypto, nd_accounts, organise, publish, subsonic
from routes.auth import refused

navidrome_playlists_bp = Blueprint("navidrome_playlists", __name__)


def profile_refused(account_id):
    if account_id and account_id not in account_context.own_profiles(g.get("user")):
        return refused("This profile is not yours.")
    return None


@navidrome_playlists_bp.before_request
def _only_your_profiles():
    return profile_refused((request.view_args or {}).get("account_id"))


def _client(account_id):
    try:
        return publish._client(account_id)
    except (nd_accounts.AccountError, crypto.DecryptError):
        return None


@navidrome_playlists_bp.get("/navidrome/cover/<account_id>/<path:cover_id>")
def cover(account_id, cover_id):
    client = _client(account_id)
    if client is None:
        return Response(status=404)
    try:
        data, kind = client.binary("getCoverArt", id=cover_id, size=300)
    except subsonic.SubsonicError:
        return Response(status=404)
    if not kind.startswith("image/"):
        return Response(status=404)
    response = Response(data, mimetype=kind)
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


def _own_playlist(account_id, navidrome_id):
    """(client, the playlist, its entries) read from Navidrome as this user, or
    (None, an error answer, None): a playlist of another user is not found."""
    account = nd_accounts.get(account_id)
    client = _client(account_id)
    if account is None or client is None:
        return None, (jsonify({"ok": False, "error": "This account cannot sign in to Navidrome"}), 404), None
    try:
        found = client.call("getPlaylist", id=navidrome_id).get("playlist") or {}
    except subsonic.SubsonicError as e:
        return None, (jsonify({"ok": False, "error": e.message}), 404), None
    if str(found.get("owner") or "").lower() != account["username"].lower():
        return None, (jsonify({"ok": False, "error": "Not found."}), 404), None
    entries = found.get("entry") or []
    return client, found, entries if isinstance(entries, list) else [entries]


@navidrome_playlists_bp.get("/api/navidrome/playlists/<account_id>/<navidrome_id>")
def playlist(account_id, navidrome_id):
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    return jsonify({"ok": True, "playlist": {
        "id": found.get("id"), "name": found.get("name") or "", "owner": found.get("owner") or "",
        "comment": found.get("comment") or "", "song_count": int(found.get("songCount") or len(entries)),
        "duration": int(found.get("duration") or 0),
        "tracks": [{"title": e.get("title") or "", "artist": e.get("artist") or "", "album": e.get("album") or "",
                    "duration": int(e.get("duration") or 0)} for e in entries],
    }})


# --- Reorder: a draft here, written to the playlist only by publish -------------
# The order Navidrome plays now is the published one. Saved with the preview states,
# under a key no Deezer playlist can have: {"draft": [...], "curve": {...},
# "added": {key: {song, path, artist, title, album}} (tracks of the library filled
# in, not in the playlist until publish), "features": {song ID: {"sound": ...}},
# "genre": False when it must not count, "original": [keys] the order before the first
# publish, "filled": [song IDs] what publishing added to it: reset undoes both}.

_PROPOSING = set()
_PROPOSING_LOCK = threading.Lock()


def _order_tracks(entries, saved=None) -> list:
    """The entries as the ordering works on them, with the tempo and the genre
    Navidrome read in their tags and the sound measured from their file. A song
    twice in the playlist is two tracks."""
    saved = saved or {}
    sounds = saved.get("features") or {}
    seen, tracks = {}, []
    for entry in entries:
        song = str(entry.get("id") or "")
        seen[song] = seen.get(song, 0) + 1
        artist, title, album = entry.get("artist") or "", entry.get("title") or "", entry.get("album") or ""
        genres = entry.get("genres") if isinstance(entry.get("genres"), list) else []
        artist_key, album_key = organise.artist_album_keys(artist, album)
        tracks.append({"key": f"s:{song}#{seen[song]}", "song": song, "name": f"{artist} - {title}" if artist else title,
                       "artist": artist, "title": title, "album": album,
                       "bpm": float(entry["bpm"]) if entry.get("bpm") else None,
                       "genre": entry.get("genre") or (genres[0].get("name") if genres else None) or None,
                       "genre_off": saved.get("genre") is False,
                       "sound": (sounds.get(song) or {}).get("sound"),
                       "artist_key": artist_key, "album_key": album_key})
    return tracks


def _added_tracks(saved) -> list:
    """The tracks of the library filled into the draft, as tracks."""
    found = []
    for key, entry in (saved.get("added") or {}).items():
        artist, title, album = entry.get("artist") or "", entry.get("title") or "", entry.get("album") or ""
        artist_key, album_key = organise.artist_album_keys(artist, album)
        found.append({"key": key, "song": entry.get("song"), "path": entry.get("path"), "added": True,
                      "name": f"{artist} - {title}" if artist else title, "artist": artist, "title": title,
                      "album": album, "bpm": entry.get("bpm"), "genre": entry.get("genre"), "sound": entry.get("sound"),
                      "genre_off": saved.get("genre") is False, "artist_key": artist_key, "album_key": album_key})
    return found


def _draft_key(account_id, navidrome_id) -> str:
    return f"navidrome:{account_id}:{navidrome_id}"


def _shown(tracks, saved) -> list:
    """The order on screen: the draft (with what was filled in), else Navidrome's."""
    draft = saved.get("draft")
    if not draft:
        return tracks
    by_key = {track["key"]: track for track in tracks + _added_tracks(saved)}
    present = [track["key"] for track in tracks]
    kept = [key for key in organise.reconcile(draft, present + [k for k in by_key if k not in present])
            if not key.startswith("f:") or key in set(draft)]
    return [by_key[key] for key in kept]


def _order_payload(account_id, navidrome_id, tracks, saved) -> dict:
    with _PROPOSING_LOCK:
        proposing = _draft_key(account_id, navidrome_id) in _PROPOSING
    return {"ok": True, **organise.view(_shown(tracks, saved), tracks, "draft" if saved.get("draft") else "navidrome",
                                        curve=saved.get("curve"), source="navidrome", proposing=proposing,
                                        genre=saved.get("genre") is not False, can_reset=bool(saved.get("original")),
                                        can_edit=True)}


def _order_answer(account_id, navidrome_id, change=None):
    """Reads the playlist, applies `change(saved, tracks) -> saved` to what is saved
    (under the preview states' lock), and answers with the new picture. A change
    answers instead (an error) by returning a (response, code) pair: nothing is saved."""
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    key = _draft_key(account_id, navidrome_id)
    saved = organise.read_arrangement(key)
    if change is not None:
        refused_with = []

        def apply(current):
            result = change(current, _order_tracks(entries, current))
            if isinstance(result, tuple):
                refused_with.append(result)
                return current
            return result

        saved = organise.change_arrangement(key, apply)
        if refused_with:
            return refused_with[0]
    return jsonify(_order_payload(account_id, navidrome_id, _order_tracks(entries, saved), saved))


def _local_files(entries) -> dict:
    """song ID -> its file here: from Navidrome's database when it is mounted, else by
    artist and title in the library index."""
    from core import mix_builder, navidrome_db
    from core.stats_db import split_artists, track_key

    index, _ = navidrome_db.songs()
    by_id = {song_id: path for path, (song_id, _) in (index or {}).items()}
    library = None
    found = {}
    for entry in entries:
        song = str(entry.get("id") or "")
        path = by_id.get(song)
        if path is None:
            if library is None:
                library = mix_builder.library_copies()
            names = split_artists(entry.get("artist") or "")
            path = library.get(track_key(names, entry.get("title") or "")) if names and entry.get("title") else None
        if path:
            found[song] = path
    return found


def _without_draft(saved) -> dict:
    """What stays once a draft is gone: what was asked for and measured, and the way back."""
    return {key: saved[key] for key in ("curve", "features", "genre", "original", "filled") if key in saved}


@navidrome_playlists_bp.get("/api/navidrome/playlists/<account_id>/<navidrome_id>/order")
def order_read(account_id, navidrome_id):
    return _order_answer(account_id, navidrome_id)


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/propose")
def order_propose(account_id, navidrome_id):
    """A task: listens to the songs' files (cached), then saves the smoothest order as
    the draft. Nothing changes in Navidrome. 409 when a draft waits, unless `replace`."""
    from core.config import create_task, push_task_event

    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    replace = bool((request.get_json(silent=True) or {}).get("replace"))
    key = _draft_key(account_id, navidrome_id)
    if organise.read_arrangement(key).get("draft") and not replace:
        return jsonify({"ok": False, "error": "A draft is waiting: publish or discard it, or replace it.",
                        "draft": True}), 409
    with _PROPOSING_LOCK:
        if key in _PROPOSING:
            return jsonify({"ok": False, "error": "An order is already being proposed for this playlist."}), 409
        _PROPOSING.add(key)
    task_id = create_task(f"Reorder: {found.get('name') or ''}", kind="organise")

    def runner():
        from core import mixes_db

        try:
            files = _local_files(entries)
            conn = mixes_db.connect()
            sounds = {}
            try:
                for done, (song, path) in enumerate(files.items(), start=1):
                    push_task_event(task_id, f"Listening {done}/{len(files)}", stage="features",
                                    progress=round(done / max(1, len(files)) * 90))
                    sounds[song] = {"sound": organise.known_sound(conn, path)}
            finally:
                conn.close()
            push_task_event(task_id, "Looking for the smoothest order", stage="order", progress=92)
            # Searched before the save: that one holds the lock every draft is saved under.
            now = {**organise.read_arrangement(key), "features": sounds}
            order = organise.best_order(_order_tracks(entries, now), now.get("curve"))
            kept = []

            def save(saved):
                saved = {**saved, "features": sounds}
                if saved.get("draft") and not replace:
                    kept.append(True)
                    return saved
                return {**_without_draft(saved), "draft": order}

            organise.change_arrangement(key, save)
            push_task_event(task_id, "Your draft was kept: propose again to replace it" if kept
                            else "An order is proposed: review it, then publish it", stage="done", progress=100, done=True)
        except Exception as e:
            push_task_event(task_id, f"Reorder error: {e}", stage="error", done=True, error=True)
        finally:
            with _PROPOSING_LOCK:
                _PROPOSING.discard(key)

    threading.Thread(target=runner, daemon=True).start()
    return jsonify({"task_id": task_id})


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/draft")
def order_draft(account_id, navidrome_id):
    """The whole draft at once: `keys`, every track of the playlist exactly once, and
    any of the tracks filled in (leaving one out removes it)."""
    keys = (request.get_json(silent=True) or {}).get("keys")
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        return jsonify({"ok": False, "error": "keys must be a list of track keys"}), 400

    def change(saved, tracks):
        filled = [key for key in keys if key.startswith("f:")]
        if (sorted(key for key in keys if not key.startswith("f:")) != sorted(track["key"] for track in tracks)
                or len(set(filled)) != len(filled) or not set(filled) <= set(saved.get("added") or {})):
            return jsonify({"ok": False, "error": "The order must hold every track of the playlist exactly once: "
                                                  "reload it."}), 400
        return {**saved, "draft": keys,
                "added": {k: v for k, v in (saved.get("added") or {}).items() if k in set(filled)}}

    return _order_answer(account_id, navidrome_id, change)


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/discard")
def order_discard(account_id, navidrome_id):
    return _order_answer(account_id, navidrome_id, lambda saved, tracks: _without_draft(saved))


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/curve")
def order_curve(account_id, navidrome_id):
    """The intensity wanted along the playlist, for the next proposal (5 points, or null)."""
    from routes.playlists import _curve_from

    curve = _curve_from(request.get_json(silent=True) or {})
    if curve is False:
        return jsonify({"ok": False, "error": "points must be 5 numbers from 0 to 1, or null"}), 400
    return _order_answer(account_id, navidrome_id, lambda saved, tracks: {**saved, "curve": curve})


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/genre")
def order_genre(account_id, navidrome_id):
    """Whether the genre counts (`enabled`), in the next proposal and in what makes a jump."""
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return jsonify({"ok": False, "error": "enabled must be true or false"}), 400
    return _order_answer(account_id, navidrome_id, lambda saved, tracks: {**saved, "genre": enabled})


def _suggested(account_id, navidrome_id, entries, saved) -> tuple:
    from routes.playlists import _suggestions_for

    shown = _shown(_order_tracks(entries, saved), saved)
    return shown, _suggestions_for(("navidrome", account_id, navidrome_id, tuple(t["key"] for t in shown)), shown)


@navidrome_playlists_bp.get("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/suggestions")
def order_suggestions(account_id, navidrome_id):
    """Tracks of your library that bridge the jumps left in the order on screen."""
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    _, suggestions = _suggested(account_id, navidrome_id, entries, organise.read_arrangement(_draft_key(account_id, navidrome_id)))
    return jsonify({"ok": True, "suggestions": [organise.suggestion_view(after, c) for after, c in suggestions.items()],
                    "sound": organise.sound_status()})


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/fill")
def order_fill(account_id, navidrome_id):
    """Puts a suggested track right after `after` in the draft (`key` as the
    suggestions give it), or every suggestion with `all`. 409 when Navidrome has not
    scanned the file yet."""
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    body = request.get_json(silent=True) or {}
    key = _draft_key(account_id, navidrome_id)
    _, suggestions = _suggested(account_id, navidrome_id, entries, organise.read_arrangement(key))
    # Only what the server itself suggested: a request never names a file.
    wanted = suggestions if body.get("all") else {after: c for after, c in suggestions.items()
                                                  if after == body.get("after") and c["key"] == body.get("key")}
    if not wanted:
        return jsonify({"ok": False, "error": "That suggestion is gone: the order changed. Look again."}), 409
    account = nd_accounts.get(account_id)
    songs = {}
    for candidate in wanted.values():
        ids, _, _ = publish.resolve([{"matched": True, "local_path": candidate["path"]}], account, client)
        if ids:
            songs[candidate["key"]] = str(ids[0])
    if not songs:
        return jsonify({"ok": False, "error": "Navidrome has not scanned this file yet: try again after its next scan."}), 409

    def change(saved, tracks):
        order = [t["key"] for t in _shown(tracks, saved)]
        added = dict(saved.get("added") or {})
        for after, candidate in wanted.items():
            if candidate["key"] in songs and after in order and candidate["key"] not in order:
                order.insert(order.index(after) + 1, candidate["key"])
                added[candidate["key"]] = {"song": songs[candidate["key"]],
                                           **{k: candidate.get(k) for k in ("path", "artist", "title", "album", "bpm",
                                                                            "genre", "sound")}}
        return {**saved, "draft": order, "added": added}

    return _order_answer(account_id, navidrome_id, change)


def _write_songs(client, navidrome_id, songs):
    """Replaces the playlist's songs, keeping its ID; the error to answer, or None."""
    try:
        # With playlistId, createPlaylist replaces the songs and keeps the ID (as core.publish does).
        client.call("createPlaylist", playlistId=navidrome_id, songId=songs)
    except subsonic.SubsonicError as e:
        return jsonify({"ok": False, "error": f"Navidrome refused the new order: {e.message}"}), 502
    return None


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/publish")
def order_publish(account_id, navidrome_id):
    """Writes the draft's order, with what was filled in, to the playlist itself (same
    ID, same place in every app). If the playlist changed in Navidrome since, nothing
    is written: the draft is fitted to it and the owner reviews it again (409)."""
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    key = _draft_key(account_id, navidrome_id)
    saved = organise.read_arrangement(key)
    draft = saved.get("draft")
    if not draft:
        return jsonify({"ok": False, "error": "Nothing to publish: propose or change the order first."}), 400
    tracks = _order_tracks(entries, saved)
    fitted = [track["key"] for track in _shown(tracks, saved)]
    if fitted != draft:
        organise.change_arrangement(key, lambda current: {**current, "draft": fitted})
        return jsonify({"ok": False, "error": "This playlist changed in Navidrome since: the order was fitted to it, "
                                              "review it and publish again."}), 409
    by_key = {track["key"]: track for track in tracks + _added_tracks(saved)}
    # The way back is saved first: once Navidrome has the new order, the old one is nowhere else.
    before = {part: saved.get(part) for part in ("original", "filled")}
    back = {"original": before["original"] or [track["key"] for track in tracks],
            "filled": sorted({*(before["filled"] or []), *(by_key[k]["song"] for k in draft if k.startswith("f:"))})}
    organise.change_arrangement(key, lambda current: {**current, **back})
    refused_with = _write_songs(client, navidrome_id, [by_key[k]["song"] for k in draft])
    if refused_with:
        organise.change_arrangement(key, lambda current: {**current, **before})
        return refused_with
    # The songs filled in are the playlist's now: their sound stays known under their song ID.
    features = {**(saved.get("features") or {}),
                **{track["song"]: {"sound": track.get("sound")} for track in _added_tracks(saved) if track.get("song")}}
    saved = organise.change_arrangement(key, lambda current: {**_without_draft(current), "features": features})
    # Keyed again by their new places, as Navidrome lists them from now on.
    published = [{"id": by_key[k]["song"], **{f: by_key[k].get(f) for f in ("artist", "title", "album", "bpm", "genre")}}
                 for k in draft]
    return jsonify(_order_payload(account_id, navidrome_id, _order_tracks(published, saved), saved))


@navidrome_playlists_bp.post("/api/navidrome/playlists/<account_id>/<navidrome_id>/order/reset")
def order_reset(account_id, navidrome_id):
    """The playlist as it was before its first reorder: that order, without the tracks
    filled in. A song removed in Navidrome since stays out, one added there since
    waits at the end. The draft is dropped."""
    client, found, entries = _own_playlist(account_id, navidrome_id)
    if client is None:
        return found
    key = _draft_key(account_id, navidrome_id)
    saved = organise.read_arrangement(key)
    original = saved.get("original")
    if not original:
        return jsonify({"ok": False, "error": "This playlist was not reordered here: there is nothing to restore."}), 400
    by_key = {track["key"]: track for track in _order_tracks(entries, saved)}
    filled = set(saved.get("filled") or [])
    restored = organise.reconcile(original, [k for k, track in by_key.items()
                                             if k in set(original) or track["song"] not in filled])
    if not restored:
        return jsonify({"ok": False, "error": "None of the original tracks are in this playlist any more."}), 409
    refused_with = _write_songs(client, navidrome_id, [by_key[k]["song"] for k in restored])
    if refused_with:
        return refused_with
    organise.change_arrangement(key, lambda current: {part: value for part, value in _without_draft(current).items()
                                                      if part not in ("original", "filled")})
    return _order_answer(account_id, navidrome_id)
