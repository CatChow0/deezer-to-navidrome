"""The order Navidrome plays a playlist in: the smoothest one the app can propose,
the draft the owner edits, and the order published once they approve it.

The ordering is pure: no network, no file access, so it can be tried on real data
(core/mix_taste.py says the same of itself). What is known about each track -- its
tempo, its genre, and how it sounds where it starts and ends -- arrives as `features`;
`gather_features` and the sound cache below are the only parts that read files, and
they never reach the network.

Smooth means: a small change of tempo (measured in octaves, so 60 next to 120 is free),
the same genre group, two tracks about as intense as each other overall, the end of one
close in intensity and sound to the start of the next, and no artist or album right
after itself. A seam is directional: A then B
is not B then A.

Saved with the playlist's preview state, under "arrangement":
    {"keys": [...]       the published order (what .m3u8 and the API get),
     "draft": [...]      the order being edited, published by nothing but publish,
     "features": {...}   tempo, genre and sound by row key, found by the last proposal,
     "added": {...}      tracks of the library filled into the order, by key (f:...),
     "curve": {...},     the intensity the owner wants along the playlist
     "genre": False}     when the genre must not count (absent: it does)
"""
import hashlib
import json
import math
import os
import random
import threading
import time

from core.audio_tempo import tempo_distance
from core.stats_genres import genre_group
from core.stats_db import name_key, split_artists, track_key

UNKNOWN_SEAM = 0.5   # an unknown cue costs this: never 0, never a wall
TEMPO_WEIGHT = 2.0
GENRE_WEIGHT = 0.7
LEVEL_WEIGHT = 5.0   # the two tracks as a whole: a fade-out hides a loud track before a calm one from the edges
ENERGY_WEIGHT = 1.0
TIMBRE_WEIGHT = 1.0
REPEAT_COST = 0.6    # the same artist or album right after itself is a poor neighbour
SAME_TEMPO = 0.05    # octaves: under this, two tempos are the same
ROUGH_TEMPO = 0.15   # octaves: over this, the listener hears the jump
SAME_LEVEL = 0.07    # intensity of the body, 0..1. shortcut: set on simulated tracks, tune on a real library
ROUGH_LEVEL = 0.18
SAME_ENERGY = 0.12
ROUGH_ENERGY = 0.3   # intensity, 0..1: over this, calm after loud (or the reverse) is heard
SAME_TIMBRE = 0.2
ROUGH_TIMBRE = 0.45  # Hellinger distance of two spectra, 0..1
ROUGH_COST = 1.0     # a seam costing more than this counts as a jump for the optimiser
JUMP_PENALTY = 4.0   # how much worse one big jump is than several small ones
CURVE_WEIGHT = 25.0  # times the squared distance: near the curve is free to be smooth, far from it is not
MIN_SPREAD = 0.2     # intensity: tracks closer together than this are not stretched to fill the curve
ROUGH_STEP = 1.5     # what a seam labelled rough costs on top, so the optimiser counts jumps as you see them
BUDGET_S = 8.0       # seconds the optimiser may search
EXACT_UP_TO = 10     # tracks: up to this many, the order is the exact best one
MOVE_REACH = 50      # positions a segment may travel in one Or-opt move
IDLE_SHAKES = 300    # shakes in a row that find nothing better: the search stops before its budget

PRESETS = {
    "build": [0.2, 0.35, 0.5, 0.7, 0.9],
    "peak": [0.3, 0.5, 0.75, 0.9, 0.45],
    "wind_down": [0.85, 0.7, 0.5, 0.35, 0.2],
}


# --- What a seam costs --------------------------------------------------------


def _part(track, name):
    sound = track.get("sound") or {}
    return sound.get(name) if isinstance(sound, dict) else None


def energy_gap(a, b):
    """How far the end of `a` is from the start of `b` in intensity, or None."""
    out, into = _part(a, "outro"), _part(b, "intro")
    return abs(out["energy"] - into["energy"]) if out and into else None


def level_gap(a, b):
    """How far apart the two tracks are in intensity as a whole, or None."""
    one, other = body_energy(a), body_energy(b)
    return abs(one - other) if one is not None and other is not None else None


def _hellinger(one, other):
    if not one or not other:
        return None
    overlap = sum(math.sqrt(max(x, 0) * max(y, 0)) for x, y in zip(one["bands"], other["bands"]))
    return math.sqrt(max(0.0, 1 - overlap))


def timbre_gap(a, b):
    """How different the spectrum is (Hellinger, 0..1), across the seam or between the
    two tracks as a whole, whichever is worse; None when neither is known."""
    known = [gap for gap in (_hellinger(_part(a, "outro"), _part(b, "intro")), _hellinger(_part(a, "body"), _part(b, "body")))
             if gap is not None]
    return max(known) if known else None


