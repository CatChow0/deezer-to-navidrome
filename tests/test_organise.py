"""Reorder: the ordering (pure, no network, no file), the published order every output
shares, and the routes, where nothing but publish may reach Navidrome."""
import os
import time
import unittest
from unittest import mock

from core import config, organise


def track(key, bpm=None, genre=None, artist="", album="", sound=None):
    artist_key, album_key = organise.artist_album_keys(artist, album)
    return {"key": key, "name": f"{artist} - {key}", "artist": artist, "title": key, "album": album,
            "bpm": bpm, "genre": genre, "artist_key": artist_key, "album_key": album_key, "sound": sound}


def sound(intro, outro, body=None, bands=None):
    bands = bands or [0.125] * 8
    return {"intro": {"energy": intro, "bands": bands}, "outro": {"energy": outro, "bands": bands},
            "body": {"energy": intro if body is None else body, "bands": bands}}


def row(number, track_id=None, **extra):
    return {"number": number, "track_id": track_id, "deezer_name": f"Track {number}",
            "deezer_title": f"Track {number}", "deezer_artist": "Artist", **extra}


class Seams(unittest.TestCase):
    def test_a_tempo_and_its_double_are_the_same_tempo(self):
        slow, double, far = track("a", 60, "House"), track("b", 120, "House"), track("c", 85, "House")
        self.assertLess(organise.seam_cost(slow, double), organise.seam_cost(slow, far))
        # 85 is half an octave from 60: as far apart as two tempos can be.
        self.assertGreater(organise.seam_cost(slow, far) - organise.seam_cost(slow, double), 0.9)

    def test_a_track_with_nothing_known_is_never_a_perfect_neighbour(self):
        nothing, perfect = track("n"), track("p", 120, "Pop", sound=sound(0.5, 0.5))
        self.assertGreater(organise.seam_cost(nothing, nothing), 0)
        self.assertGreater(organise.seam_cost(nothing, nothing), organise.seam_cost(perfect, perfect))
        self.assertIsNone(organise.seam_note(nothing, nothing)["tempo_gap"])
        self.assertIsNone(organise.seam_note(perfect, nothing)["same_genre"])

    def test_a_seam_is_the_end_of_one_track_against_the_start_of_the_next(self):
        fades = track("fades", 120, "House", sound=sound(0.5, 0.2, 0.5))     # ends calm
        calm_start = track("calm", 120, "House", sound=sound(0.2, 0.9, 0.5))  # starts calm, ends loud
        self.assertEqual("smooth", organise.seam_note(fades, calm_start)["label"])
        self.assertEqual("rough", organise.seam_note(calm_start, fades)["label"])
        self.assertLess(organise.seam_cost(fades, calm_start), organise.seam_cost(calm_start, fades))

    def test_a_fade_out_does_not_hide_a_loud_track_before_a_calm_one(self):
        loud = track("loud", 120, "Rock", sound=sound(0.6, 0.2, 0.7))   # fades out
        calm = track("calm", 120, "Rock", sound=sound(0.2, 0.2, 0.25))
        self.assertEqual("rough", organise.seam_note(loud, calm)["label"])
        alike = track("alike", 120, "Rock", sound=sound(0.2, 0.6, 0.68))
        self.assertLess(organise.seam_cost(loud, alike), organise.seam_cost(loud, calm))

    def test_another_genre_is_no_jump_when_the_tracks_sound_alike(self):
        pop, rock = track("p", 120, "Pop", sound=sound(0.5, 0.5)), track("r", 120, "Rock", sound=sound(0.5, 0.5))
        self.assertEqual("ok", organise.seam_note(pop, rock)["label"])
        self.assertEqual("rough", organise.seam_note(pop, track("r", 120, "Rock"))["label"])

    def test_genre_counts_for_nothing_when_turned_off(self):
        rows = [row(1, "a"), row(2, "b")]
        features = {"t:a": {"bpm": 120, "genre": "House"}, "t:b": {"bpm": 120, "genre": "Jazz"}}
        on = organise.seam_note(*organise.as_tracks(rows, features))
        off = organise.seam_note(*organise.as_tracks(rows, features, genre=False))
        self.assertEqual(("rough", "smooth"), (on["label"], off["label"]))
        same = {**features, "t:b": {"bpm": 120, "genre": "House"}}
        self.assertEqual(organise.seam_cost(*organise.as_tracks(rows, same, genre=False)),
                         organise.seam_cost(*organise.as_tracks(rows, features, genre=False)))

    def test_the_labels(self):
        label = organise.seam_label
        self.assertEqual("unknown", label({"tempo_gap": None, "same_genre": None}))
        self.assertEqual("smooth", label({"tempo_gap": 0.01, "same_genre": True}))
        self.assertEqual("rough", label({"tempo_gap": 0.3, "same_genre": True}))
        self.assertEqual("rough", label({"tempo_gap": 0.01, "same_genre": False}))
        self.assertEqual("ok", label({"tempo_gap": 0.1, "same_genre": True}))
        self.assertEqual("ok", label({"tempo_gap": 0.01, "same_genre": None}))
        # The same tempo and genre, but loud into calm: still a jump.
        self.assertEqual("rough", label({"tempo_gap": 0.01, "same_genre": True, "energy_gap": 0.5}))
        self.assertEqual("rough", label({"tempo_gap": 0.01, "same_genre": True, "timbre_gap": 0.6}))
        self.assertEqual("ok", label({"tempo_gap": 0.01, "same_genre": True, "energy_gap": 0.2}))

    def test_the_summary_counts_the_jumps_and_the_unknown(self):
        tracks = [track("a", 120, "House"), track("b", 121, "House"), track("c", 85, "House"), track("d")]
        self.assertEqual({"rough": 1, "unknown": 1}, organise.summary(tracks))
        self.assertEqual({"rough": 0, "unknown": 0}, organise.summary([track("lone", 90)]))