def _gaps(a, b) -> dict:
    """The cues of a seam, each None when one side does not know it. `genre_off`: the
    owner asked that genre does not count."""
    off = bool(a.get("genre_off") or b.get("genre_off"))
    ga, gb = ("", "") if off else (genre_group(a.get("genre") or ""), genre_group(b.get("genre") or ""))
    return {
        "tempo_gap": tempo_distance(a["bpm"], b["bpm"]) if a.get("bpm") and b.get("bpm") else None,
        "same_genre": ga == gb if ga and gb else None,
        "genre_off": off,
        "level_gap": level_gap(a, b),
        "energy_gap": energy_gap(a, b),
        "timbre_gap": timbre_gap(a, b),
    }


def _cost_of(gaps) -> float:
    def known(value):
        return value if value is not None else UNKNOWN_SEAM

    same = gaps["same_genre"]
    return (TEMPO_WEIGHT * known(gaps["tempo_gap"])
            + GENRE_WEIGHT * (0 if same or gaps["genre_off"] else UNKNOWN_SEAM if same is None else 1)
            + LEVEL_WEIGHT * (gaps["level_gap"] if gaps["level_gap"] is not None else ROUGH_LEVEL / 2)
            + ENERGY_WEIGHT * known(gaps["energy_gap"]) + TIMBRE_WEIGHT * known(gaps["timbre_gap"]))


def seam_cost(a, b) -> float:
    """The cost of playing `b` right after `a`; lower is smoother."""
    return _cost_of(_gaps(a, b))


def _repeat(a, b) -> float:
    cost = 0.0
    if a.get("artist_key") and a.get("artist_key") == b.get("artist_key"):
        cost += REPEAT_COST
    if a.get("album_key") and a.get("album_key") == b.get("album_key"):
        cost += REPEAT_COST
    return cost


def pair_cost(a, b) -> float:
    """`seam_cost` plus the repeat penalty, so one artist's tracks do not play back to back."""
    return seam_cost(a, b) + _repeat(a, b)


def seam_note(a, b) -> dict:
    """How far the tempo and the intensity (overall, and at the seam) move, whether the genre holds and how much
    the sound changes (None when unknown), and the one word the web page and the
    Android app both show."""
    note = {key: round(value, 3) if isinstance(value, float) else value for key, value in _gaps(a, b).items()}
    note["label"] = seam_label(note)
    return note


def seam_label(note) -> str:
    """smooth, ok, rough or unknown: rough as soon as one cue jumps, smooth only when
    tempo and genre are known and hold, and the sound, when known, holds too. Another
    genre is a jump unless the two tracks are measured to sound alike."""
    gap, same = note.get("tempo_gap"), note.get("same_genre")
    level, energy, timbre = note.get("level_gap"), note.get("energy_gap"), note.get("timbre_gap")
    if gap is None and same is None and level is None and energy is None and timbre is None:
        return "unknown"
    alike = level is not None and level <= SAME_LEVEL and timbre is not None and timbre <= SAME_TIMBRE
    if ((gap is not None and gap > ROUGH_TEMPO) or (same is False and not alike)
            or (level is not None and level > ROUGH_LEVEL)
            or (energy is not None and energy > ROUGH_ENERGY) or (timbre is not None and timbre > ROUGH_TIMBRE)):
        return "rough"
    if (gap is not None and gap <= SAME_TEMPO and (same is True or note.get("genre_off"))
            and (level is None or level <= SAME_LEVEL) and (energy is None or energy <= SAME_ENERGY) and (timbre is None or timbre <= SAME_TIMBRE)):
        return "smooth"
    return "ok"


def seams(tracks) -> list:
    return [{"after": a["key"], **seam_note(a, b)} for a, b in zip(tracks, tracks[1:])]


def summary(tracks) -> dict:
    """How many seams of this order jump, and how many cannot be judged."""
    labels = [seam["label"] for seam in seams(tracks)]
    return {"rough": labels.count("rough"), "unknown": labels.count("unknown")}


# --- The intensity curve --------------------------------------------------------


def curve_points(curve):
    """The 5 target points of a saved curve, or None for no curve (smooth only)."""
    points = (curve or {}).get("points") if isinstance(curve, dict) else None
    return points if valid_points(points) else None


def valid_points(points) -> bool:
    return (isinstance(points, list) and len(points) == 5
            and all(isinstance(y, (int, float)) and not isinstance(y, bool) and 0 <= y <= 1 for y in points))


def target(points, position) -> float:
    """The wanted intensity at `position` (0 = first track, 1 = last), from 5 points
    spread evenly and joined by straight lines."""
    position = min(1.0, max(0.0, position)) * (len(points) - 1)
    low = min(int(position), len(points) - 2)
    return points[low] + (points[low + 1] - points[low]) * (position - low)


def body_energy(track):
    part = _part(track, "body")
    return part["energy"] if part else None


def band(tracks):
    """(low, high): the intensities, 0..1, the curve spans for these tracks, or None
    when none is known. The 5% at each end are cut off, so one odd track does not
    flatten all the rest; tracks closer than MIN_SPREAD are not stretched apart."""
    known = sorted(e for e in (body_energy(track) for track in tracks) if e is not None)
    if not known:
        return None
    cut = len(known) // 20
    low, high = known[cut], known[-1 - cut]
    if high - low < MIN_SPREAD:
        low = min(max(0.0, (low + high - MIN_SPREAD) / 2), 1 - MIN_SPREAD)
        high = low + MIN_SPREAD
    return low, high