def mixed(count, seed=1):
    import random

    rng = random.Random(seed)
    tracks = []
    for index in range(count):
        body = rng.random()
        tracks.append(track(f"k{index}", rng.uniform(70, 170), rng.choice(["House", "Jazz", "Rap", "Rock"]),
                            artist=f"A{rng.randrange(15)}",
                            sound=sound(max(0, body - rng.uniform(0, .3)), max(0, body - rng.uniform(0, .3)), body)))
    return tracks


class Order(unittest.TestCase):
    def test_the_neighbour_is_chosen_on_every_cue_together(self):
        first = track("first", 120, "House")
        both = track("both", 118, "House")            # close tempo, same group
        tempo_only = track("tempo", 121, "Rap")        # same tempo, another group
        genre_only = track("genre", 55, "House")       # same group, far tempo
        order = organise.best_order([first, both, tempo_only, genre_only])
        self.assertEqual(1, abs(order.index("first") - order.index("both")))

    def test_an_artist_does_not_repeat_right_after_itself(self):
        one = track("one", 120, "Rock", artist="Someone")
        away = track("two", 120, "Rock", artist="Else")
        back = track("three", 120, "Rock", artist="Someone")
        self.assertEqual("two", organise.best_order([one, away, back])[1])

    def test_a_list_of_no_track_one_track_or_two_works(self):
        self.assertEqual([], organise.best_order([]))
        lone = track("lone", 90, "Jazz")
        self.assertEqual(["lone"], organise.best_order([lone]))
        self.assertEqual({"lone", "other"}, set(organise.best_order([lone, track("other", 150, "Metal")])))

    def test_small_playlists_get_the_exact_best_order(self):
        import itertools

        tracks = mixed(7, seed=4)
        best = min(itertools.permutations([t["key"] for t in tracks]), key=lambda k: organise.order_cost(tracks, list(k)))
        self.assertAlmostEqual(organise.order_cost(tracks, list(best)),
                               organise.order_cost(tracks, organise.best_order(tracks)))

    def test_the_whole_order_beats_the_greedy_one_within_its_budget(self):
        import time

        tracks = mixed(120)
        started = time.monotonic()
        order = organise.best_order(tracks, budget_s=1.0)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(sorted(t["key"] for t in tracks), sorted(order))
        self.assertLess(organise.order_cost(tracks, order), organise.order_cost(tracks, organise.greedy_order(tracks)))
        by_key = {t["key"]: t for t in tracks}
        # The end is not sacrificed: fewer jumps in the last third than the greedy order leaves there.
        tail = lambda keys: organise.summary([by_key[k] for k in keys][80:])["rough"]
        self.assertLessEqual(tail(order), tail(organise.greedy_order(tracks)))

    def test_the_same_playlist_gets_the_same_proposal(self):
        tracks = mixed(40)
        self.assertEqual(organise.best_order(tracks, budget_s=0.5), organise.best_order(tracks, budget_s=0.5))


class Curve(unittest.TestCase):
    def test_the_target_joins_its_five_points(self):
        points = [0.0, 0.5, 1.0, 0.5, 0.0]
        self.assertEqual(0.0, organise.target(points, 0))
        self.assertAlmostEqual(0.25, organise.target(points, 0.125))
        self.assertEqual(1.0, organise.target(points, 0.5))
        self.assertEqual(0.0, organise.target(points, 1))

    def test_a_build_up_puts_the_calm_tracks_first(self):
        import statistics

        tracks = mixed(40, seed=7)
        order = organise.best_order(tracks, {"points": organise.PRESETS["build"]}, budget_s=1.0)
        by_key = {t["key"]: t for t in tracks}
        energies = [organise.body_energy(by_key[k]) for k in order]
        self.assertGreater(statistics.correlation(list(range(len(energies))), energies), 0.6)
        fit = organise.curve_fit([by_key[k] for k in order], organise.PRESETS["build"])
        plain = organise.curve_fit([by_key[k] for k in organise.best_order(tracks, budget_s=1.0)], organise.PRESETS["build"])
        self.assertLess(fit, plain)

    def test_a_curve_is_followed_by_tracks_of_close_intensities(self):
        import random
        import statistics

        # Real playlists sit in a narrow band, here 0.35 to 0.6: the curve still has to show.
        rng = random.Random(3)
        tracks = [track(f"k{i}", rng.gauss(115, 15), rng.choice(["Rock", "Pop", "Rap"]),
                        sound=sound(0.3, 0.3, rng.uniform(0.35, 0.6))) for i in range(60)]
        order = organise.best_order(tracks, {"points": organise.PRESETS["build"]}, budget_s=1.5)
        by_key = {t["key"]: t for t in tracks}
        energies = [organise.body_energy(by_key[k]) for k in order]
        self.assertGreater(statistics.correlation(list(range(60)), energies), 0.85)
        steps = [abs(a - b) for a, b in zip(energies, energies[1:])]
        self.assertLess(statistics.mean(steps), 0.06)   # no sawtooth: at random it is 0.083

    def test_levels_are_relative_but_close_tracks_stay_close(self):
        at = lambda *bodies: organise.levels([track(str(i), sound=sound(0.5, 0.5, b)) if b is not None else track(str(i))
                                              for i, b in enumerate(bodies)])
        self.assertEqual([0.0, None, 1.0], at(0.2, None, 0.6))
        low, high = at(0.5, 0.52)
        self.assertLess(high - low, 0.2)
        self.assertEqual([None, None], at(None, None))
        # Near an end of the scale, the band stays inside 0..1.
        self.assertEqual((0.0, organise.MIN_SPREAD), organise.band([track("a", sound=sound(0.5, 0.5, 0.02))]))

    def test_the_view_gives_real_intensities_and_the_scale_they_sit_in(self):
        tracks = [track(f"k{i}", 120, "Rock", sound=sound(0.4, 0.4, body)) for i, body in enumerate((0.38, 0.5, 0.61))]
        shown = organise.view(tracks, tracks, "draft")
        self.assertEqual([38, 50, 61], [t["intensity"] for t in shown["tracks"]])
        self.assertEqual({"low": 38.0, "high": 61.0, "jump": 18, "shift": 7}, shown["scale"])
        self.assertIsNone(organise.view([track("x")], [], "draft")["scale"])

    def test_local_search_ends_where_no_move_helps(self):
        import random

        tracks = mixed(9, seed=2)
        problem = organise._Problem(tracks, organise.PRESETS["peak"])
        order = organise._improve(problem, random.Random(1).sample(range(9), 9), time.monotonic() + 5)
        self.assertEqual(list(range(9)), sorted(order))
        cost = problem.total(order) - 1e-6
        for i in range(9):
            for j in range(i + 1, 10):
                self.assertGreaterEqual(problem.total(order[:i] + order[i:j][::-1] + order[j:]), cost)
                rest = order[:i] + order[j:]
                if j - i <= 3:
                    for at in range(len(rest) + 1):
                        self.assertGreaterEqual(problem.total(rest[:at] + order[i:j] + rest[at:]), cost)

    def test_only_five_points_between_0_and_1_make_a_curve(self):
        self.assertTrue(organise.valid_points([0, 0.2, 1, 0.5, 0.3]))
        for bad in ([0, 1], [0, 0.2, 1.5, 0.5, 0.3], ["a"] * 5, None, [True] * 5):
            self.assertFalse(organise.valid_points(bad))