def levels(tracks) -> list:
    """How intense each track is among these (0 the bottom of their band, 1 its top),
    None when unknown: the curve shapes the tracks there are, it cannot ask for others."""
    energies = [body_energy(track) for track in tracks]
    found = band(tracks)
    if not found:
        return energies
    low, high = found
    return [None if e is None else min(1.0, max(0.0, (e - low) / (high - low))) for e in energies]


def curve_fit(tracks, points):
    """The mean distance of this order's intensity from the curve, or None."""
    if not points or len(tracks) < 2:
        return None
    gaps = [abs(level - target(points, i / (len(tracks) - 1)))
            for i, level in enumerate(levels(tracks)) if level is not None]
    return round(sum(gaps) / len(gaps), 3) if gaps else None


def view(tracks, original, state, curve=None, **extra) -> dict:
    """What the drawer and the app show of an order: its tracks (with how intense each
    starts and ends), its seams, how rough it is next to the `original` order (Deezer's,
    or Navidrome's), and the curve it is asked to follow. `scale` says what the chart's
    zoomed view spans, on the 0 to 100 scale the intensities are shown on, and how many
    points make a jump between two tracks."""
    points = curve_points(curve)
    spans = band(tracks)

    def shown(track, level):
        found = {key: track.get(key) for key in ("key", "name", "artist", "title", "album", "bpm", "genre")}
        intro, outro = _part(track, "intro"), _part(track, "outro")
        found["energy_in"] = intro["energy"] if intro else None
        found["energy_out"] = outro["energy"] if outro else None
        found["level"] = None if level is None else round(level, 3)
        energy = body_energy(track)
        found["intensity"] = None if energy is None else round(energy * 100)
        found["added"] = bool(track.get("added"))
        return found

    return {
        "state": state,
        "tracks": [shown(track, level) for track, level in zip(tracks, levels(tracks))],
        "seams": seams(tracks),
        "summary": {"current": summary(tracks), "original": summary(original), "curve_fit": curve_fit(tracks, points)},
        "curve": {"preset": (curve or {}).get("preset") or "custom", "points": points} if points else None,
        "scale": {"low": round(spans[0] * 100, 1), "high": round(spans[1] * 100, 1),
                  "jump": round(ROUGH_LEVEL * 100), "shift": round(SAME_LEVEL * 100)} if spans else None,
        **extra,
    }


def artist_album_keys(artist, album) -> tuple:
    """The keys the repeat penalty uses: the first artist, and the album."""
    names = split_artists(artist or "")
    return name_key(names[0]) if names else "", name_key(album or "")


# --- The proposed order -------------------------------------------------------


def as_tracks(rows, features, genre=True) -> list:
    """The rows as the ordering works on them, in the order given: one dict per row
    with its key, what it is called, and what is known about it. `genre` False: it is
    shown, but does not count."""
    tracks = []
    for row in rows:
        key = row_key(row)
        found = features.get(key) or {}
        artist_key, album_key = artist_album_keys(row.get("deezer_artist"), row.get("deezer_album"))
        tracks.append({
            "key": key,
            "name": row.get("deezer_name") or row.get("deezer_title") or "",
            "artist": row.get("deezer_artist") or "",
            "title": row.get("deezer_title") or "",
            "album": row.get("deezer_album") or "",
            "bpm": found.get("bpm"),
            "genre": found.get("genre"),
            "genre_off": not genre,
            "sound": found.get("sound"),
            "added": bool(row.get("added")),
            "artist_key": artist_key,
            "album_key": album_key,
        })
    return tracks


class _Problem:
    """An order as numbers: W[i][j] the cost of j right after i (big jumps weigh more),
    P[i][k] the cost of track i at place k (its distance from the curve)."""

    def __init__(self, tracks, points):
        self.n = n = len(tracks)
        self.W = [[0.0 if i == j else _weight(a, b) for j, b in enumerate(tracks)] for i, a in enumerate(tracks)]
        self.P = None
        if points and n > 1:
            wanted = [target(points, k / (n - 1)) for k in range(n)]
            self.P = [[0.0 if e is None else CURVE_WEIGHT * (e - wanted[k]) ** 2 for k in range(n)] for e in levels(tracks)]

    def total(self, order) -> float:
        W, P = self.W, self.P
        cost = sum(W[a][b] for a, b in zip(order, order[1:]))
        if P:
            cost += sum(P[i][k] for k, i in enumerate(order))
        return cost


def _weight(a, b) -> float:
    gaps = _gaps(a, b)
    cost = _cost_of(gaps) + _repeat(a, b)
    return cost + JUMP_PENALTY * max(0.0, cost - ROUGH_COST) ** 2 + (ROUGH_STEP if seam_label(gaps) == "rough" else 0.0)