class SoundCache(unittest.TestCase):
    def setUp(self):
        import tempfile

        from core import mixes_db

        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, "a.flac")
        open(self.path, "wb").close()
        conn = mixes_db.connect()
        conn.execute("DELETE FROM track_sound")
        conn.execute("DELETE FROM track_loudness")
        conn.commit()
        conn.close()

    def test_a_file_is_listened_to_once_until_it_changes(self):
        from core import mixes_db

        profile = sound(0.2, 0.8)
        conn = mixes_db.connect()
        try:
            with mock.patch("core.audio_tempo.sound_profile", return_value=profile) as measure:
                self.assertEqual(profile, organise.known_sound(conn, self.path))
                self.assertEqual(profile, organise.known_sound(conn, self.path))
                self.assertEqual(1, measure.call_count)
                os.utime(self.path, ns=(1, 1))
                organise.known_sound(conn, self.path)
                self.assertEqual(2, measure.call_count)
        finally:
            conn.close()

    def test_the_background_batch_listens_and_waits_for_fix_missing_metadata(self):
        def finished():
            for _ in range(500):
                if not organise.sound_status()["running"]:
                    return
                time.sleep(0.01)
            self.fail("the batch did not finish")

        with mock.patch("core.audio_tempo.sound_profile", return_value=sound(0.5, 0.5)) as measure:
            with mock.patch("core.metadata_fix.is_running", return_value=True):
                self.assertFalse(organise.background_batch(entries=[{"path": self.path}]))
            self.assertTrue(organise.background_batch(entries=[{"path": self.path}]))
            finished()
            self.assertEqual(1, measure.call_count)
            self.assertEqual({"analyzed": 1, "total": 1, "replaygain": 0, "running": False, "task_id": None}, organise.sound_status())
            organise.background_batch(entries=[{"path": self.path}])
            finished()
            self.assertEqual(1, measure.call_count)


class ListeningBatch(SoundCache):
    """Four files and a slow listener, for the tests of the library's batch."""

    def setUp(self):
        super().setUp()
        import threading

        self.paths = [self.path] + [os.path.join(self.folder, f"{n}.flac") for n in range(3)]
        for path in self.paths[1:]:
            open(path, "wb").close()
        self.entries = [{"path": path} for path in self.paths]
        self.started, self.go = threading.Event(), threading.Event()
        self.calls = []

        def slow(path):
            self.calls.append(path)
            self.started.set()
            self.go.wait(5)
            return sound(0.5, 0.5)

        patcher = mock.patch("core.audio_tempo.sound_profile", side_effect=slow)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.go.set)

    def task(self):
        from core.config import create_task

        return create_task("Sound analysis of the library", kind="library", cancellable=True)

    def wait_done(self, task_id):
        from core.config import TASKS

        for _ in range(500):
            if TASKS[task_id]["done"] and not organise.sound_status()["running"]:
                return TASKS[task_id]
            time.sleep(0.01)
        self.fail("the analysis did not finish")



class AnalyseNow(ListeningBatch):
    """Analyse now and the scheduler's batch share one lock: never two at once."""

    def test_a_scheduled_batch_running_takes_the_task_instead_of_a_second_analysis(self):
        self.assertTrue(organise.background_batch(budget_seconds=1, entries=self.entries))
        self.assertTrue(self.started.wait(2))
        time.sleep(1.1)  # its budget is over while it reads the first file
        made = []
        task_id = organise.analyse_now(lambda: made.append(1) or self.task())
        # A second click, and the scheduler's next pass, join it: nothing new starts.
        self.assertEqual(task_id, organise.analyse_now(lambda: made.append(1) or self.task()))
        self.assertFalse(organise.background_batch(entries=self.entries))
        self.assertEqual(1, len(made))
        self.assertEqual(task_id, organise.sound_status()["task_id"])
        self.go.set()
        done = self.wait_done(task_id)
        # Past the 2-minute budget of the scheduled batch: the whole library, each file once.
        self.assertEqual(sorted(self.paths), sorted(self.calls))
        self.assertIn("4 of 4", done["message"])

    def test_the_scheduler_skips_while_the_analysis_runs(self):
        task_id = organise.analyse_now(self.task, entries=self.entries)
        self.assertTrue(self.started.wait(2))
        self.assertFalse(organise.background_batch(entries=self.entries))
        self.go.set()
        self.wait_done(task_id)
        self.assertEqual(len(self.paths), len(self.calls))

    def test_cancel_stops_after_the_file_being_read(self):
        from core.config import request_cancel

        task_id = organise.analyse_now(self.task, entries=self.entries)
        self.assertTrue(self.started.wait(2))
        request_cancel(task_id)
        self.go.set()
        done = self.wait_done(task_id)
        self.assertTrue(done["cancelled"])
        self.assertEqual(1, len(self.calls))

    def test_not_while_fix_missing_metadata_runs(self):
        with mock.patch("core.metadata_fix.is_running", return_value=True):
            with self.assertRaises(RuntimeError):
                organise.analyse_now(self.task, entries=self.entries)
        self.assertFalse(organise.sound_status()["running"])