def _exact(problem) -> list:
    """The best order, by dynamic programming over the sets of tracks already placed
    (the place of the next track is how many are placed, so the curve fits in too)."""
    n, W, P = problem.n, problem.W, problem.P
    best = {(1 << i, i): ((P[i][0] if P else 0.0), None) for i in range(n)}
    for size in range(1, n):
        layer = {}
        for (mask, last), (cost, _) in best.items():
            if bin(mask).count("1") != size:
                continue
            for j in range(n):
                if mask & (1 << j):
                    continue
                step = cost + W[last][j] + (P[j][size] if P else 0.0)
                key = (mask | (1 << j), j)
                if key not in layer or step < layer[key][0]:
                    layer[key] = (step, last)
        best.update(layer)
    full = (1 << n) - 1
    last = min(range(n), key=lambda j: best[(full, j)][0])
    order, mask = [], full
    while last is not None:
        order.append(last)
        previous = best[(mask, last)][1]
        mask &= ~(1 << last)
        last = previous
    return order[::-1]


def _greedy(problem, start) -> list:
    n, W, P = problem.n, problem.W, problem.P
    order, left = [start], set(range(n)) - {start}
    while left:
        place, last = len(order), order[-1]
        nxt = min(left, key=lambda j: (W[last][j] + (P[j][place] if P else 0.0), j))
        order.append(nxt)
        left.remove(nxt)
    return order


def _improve(problem, order, deadline) -> list:
    """2-opt (reverse a stretch) and Or-opt (move 1 to 3 tracks a short way), applied as
    soon as they help, until a full pass finds nothing or time is up."""
    n, W, P = problem.n, problem.W, problem.P
    order = list(order)

    def w(a, b):
        return W[order[a]][order[b]] if 0 <= a < n and 0 <= b < n else 0.0

    def prefixes():
        forward, backward = [0.0], [0.0]
        for a, b in zip(order, order[1:]):
            forward.append(forward[-1] + W[a][b])
            backward.append(backward[-1] + W[b][a])
        return forward, backward

    def shifts(length):
        """Running sums of what the curve charges each track for moving `length` places earlier, or later."""
        earlier, later = [0.0], [0.0]
        if P:
            for k, item in enumerate(order):
                earlier.append(earlier[-1] + (P[item][k - length] - P[item][k] if k >= length else 0.0))
                later.append(later[-1] + (P[item][k + length] - P[item][k] if k + length < n else 0.0))
        return earlier, later

    improved = True
    while improved and time.monotonic() < deadline:
        improved = False
        # 2-opt. With the path's costs read forwards and backwards, a reversed inside costs B - F.
        forward, backward = prefixes()
        # Stretches are tried around each middle, from the inside out: one more track at each
        # end only adds the curve's cost of those two.
        for middle in range(1, 2 * n - 2):
            if time.monotonic() >= deadline:
                return order
            i, j, places = (middle - 1) // 2, middle // 2 + 1, 0.0
            while i >= 0 and j < n:
                a, b = order[i], order[j]
                if P:
                    places += P[b][i] + P[a][j] - P[a][i] - P[b][j]
                delta = (w(i - 1, j) + w(i, j + 1) - w(i - 1, i) - w(j, j + 1)
                         + (backward[j] - backward[i]) - (forward[j] - forward[i]) + places)
                if delta < -1e-9:
                    order[i:j + 1] = order[i:j + 1][::-1]
                    improved = True
                    forward, backward = prefixes()
                    places = 0.0   # the stretch just reversed is the new starting point
                i, j = i - 1, j + 1
        # Or-opt: order[i:i+length] goes between p and p+1, worked out from the edges it changes
        # (at an end, a missing edge counts 0 on both sides).
        for length in (1, 2, 3):
            i = 0
            earlier, later = shifts(length)
            while i <= n - length:
                if time.monotonic() >= deadline:
                    return order
                last = i + length - 1
                moved = False
                for p in range(max(-1, i - MOVE_REACH), min(n - 1, last + MOVE_REACH) + 1):
                    if i - 1 <= p <= last:
                        continue
                    delta = (w(i - 1, last + 1) + w(p, i) + w(last, p + 1)
                             - w(i - 1, i) - w(last, last + 1) - w(p, p + 1))
                    if P:
                        at = p + 1 if p < i else p + 1 - length
                        delta += sum(P[order[i + k]][at + k] - P[order[i + k]][i + k] for k in range(length))
                        # The tracks in between all make room, by `length` places.
                        delta += earlier[p + 1] - earlier[last + 1] if p > last else later[i] - later[p + 1]
                    if delta < -1e-9:
                        segment = order[i:last + 1]
                        del order[i:last + 1]
                        at = p + 1 if p < i else p + 1 - length
                        order[at:at] = segment
                        improved = moved = True
                        earlier, later = shifts(length)
                        break
                if not moved:
                    i += 1
    return order


def _shaken(order, rng) -> list:
    """A double bridge: three cuts, the four parts put back as A C B D. Local search
    alone cannot undo it, so it leaves a local optimum."""
    a, b, c = sorted(rng.sample(range(1, len(order)), 3))
    return order[:a] + order[b:c] + order[a:b] + order[c:]