class ReplayGain(ListeningBatch):
    """The sound analysis also gives each file ReplayGain tags, when the setting is on."""

    def setUp(self):
        super().setUp()
        self.go.set()
        self.on = False   # each test turns it on: the tests it inherits run with it off
        self.written, self.own, self.refuse = [], {self.paths[3]}, set()

        def write(path, gain, peak, conn=None):
            if path in self.refuse:
                raise OSError("read-only")
            self.written.append((path, gain, peak))
            os.utime(path, ns=(time.time_ns(), time.time_ns()))   # a write changes the file
            return True

        for name, fake in (("core.organise._writes_replaygain", lambda: self.on),
                           ("core.audio_tempo.loudness", lambda path: (-6.5, 0.98)),
                           ("core.metadata_fix.has_replaygain", lambda path: path in self.own),
                           ("core.metadata_fix.write_replaygain", write)):
            patcher = mock.patch(name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def states(self):
        from core import mixes_db

        conn = mixes_db.connect()
        try:
            return {r["path"]: r["state"] for r in conn.execute("SELECT path, state FROM track_loudness")}
        finally:
            conn.close()

    def run_once(self):
        return self.wait_done(organise.analyse_now(self.task, entries=self.entries))

    def test_setting_off_writes_nothing(self):
        self.run_once()
        self.assertEqual([], self.written)
        self.assertEqual({}, self.states())

    def test_files_without_replaygain_get_it_once(self):
        self.on = True
        done = self.run_once()
        self.assertEqual(sorted(self.paths[:3]), sorted(path for path, _, _ in self.written))
        self.assertEqual({(-6.5, 0.98)}, {(gain, peak) for _, gain, peak in self.written})
        self.assertEqual("own", self.states()[self.paths[3]])
        self.assertIn("3 given ReplayGain", done["message"])
        self.run_once()
        self.assertEqual(3, len(self.written))
        self.assertEqual(4, len(self.calls))   # the profile too: measured once, after the write

    def test_files_listened_to_before_the_setting_still_get_tags(self):
        self.run_once()
        self.on = True
        self.run_once()
        self.assertEqual(3, len(self.written))
        self.assertEqual(4, len(self.calls))

    def test_a_refused_write_is_recorded_and_the_batch_goes_on(self):
        self.on = True
        self.refuse = {self.paths[0]}
        self.run_once()
        self.assertEqual("failed", self.states()[self.paths[0]])
        self.assertEqual("written", self.states()[self.paths[1]])
        self.run_once()
        self.assertEqual(2, len(self.written))   # not tried again while the file is the same

    def test_a_file_it_may_not_write_is_not_tried(self):
        self.on = True
        with mock.patch("os.access", side_effect=lambda path, mode: path != self.paths[0]):
            self.run_once()
        self.assertEqual("failed", self.states()[self.paths[0]])
        self.assertNotIn(self.paths[0], [path for path, _, _ in self.written])

    def test_the_profile_is_kept_for_the_file_as_written(self):
        self.on = True
        from core import mixes_db

        self.run_once()
        conn = mixes_db.connect()
        try:
            for path in self.paths:
                row = conn.execute("SELECT mtime_ns FROM track_sound WHERE path=?", (path,)).fetchone()
                self.assertEqual(os.stat(path).st_mtime_ns, row["mtime_ns"])
        finally:
            conn.close()


class Fill(unittest.TestCase):
    def candidate(self, path, bpm, genre, intro, outro, artist="Library"):
        found = track(organise.added_key(path), bpm, genre, artist=artist, sound=sound(intro, outro))
        return {**found, "path": path, "track_key": f"{artist}|{path}"}

    def test_the_best_bridge_on_both_sides_is_offered_once(self):
        a = track("a", 120, "House", artist="One", sound=sound(0.8, 0.8))
        b = track("b", 120, "House", artist="Two", sound=sound(0.2, 0.2))   # loud into calm: a jump
        bridge = self.candidate("/m/bridge.flac", 121, "House", 0.75, 0.3)
        half = self.candidate("/m/half.flac", 120, "House", 0.8, 0.75)       # smooth in, still a jump out
        found = organise.fill_suggestions([a, b], [half, bridge])
        self.assertEqual(bridge["key"], found["a"]["key"])

    def test_no_track_already_there_nor_the_artist_of_either_side(self):
        a = track("a", 120, "House", artist="One", sound=sound(0.8, 0.8))
        b = track("b", 120, "House", artist="Two", sound=sound(0.2, 0.2))
        same_artist = self.candidate("/m/one.flac", 121, "House", 0.75, 0.3, artist="One")
        self.assertEqual({}, organise.fill_suggestions([a, b], [same_artist]))

    def test_a_smooth_seam_gets_nothing(self):
        a = track("a", 120, "House", sound=sound(0.5, 0.5))
        b = track("b", 121, "House", sound=sound(0.5, 0.5))
        self.assertEqual({}, organise.fill_suggestions([a, b], [self.candidate("/m/x.flac", 120, "House", .5, .5)]))


class Keys(unittest.TestCase):
    def test_a_row_is_known_by_its_track_then_its_number(self):
        self.assertEqual("t:42", organise.row_key(row(3, "42")))
        self.assertEqual("n:3", organise.row_key(row(3)))

    def test_deezer_keys_follow_the_numbers_once_each(self):
        rows = [row(2, "b"), row(1, "a"), row(3, "a")]
        self.assertEqual(["t:a", "t:b"], organise.deezer_keys(rows))

    def test_reconcile_drops_what_left_and_appends_what_came(self):
        present = ["t:a", "t:b", "t:new"]
        self.assertEqual(["t:b", "t:a", "t:new"], organise.reconcile(["t:gone", "t:b", "t:a", "t:b"], present))
        self.assertEqual(["t:a", "t:b", "t:new"], organise.reconcile([], present))


class Played(unittest.TestCase):
    def test_without_a_published_order_the_rows_are_untouched(self):
        rows = [row(1, "a"), row(2, "b")]
        self.assertEqual(rows, organise.playable_rows(rows, {}))
        # A draft is never what Navidrome plays.
        self.assertEqual(rows, organise.playable_rows(rows, {"draft": ["t:b", "t:a"]}))

    def test_the_published_order_is_played_and_numbered(self):
        rows = [row(1, "a"), row(2, "b"), row(3, "c")]
        played = organise.playable_rows(rows, {"keys": ["t:c", "t:a"], "draft": ["t:b", "t:a", "t:c"]})
        self.assertEqual(["c", "a", "b"], [r["track_id"] for r in played])
        self.assertEqual([1, 2, 3], [r["order"] for r in played])
        self.assertEqual(["c", "a", "b"], [r["track_id"] for r in organise.played_order(played)])
        self.assertEqual([2, 3, 1], [organise.position_of(r) for r in sorted(played, key=lambda r: r["number"])])


class Routes(unittest.TestCase):
    PID = "777"

    @classmethod
    def setUpClass(cls):
        from app import app
        cls.app = app

    def setUp(self):
        from core.deezer import save_playlists

        save_playlists([{"id": self.PID, "title": "Mine"}])
        config.save_preview_state({})
        self.rows = [row(1, "a", deezer_genre=None), row(2, "b"), row(3, "c")]
        preview = {"playlist_id": self.PID, "playlist_title": "Mine", "rows": self.rows}
        patches = [mock.patch.dict(os.environ, {"DISABLE_AUTH": "true"}),
                   mock.patch("routes.playlists.build_playlist_preview", side_effect=lambda pid: preview),
                   mock.patch("routes.playlists.playlist_title", return_value="Mine")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.published = mock.patch("core.publish.publish", return_value=(None, {})).start()
        import routes.playlists
        routes.playlists._SUGGESTIONS.clear()
        self.addCleanup(mock.patch.stopall)
        self.client = self.app.test_client()

    def url(self, action=""):
        return f"/playlist/{self.PID}/order" + (f"/{action}" if action else "")

    def test_a_playlist_starts_in_deezers_order(self):
        data = self.client.get(self.url()).get_json()
        self.assertEqual("deezer", data["state"])
        self.assertEqual(["t:a", "t:b", "t:c"], [t["key"] for t in data["tracks"]])
        self.assertEqual(2, len(data["seams"]))
        self.assertTrue(data["can_edit"])

    def test_a_draft_is_saved_and_never_published(self):
        data = self.client.post(self.url("draft"), json={"keys": ["t:c", "t:a", "t:b"]}).get_json()
        self.assertEqual("draft", data["state"])
        self.assertEqual(["t:c", "t:a", "t:b"], [t["key"] for t in data["tracks"]])
        self.published.assert_not_called()
        self.assertEqual("draft", self.client.get(self.url()).get_json()["state"])

    def test_a_draft_must_hold_every_track_once(self):
        for keys in (["t:a", "t:b"], ["t:a", "t:b", "t:b"], ["t:a", "t:b", "t:x"], "t:a"):
            self.assertEqual(400, self.client.post(self.url("draft"), json={"keys": keys}).status_code, keys)
        self.assertEqual("deezer", self.client.get(self.url()).get_json()["state"])

    def test_publish_sends_the_draft_once(self):
        self.assertEqual(400, self.client.post(self.url("publish")).status_code)
        self.client.post(self.url("draft"), json={"keys": ["t:b", "t:c", "t:a"]})
        data = self.client.post(self.url("publish")).get_json()
        self.assertEqual("published", data["state"])
        self.published.assert_called_once()
        self.assertEqual(["t:b", "t:c", "t:a"], organise.read_arrangement(self.PID)["keys"])
        self.assertNotIn("draft", organise.read_arrangement(self.PID))

    def test_discard_keeps_the_published_order(self):
        self.client.post(self.url("draft"), json={"keys": ["t:b", "t:c", "t:a"]})
        self.client.post(self.url("publish"))
        self.client.post(self.url("draft"), json={"keys": ["t:a", "t:b", "t:c"]})
        data = self.client.post(self.url("discard")).get_json()
        self.assertEqual("published", data["state"])
        self.assertEqual(["t:b", "t:c", "t:a"], [t["key"] for t in data["tracks"]])
        self.assertEqual(1, self.published.call_count)

    def test_reset_goes_back_to_deezer_and_publishes(self):
        self.client.post(self.url("draft"), json={"keys": ["t:b", "t:c", "t:a"]})
        self.client.post(self.url("publish"))
        data = self.client.post(self.url("reset")).get_json()
        self.assertEqual("deezer", data["state"])
        self.assertEqual(2, self.published.call_count)
        self.assertEqual({}, organise.read_arrangement(self.PID))

    def test_propose_writes_a_draft_and_asks_before_replacing_one(self):
        features = {"t:a": {"bpm": 120, "genre": "House"}, "t:b": {"bpm": 60, "genre": "Jazz"},
                    "t:c": {"bpm": 121, "genre": "House"}}
        with mock.patch("core.organise.gather_features", return_value=features), \
                mock.patch("routes.playlists.threading.Thread") as thread:
            thread.side_effect = lambda target, daemon: mock.Mock(start=target)
            self.assertEqual(200, self.client.post(self.url("propose")).status_code)
            arrangement = organise.read_arrangement(self.PID)
            # The Jazz track is not wedged between the two House ones.
            self.assertIn(arrangement["draft"].index("t:b"), (0, 2))
            self.assertEqual({"t:a", "t:b", "t:c"}, set(arrangement["draft"]))
            self.published.assert_not_called()
            self.assertEqual(409, self.client.post(self.url("propose")).status_code)
            self.assertEqual(200, self.client.post(self.url("propose"), json={"replace": True}).status_code)

    def test_turning_genre_off_changes_what_is_a_jump_and_survives_a_reset(self):
        self.assertEqual(400, self.client.post(self.url("genre"), json={}).status_code)
        data = self.client.post(self.url("genre"), json={"enabled": False}).get_json()
        self.assertFalse(data["genre"])
        self.assertFalse(data["can_reset"])
        self.published.assert_not_called()
        self.client.post(self.url("draft"), json={"keys": ["t:c", "t:b", "t:a"]})
        self.assertTrue(self.client.post(self.url("publish")).get_json()["can_reset"])
        self.assertFalse(self.client.post(self.url("reset")).get_json()["genre"])

    def test_a_curve_is_saved_for_the_next_proposal_and_checked(self):
        data = self.client.post(self.url("curve"), json={"preset": "build", "points": organise.PRESETS["build"]}).get_json()
        self.assertEqual(organise.PRESETS["build"], data["curve"]["points"])
        self.assertEqual(400, self.client.post(self.url("curve"), json={"points": [2, 0, 0, 0, 0]}).status_code)
        self.assertIsNone(self.client.post(self.url("curve"), json={"points": None}).get_json()["curve"])
        self.published.assert_not_called()

    def filled(self, tmp):
        """A library track that bridges the jump between b and c, offered by the server."""
        path = os.path.join(tmp, "bridge.flac")
        open(path, "wb").close()
        quiet, loud = {"energy": 0.35, "bands": [0.125] * 8}, {"energy": 0.65, "bands": [0.125] * 8}
        middle = {"energy": 0.5, "bands": [0.125] * 8}
        features = {"t:a": {"bpm": 120, "genre": "House", "sound": {"intro": loud, "outro": loud, "body": loud}},
                    "t:b": {"bpm": 120, "genre": "House", "sound": {"intro": loud, "outro": loud, "body": loud}},
                    "t:c": {"bpm": 120, "genre": "House", "sound": {"intro": quiet, "outro": quiet, "body": quiet}}}
        organise.change_arrangement(self.PID, lambda saved: {"features": features})
        candidate = {"key": organise.added_key(path), "path": path, "track_key": "bridge", "name": "Lib - Bridge",
                     "artist": "Lib", "title": "Bridge", "album": "", "bpm": 120.0, "genre": "House",
                     "sound": {"intro": {"energy": 0.6, "bands": [0.125] * 8}, "outro": {"energy": 0.4, "bands": [0.125] * 8},
                               "body": middle},
                     "artist_key": "lib", "album_key": ""}
        mock.patch("core.organise.library_candidates", return_value=[candidate]).start()
        return candidate

    def test_a_suggested_track_is_filled_in_published_and_reset_away(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            candidate = self.filled(tmp)
            suggestions = self.client.get(self.url("suggestions")).get_json()["suggestions"]
            self.assertEqual([("t:b", candidate["key"])], [(s["after"], s["key"]) for s in suggestions])
            self.assertNotIn("path", {k for k in suggestions[0] if suggestions[0][k] is None})
            # A request never names a file: an unknown key is refused.
            self.assertEqual(409, self.client.post(self.url("fill"), json={"after": "t:b", "key": "f:nope"}).status_code)
            data = self.client.post(self.url("fill"), json={"after": "t:b", "key": candidate["key"]}).get_json()
            self.assertEqual(["t:a", "t:b", candidate["key"], "t:c"], [t["key"] for t in data["tracks"]])
            self.assertTrue(data["tracks"][2]["added"])
            self.published.assert_not_called()

            self.client.post(self.url("publish"))
            rows = organise.playable_rows(self.rows, organise.read_arrangement(self.PID))
            self.assertEqual(candidate["path"], rows[2]["local_path"])
            self.assertTrue(rows[2]["added"])
            self.assertEqual(1, self.published.call_count)

            self.client.post(self.url("reset"))
            self.assertEqual(["t:a", "t:b", "t:c"],
                             [organise.row_key(r) for r in organise.playable_rows(self.rows, organise.read_arrangement(self.PID))])

    def test_a_filled_track_is_removed_by_leaving_it_out_of_the_draft(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            candidate = self.filled(tmp)
            self.client.post(self.url("fill"), json={"all": True})
            data = self.client.post(self.url("draft"), json={"keys": ["t:c", "t:a", "t:b"]}).get_json()
            self.assertEqual(["t:c", "t:a", "t:b"], [t["key"] for t in data["tracks"]])
            # Not a key it never had.
            self.assertEqual(400, self.client.post(self.url("draft"), json={"keys": ["t:c", "t:a", "t:b", "f:x"]}).status_code)
            self.assertNotIn(candidate["key"], organise.read_arrangement(self.PID).get("added") or {})

    def test_another_accounts_playlist_is_read_but_not_changed(self):
        with mock.patch("routes.playlists.accounts_for", return_value=["someone-else"]), \
                mock.patch("routes.playlists.account_context.own_profiles", return_value=set()), \
                mock.patch("routes.playlists.account_context.may_see_playlist", return_value=True):
            self.assertFalse(self.client.get(self.url()).get_json()["can_edit"])
            self.assertEqual(403, self.client.post(self.url("draft"), json={"keys": ["t:a", "t:b", "t:c"]}).status_code)


class NavidromeRoutes(unittest.TestCase):
    """A playlist made by hand in Navidrome: changed only by publish, in place."""

    @classmethod
    def setUpClass(cls):
        from app import app
        cls.app = app

    def setUp(self):
        from pathlib import Path

        from core import nd_accounts
        from tests.fake_subsonic import FakeSubsonic

        Path(config.DATA_DIR, "navidrome_accounts.json").unlink(missing_ok=True)
        config.save_preview_state({})
        patch = mock.patch.dict(os.environ, {"DISABLE_AUTH": "true"})
        patch.start()
        self.addCleanup(patch.stop)
        self.server = FakeSubsonic().start()
        self.addCleanup(self.server.stop)
        self.server.add_user("alice", "alice-pass")
        self.server.add_user("bob", "bob-pass")
        for song, bpm, genre in (("s1", 120, "House"), ("s2", 60, "Jazz"), ("s3", 121, "House")):
            self.server.add_song(song, f"Song {song}", f"Artist {song}", bpm=bpm, genre=genre)
        self.server.playlists["hand-1"] = {"id": "hand-1", "name": "Mine", "owner": "alice", "comment": "",
                                           "public": False, "songs": ["s1", "s2", "s3", "s1"], "created": "", "changed": ""}
        self.server.playlists["bob-1"] = {"id": "bob-1", "name": "Bob's", "owner": "bob", "comment": "",
                                          "public": False, "songs": ["s1"], "created": "", "changed": ""}
        nd_accounts.ensure_initial()
        self.alice = nd_accounts.create({"label": "Alice", "url": self.server.url, "username": "alice",
                                         "secret": "alice-pass"})["id"]
        self.client = self.app.test_client()

    def url(self, action="", playlist="hand-1"):
        return f"/api/navidrome/playlists/{self.alice}/{playlist}/order" + (f"/{action}" if action else "")

    def test_it_starts_in_navidromes_order_with_its_tempos(self):
        data = self.client.get(self.url()).get_json()
        self.assertEqual("navidrome", data["state"])
        self.assertEqual("navidrome", data["source"])
        # The same song twice is two tracks.
        self.assertEqual(["s:s1#1", "s:s2#1", "s:s3#1", "s:s1#2"], [t["key"] for t in data["tracks"]])
        self.assertEqual(120.0, data["tracks"][0]["bpm"])

    def propose(self, **body):
        import threading

        real = threading.Thread

        def thread(*args, target=None, **kwargs):
            # Only the proposal runs inline: the fake Navidrome keeps its own threads.
            return mock.Mock(start=target) if getattr(target, "__name__", "") == "runner" else real(*args, target=target, **kwargs)

        with mock.patch("routes.navidrome_playlists.threading.Thread", side_effect=thread), \
                mock.patch("routes.navidrome_playlists._local_files", return_value={}):
            return self.client.post(self.url("propose"), json=body)

    def test_propose_and_edit_never_touch_navidrome(self):
        self.assertEqual(200, self.propose().status_code)
        self.assertEqual("draft", self.client.get(self.url()).get_json()["state"])
        self.assertEqual(409, self.propose().status_code)
        self.client.post(self.url("draft"), json={"keys": ["s:s2#1", "s:s1#1", "s:s3#1", "s:s1#2"]})
        self.assertEqual(["s1", "s2", "s3", "s1"], self.server.playlists["hand-1"]["songs"])

    def test_publish_writes_the_order_in_place_and_keeps_doubles(self):
        self.client.post(self.url("draft"), json={"keys": ["s:s2#1", "s:s1#2", "s:s3#1", "s:s1#1"]})
        data = self.client.post(self.url("publish")).get_json()
        self.assertEqual("navidrome", data["state"])
        self.assertEqual(["s2", "s1", "s3", "s1"], self.server.playlists["hand-1"]["songs"])
        self.assertNotIn("draft", organise.read_arrangement(f"navidrome:{self.alice}:hand-1"))

    def test_a_playlist_changed_in_navidrome_is_not_overwritten(self):
        self.client.post(self.url("draft"), json={"keys": ["s:s3#1", "s:s2#1", "s:s1#1", "s:s1#2"]})
        self.server.playlists["hand-1"]["songs"] = ["s1", "s2"]          # edited in Navidrome meanwhile
        response = self.client.post(self.url("publish"))
        self.assertEqual(409, response.status_code)
        self.assertEqual(["s1", "s2"], self.server.playlists["hand-1"]["songs"])
        self.assertEqual(["s:s2#1", "s:s1#1"], organise.read_arrangement(f"navidrome:{self.alice}:hand-1")["draft"])

    def test_a_draft_must_hold_every_track_once(self):
        response = self.client.post(self.url("draft"), json={"keys": ["s:s1#1", "s:s2#1", "s:s3#1"]})
        self.assertEqual(400, response.status_code)

    def test_a_library_track_filled_in_is_written_at_publish_with_its_song_id(self):
        import routes.playlists

        routes.playlists._SUGGESTIONS.clear()
        self.server.add_song("s9", "Bridge", "Lib", bpm=90, genre="House")
        candidate = {"key": "f:bridge", "path": "/m/bridge.flac", "track_key": "lib|bridge", "name": "Lib - Bridge",
                     "artist": "Lib", "title": "Bridge", "album": "", "bpm": 90.0, "genre": "House", "sound": None,
                     "artist_key": "lib", "album_key": ""}
        with mock.patch("core.organise.fill_suggestions", return_value={"s:s1#1": candidate}), \
                mock.patch("core.organise.library_candidates", return_value=[candidate]):
            with mock.patch("core.publish.resolve", return_value=([], 1, 0)):
                self.assertEqual(409, self.client.post(self.url("fill"), json={"all": True}).status_code)
            with mock.patch("core.publish.resolve", return_value=(["s9"], 0, 0)):
                data = self.client.post(self.url("fill"), json={"after": "s:s1#1", "key": "f:bridge"}).get_json()
        self.assertEqual(["s:s1#1", "f:bridge", "s:s2#1", "s:s3#1", "s:s1#2"], [t["key"] for t in data["tracks"]])
        self.assertEqual(["s1", "s2", "s3", "s1"], self.server.playlists["hand-1"]["songs"])
        self.client.post(self.url("publish"))
        self.assertEqual(["s1", "s9", "s2", "s3", "s1"], self.server.playlists["hand-1"]["songs"])
        data = self.client.post(self.url("reset")).get_json()
        self.assertEqual(["s1", "s2", "s3", "s1"], self.server.playlists["hand-1"]["songs"])
        self.assertFalse(data["can_reset"])

    def test_reset_brings_the_order_before_the_first_publish_back(self):
        self.assertEqual(400, self.client.post(self.url("reset")).status_code)
        for keys in (["s:s3#1", "s:s2#1", "s:s1#1", "s:s1#2"], ["s:s2#1", "s:s3#1", "s:s1#1", "s:s1#2"]):
            self.client.post(self.url("draft"), json={"keys": keys})
            self.assertTrue(self.client.post(self.url("publish")).get_json()["can_reset"])
        # Changed in Navidrome since: s3 removed, s4 added. Both choices are kept.
        self.server.add_song("s4", "Song s4", "Artist s4")
        self.server.playlists["hand-1"]["songs"] = ["s4", "s2", "s1", "s1"]
        self.client.post(self.url("reset"))
        self.assertEqual(["s1", "s2", "s1", "s4"], self.server.playlists["hand-1"]["songs"])

    def test_a_refused_publish_leaves_nothing_to_restore(self):
        from core import subsonic

        self.client.post(self.url("draft"), json={"keys": ["s:s2#1", "s:s1#2", "s:s3#1", "s:s1#1"]})
        real = subsonic.Client.call

        def call(client, method, **params):
            if method == "createPlaylist":
                raise subsonic.SubsonicError(50, "no")
            return real(client, method, **params)

        with mock.patch.object(subsonic.Client, "call", call):
            self.assertEqual(502, self.client.post(self.url("publish")).status_code)
        data = self.client.get(self.url()).get_json()
        self.assertEqual(("draft", False), (data["state"], data["can_reset"]))

    def test_the_genre_choice_is_kept_and_checked(self):
        self.assertEqual(400, self.client.post(self.url("genre"), json={"enabled": "no"}).status_code)
        self.assertFalse(self.client.post(self.url("genre"), json={"enabled": False}).get_json()["genre"])
        self.propose()
        self.client.post(self.url("publish"))
        self.assertFalse(self.client.get(self.url()).get_json()["genre"])

    def test_another_users_playlist_is_neither_read_nor_changed(self):
        self.assertEqual(404, self.client.get(self.url(playlist="bob-1")).status_code)
        self.assertEqual(404, self.client.post(self.url("propose", playlist="bob-1")).status_code)
        self.assertEqual(["s1"], self.server.playlists["bob-1"]["songs"])


if __name__ == "__main__":
    unittest.main()