def best_order(tracks, curve=None, budget_s=BUDGET_S) -> list:
    """The keys of `tracks` in the smoothest order found as a whole: exact up to
    EXACT_UP_TO tracks, else the best of several greedy starts improved by local
    search within `budget_s`. Big jumps weigh more than small ones, so the end is not
    sacrificed to the start. With a `curve`, each track also tries to sit where the
    wanted intensity matches its own. Every track comes out exactly once.
    shortcut: the repeat penalty only sees direct neighbours; deterministic, no restarts."""
    tracks = [t for t in tracks if t.get("key")]
    if len(tracks) < 2:
        return [t["key"] for t in tracks]
    problem = _Problem(tracks, curve_points(curve) if isinstance(curve, dict) else curve)
    if problem.n <= EXACT_UP_TO:
        order = _exact(problem)
    else:
        deadline = time.monotonic() + budget_s
        starts = sorted(set(range(0, problem.n, max(1, problem.n // 20))))
        order = min((_greedy(problem, s) for s in starts), key=problem.total)
        order = _improve(problem, order, deadline)
        best_cost = problem.total(order)
        rng = random.Random(problem.n)   # the same playlist always gets the same proposal
        idle = 0
        while time.monotonic() < deadline and idle < IDLE_SHAKES:
            tried = _improve(problem, _shaken(order, rng), deadline)
            cost = problem.total(tried)
            if cost < best_cost - 1e-9:
                order, best_cost, idle = tried, cost, 0
            else:
                idle += 1
    return [tracks[i]["key"] for i in order]


def greedy_order(tracks) -> list:
    """The old proposal, nearest neighbour from the first track: what best_order is measured against."""
    tracks = [t for t in tracks if t.get("key")]
    if not tracks:
        return []
    return [tracks[i]["key"] for i in _greedy(_Problem(tracks, None), 0)]


def order_cost(tracks, keys, curve=None) -> float:
    """What the optimiser minimises, for `tracks` in the order of `keys`."""
    by_key = {t["key"]: i for i, t in enumerate(tracks)}
    return _Problem(tracks, curve).total([by_key[k] for k in keys])


# --- Keys and the played order ------------------------------------------------


def row_key(row) -> str:
    """How a row is known to the arrangement: the key of a track filled in from the
    library, else its Deezer track ID, else its number (the rows saved before they
    carried an ID, as core.deezer.build_playlist_preview also reads them)."""
    if row.get("order_key"):
        return str(row["order_key"])
    track_id = str(row.get("track_id") or "").strip()
    return f"t:{track_id}" if track_id else f"n:{row.get('number')}"


def deezer_keys(rows) -> list:
    """The keys of `rows` in Deezer's order, each once."""
    return list(dict.fromkeys(row_key(row) for row in sorted(rows, key=lambda r: int(r.get("number") or 0))))


def reconcile(keys, present) -> list:
    """`keys` fitted to the playlist as it is now (`present`, its keys in its own
    order): the tracks it dropped leave, the ones it gained since wait at the end."""
    kept = [key for key in dict.fromkeys(str(key) for key in keys or []) if key in set(present)]
    return kept + [key for key in present if key not in set(kept)]


def position_of(row) -> int:
    """Where a row sits in the played order: the arrangement's place if it has one,
    else Deezer's number."""
    return int(row.get("order") or row.get("number") or 0)


def played_order(rows) -> list:
    """The rows in the order Navidrome plays them: the arranged ones by their `order`,
    the rest after them in Deezer's order. The one rule the .m3u8, the report and the
    API publish share, so the three cannot drift apart."""
    return sorted(rows, key=lambda r: (r.get("order") is None, position_of(r)))


def added_key(path) -> str:
    return "f:" + hashlib.sha1(str(path).encode()).hexdigest()[:12]


def added_row(key, entry) -> dict:
    """A track of the library filled into the order, as a matched row: it plays and
    publishes like the others, and `added` keeps it out of Deezer's counts."""
    artist, title = entry.get("artist") or "", entry.get("title") or ""
    return {"order_key": key, "added": True, "matched": True, "local_path": entry.get("path") or "",
            "track_id": "", "deezer_artist": artist, "deezer_title": title,
            "deezer_name": f"{artist} - {title}" if artist else title, "deezer_album": entry.get("album") or ""}


def present_keys(rows, added=None) -> list:
    """Every key the order may hold: Deezer's tracks, then the ones filled in whose file is still there."""
    return deezer_keys(rows) + [key for key, entry in (added or {}).items() if os.path.exists(entry.get("path") or "")]


def ordered_rows(rows, keys, added=None) -> list:
    """`rows` in the order of `keys` (reconciled), each carrying its place as `order`,
    with the tracks filled in from the library where the keys put them. Without keys,
    the rows come back as they were."""
    if not keys:
        return list(rows)
    by_key = {}
    for row in rows:
        by_key.setdefault(row_key(row), []).append(row)
    present = present_keys(rows, added)
    for key in present:
        if key.startswith("f:"):
            by_key[key] = [added_row(key, added[key])]
    # A track filled in leaves with its key: reconcile only appends Deezer's new tracks.
    kept = [key for key in reconcile(keys, present) if not key.startswith("f:") or key in set(keys)]
    ordered = [row for key in kept for row in by_key[key]]
    return [{**row, "order": index} for index, row in enumerate(ordered, start=1)]


def playable_rows(rows, arrangement) -> list:
    """The rows in the order Navidrome must play: the published one, never the draft."""
    arrangement = arrangement or {}
    return ordered_rows(rows, arrangement.get("keys"), arrangement.get("added"))


# --- The saved arrangement ----------------------------------------------------


def arrangement_of(state) -> dict:
    """The saved arrangement of a playlist, or {} when it has none."""
    found = (state or {}).get("arrangement")
    return found if isinstance(found, dict) else {}


def read_arrangement(playlist_id) -> dict:
    from core.config import get_preview_state

    return arrangement_of(get_preview_state(playlist_id))


def change_arrangement(playlist_id, change) -> dict:
    """`change(arrangement) -> arrangement`, under the lock the scans take, so neither
    a scan nor a proposal that was running can lose an edit. Returns the new one; an
    empty one is removed."""
    from core.config import modify_preview_state

    result = {}

    def apply(state):
        state = dict(state or {})
        result.update(change(arrangement_of(state)) or {})
        if any(result.get(part) for part in ("keys", "draft", "features", "added", "curve", "original")) or result.get("genre") is False:
            state["arrangement"] = dict(result)
        else:
            state.pop("arrangement", None)
        return state

    modify_preview_state(playlist_id, apply)
    return result


# --- What is known about each track (the only part that reads files) ----------


def gather_features(rows, now=None, progress=None) -> dict:
    """The tempo, the genre and the sound of each row, from local sources only: what
    Fix missing metadata already found, the file's tags, the tempo measured from the
    file, the genres album searches and listening histories already learned, and the
    sound cache. A track not on disk has no tempo nor sound. Returns {row key: {"bpm",
    "genre", "sound", "at"}}; nothing is guessed."""
    from core import mixes_db, metadata_fix
    from core.audio_tempo import file_tempo

    now = int(now or time.time())
    conn = mixes_db.connect()
    features = {}
    try:
        known = metadata_fix.features_map(conn)
        for done, row in enumerate(rows, start=1):
            path = str(row["local_path"]) if row.get("matched") is True and row.get("local_path") else ""
            bpm, genre = known.get(path, (None, None)) if path else (None, None)
            if path and not (bpm and genre):
                tag_bpm, tag_genre = metadata_fix.read_tags(path)
                bpm, genre = bpm or tag_bpm, genre or tag_genre
            if path and not bpm:
                bpm = file_tempo(path)
            if not genre and row.get("deezer_title"):
                genre = metadata_fix.known_genre(conn, row.get("deezer_artist") or "", row.get("deezer_title") or "",
                                                 row.get("deezer_album") or "", now)
            features[row_key(row)] = {"bpm": bpm, "genre": genre, "sound": known_sound(conn, path) if path else None,
                                      "at": now}
            if progress:
                progress(done, len(rows), row)
    finally:
        conn.close()
    return features


# --- How each file sounds (cache of audio_tempo.sound_profile) -----------------


def _mtime_ns(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def known_sound(conn, path):
    """The sound profile of a file: from the cache while the file is unchanged, else
    measured now and kept. None when it cannot be read."""
    from core.audio_tempo import sound_profile

    mtime = _mtime_ns(path)
    if mtime is None:
        return None
    row = conn.execute("SELECT mtime_ns, profile FROM track_sound WHERE path=?", (str(path),)).fetchone()
    if row is not None and row["mtime_ns"] == mtime:
        return json.loads(row["profile"]) if row["profile"] else None
    profile = sound_profile(path)
    conn.execute("INSERT OR REPLACE INTO track_sound(path, mtime_ns, profile, analyzed_at) VALUES (?,?,?,?)",
                 (str(path), mtime, json.dumps(profile) if profile else None, int(time.time())))
    conn.commit()
    return profile


def sound_map(conn) -> dict:
    """path -> profile, for every file already measured."""
    return {r["path"]: json.loads(r["profile"]) for r in conn.execute("SELECT path, profile FROM track_sound")
            if r["profile"]}


_BATCH = threading.Lock()   # held by the one batch listening to the library: never two at once
_run_lock = threading.Lock()  # guards _run, and the hand-over of _BATCH
_run = {"until": 0.0, "task": None}  # when the running batch stops, and the task following it
_status = {"analyzed": 0, "total": 0, "replaygain": 0}
PROGRESS_EVERY_S = 1.0


def sound_status() -> dict:
    """How much of the library has been listened to, as of the last batch, and whether
    a batch runs now (with the task that follows it, when one was asked for)."""
    with _run_lock:
        running = _BATCH.locked()
        return {**_status, "running": running, "task_id": _run["task"] if running else None}


def _writes_replaygain() -> bool:
    from core.config import as_flag, load_config

    return as_flag(load_config().get("write_replaygain"), default=False)


def _replaygain(conn, path) -> None:
    """Gives the file ReplayGain track tags, unless it has loudness tags of its own, and
    notes the outcome for the file as it is now. A refused write is noted, not retried
    until the file changes: the batch goes on."""
    from core import audio_tempo, metadata_fix

    before, gain, peak = _mtime_ns(path), None, None
    if metadata_fix.has_replaygain(path):
        state = "own"
    elif os.path.splitext(path)[1].lower() not in metadata_fix.REPLAYGAIN_WRITABLE:
        state = "unsupported"
    elif not (os.access(path, os.W_OK) and os.access(os.path.dirname(path), os.W_OK)):
        # A read-only library: not even tried, the writer would keep a header backup.
        state = "failed"
    else:
        measured = audio_tempo.loudness(path)
        if measured is None:
            state = "none"
        else:
            gain, peak = measured
            try:
                metadata_fix.write_replaygain(path, gain, peak, conn)
                state = "written"
                _status["replaygain"] += 1
            except (metadata_fix.WriteRefused, OSError) as e:
                import logging

                logging.getLogger(__name__).warning("No ReplayGain tags for %s: %s", path, e)
                state = "failed"
    after = _mtime_ns(path)
    if after is None:
        return
    # Tags do not change how it sounds: the profile stays good for the file as written.
    conn.execute("UPDATE track_sound SET mtime_ns=? WHERE path=? AND mtime_ns=?", (after, path, before))
    conn.execute("INSERT OR REPLACE INTO track_loudness(path, mtime_ns, state, gain_db, peak) VALUES (?,?,?,?,?)",
                 (path, after, state, gain, peak))
    conn.commit()


def background_batch(budget_seconds=120, entries=None) -> bool:
    """Listens to library files not measured yet (or changed since), in a thread, for
    budget_seconds, then stops: the next scheduler pass goes on. Reads files, never
    writes them. Skipped while Fix missing metadata runs, or when a batch already runs."""
    from core import metadata_fix

    if metadata_fix.is_running():
        return False
    with _run_lock:
        if _BATCH.locked():
            return False
        _start(time.monotonic() + budget_seconds, None, entries)
    return True


def analyse_now(make_task, entries=None) -> str:
    """The whole library, followed by a task in Activity, made by make_task() only when
    none follows the analysis yet. A batch already running takes that task and no
    longer stops at its budget: two never run at once. Returns the task's id.
    Fix missing metadata running: raises RuntimeError."""
    from core import metadata_fix

    if metadata_fix.is_running():
        raise RuntimeError("Fix missing metadata is running: the sound analysis goes on after it")
    with _run_lock:
        if _BATCH.locked():
            if not _run["task"]:
                _run.update(until=math.inf, task=make_task())
            return _run["task"]
        task_id = make_task()
        _start(math.inf, task_id, entries)
        return task_id


def _start(until, task_id, entries):
    """With _run_lock held and the batch free: takes it and starts listening."""
    _BATCH.acquire()
    _run.update(until=until, task=task_id)
    try:
        threading.Thread(target=_listen, args=(entries,), daemon=True, name="organise-sound").start()
    except BaseException:
        _run["task"] = None
        _BATCH.release()
        raise


def _listen(entries):
    from core import metadata_fix, mix_builder, mixes_db
    from core.config import cancel_requested, finish_cancelled, push_task_event

    released, task, why, error, analyzed_before, tags = False, None, "done", None, _status["analyzed"], False

    def gained():
        return f", {_status['replaygain']:,} given ReplayGain" if tags else ""

    conn = mixes_db.connect()
    try:
        paths = [e["path"] for e in (entries if entries is not None else mix_builder.library_entries()) if e.get("path")]
        done = {r["path"]: r["mtime_ns"] for r in conn.execute("SELECT path, mtime_ns FROM track_sound")}
        tags = _writes_replaygain()
        loud = {r["path"]: r["mtime_ns"] for r in conn.execute("SELECT path, mtime_ns FROM track_loudness")} if tags else {}
        _status["replaygain"] = conn.execute("SELECT COUNT(*) FROM track_loudness WHERE state='written'").fetchone()[0]
        mtimes = {path: _mtime_ns(path) for path in paths}
        todo = [path for path in paths if done.get(path) != mtimes[path] or (tags and loud.get(path) != mtimes[path])]
        _status.update(total=len(paths), analyzed=len(paths) - len(todo))
        analyzed_before = _status["analyzed"]
        reported, i = 0.0, 0
        while True:
            # The decision to stop and the release are one step: a task handed over meanwhile is never lost.
            with _run_lock:
                task = _run["task"]
                if i >= len(todo):
                    why = "done"
                elif metadata_fix.is_running():
                    why = "metadata"
                elif task and cancel_requested(task):
                    why = "cancelled"
                elif time.monotonic() >= _run["until"]:
                    why = "budget"
                else:
                    why = None
                if why:
                    _run["task"] = None
                    _BATCH.release()
                    released = True
                    break
            if task and time.monotonic() - reported >= PROGRESS_EVERY_S:
                reported = time.monotonic()
                push_task_event(task, f"Listening: {_status['analyzed']:,} of {_status['total']:,} files{gained()}",
                                stage="sound", progress=round(100 * _status["analyzed"] / max(1, _status["total"])),
                                check_cancel=False)
            if tags and loud.get(todo[i]) != _mtime_ns(todo[i]):
                _replaygain(conn, todo[i])
            known_sound(conn, todo[i])
            _status["analyzed"] += 1
            i += 1
    except Exception as e:
        import logging

        logging.getLogger(__name__).error("Sound analysis of the library stopped: %s", e)
        error = e
    finally:
        conn.close()
        if not released:
            with _run_lock:
                task = _run["task"]
                _run["task"] = None
                _BATCH.release()
    if _status["analyzed"] > analyzed_before:
        forget_candidates()   # Fill in sees the files just listened to
    if not task:
        return
    if error is not None:
        push_task_event(task, f"Sound analysis stopped: {error}", stage="error", done=True, error=True)
    elif why == "cancelled":
        finish_cancelled(task, f"Stopped: {_status['analyzed']:,} of {_status['total']:,} files listened to")
    elif why == "metadata":
        push_task_event(task, "Paused for Fix missing metadata: the library goes on being listened to after it",
                        stage="done", progress=100, done=True)
    else:
        push_task_event(task, f"Done: {_status['analyzed']:,} of {_status['total']:,} files listened to{gained()}",
                        stage="done", progress=100, done=True)


# --- Fill in: tracks of the library that bridge a jump ---------------------------

CANDIDATES_FOR = 300   # seconds the library's candidates stay good
FILL_MARGIN = 0.3      # how much smoother than the jump both sides of a fill must be
_candidates = {"at": 0.0, "list": []}
_candidates_lock = threading.Lock()


def library_candidates(now=None) -> list:
    """The tracks of the library the fill can offer, with what is known of them: only
    those with a tempo, outside the trial folder. Read again every CANDIDATES_FOR."""
    from core import metadata_fix, mix_builder, mix_taste, mixes_db, trial

    now = now or time.time()
    with _candidates_lock:
        if now - _candidates["at"] < CANDIDATES_FOR:
            return _candidates["list"]
        conn = mixes_db.connect()
        try:
            features, sounds = metadata_fix.features_map(conn), sound_map(conn)
        finally:
            conn.close()
        owned = mix_taste.owned_tracks(mix_builder.library_entries(), exclude_under=[str(trial.trial_dir())],
                                       features=features)
        found = []
        for track in owned:
            if not track.bpm:
                continue
            artist_key, album_key = artist_album_keys(track.artist, track.album)
            found.append({"key": added_key(track.path), "path": track.path, "track_key": track.key,
                          "name": f"{track.artist} - {track.title}", "artist": track.artist, "title": track.title,
                          "album": track.album, "bpm": track.bpm, "genre": track.genre,
                          "sound": sounds.get(track.path), "artist_key": artist_key, "album_key": album_key})
        _candidates.update(at=now, list=found)
        return found


def forget_candidates() -> None:
    """The library changed (files listened to): candidates and suggestions are read again."""
    with _candidates_lock:
        _candidates.update(at=0.0, list=[], forgotten_at=time.time())


def candidates_forgotten_at() -> float:
    return _candidates.get("forgotten_at", 0.0)


def _same_track_key(track) -> str:
    names = split_artists(track.get("artist") or "")
    return track_key(names, track.get("title") or "") if names and track.get("title") else ""


def fill_suggestions(tracks, candidates) -> dict:
    """{key of a track: the candidate to play right after it}, for every rough seam a
    candidate makes clearly smoother on both sides: the end of the first track against
    its start, its end against the start of the next (one side may stay rough when the
    jump cannot be avoided, such as a change of genre). Never a track already in the
    playlist, nor the artist of either side; each candidate is offered once."""
    have = {_same_track_key(t) for t in tracks} | {t.get("path") for t in tracks if t.get("path")}
    pool = [c for c in candidates if c.get("track_key") not in have and c.get("path") not in have]
    used, found = set(), {}
    for a, b in zip(tracks, tracks[1:]):
        if seam_note(a, b)["label"] != "rough":
            continue
        base = pair_cost(a, b)
        best, best_cost = None, base
        for x in pool:
            if x["key"] in used or (x.get("artist_key") and x["artist_key"] in (a.get("artist_key"), b.get("artist_key"))):
                continue
            # Cheap tempo check first: the library may hold thousands of tracks.
            if a.get("bpm") and tempo_distance(a["bpm"], x["bpm"]) > ROUGH_TEMPO:
                continue
            if b.get("bpm") and tempo_distance(x["bpm"], b["bpm"]) > ROUGH_TEMPO:
                continue
            worst = max(pair_cost(a, x), pair_cost(x, b))
            # Both sides clearly smoother; one may stay rough (a change of genre may be unavoidable).
            if (worst < best_cost - FILL_MARGIN
                    and (seam_note(a, x)["label"] != "rough" or seam_note(x, b)["label"] != "rough")):
                best, best_cost = x, worst
        if best is not None:
            used.add(best["key"])
            found[a["key"]] = best
    return found


def suggestion_view(after, candidate) -> dict:
    out = {key: candidate.get(key) for key in ("key", "path", "name", "artist", "title", "album", "bpm", "genre")}
    intro, outro = _part(candidate, "intro"), _part(candidate, "outro")
    return {"after": after, **out, "energy_in": intro["energy"] if intro else None,
            "energy_out": outro["energy"] if outro else None}
