import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from core import audio_tempo as tempo

RATE = 22050


def clicks(bpm, seconds=30, rate=RATE):
    samples = np.zeros(int(seconds * rate), dtype="float32")
    rng = np.random.default_rng(1)
    step = int(rate * 60 / bpm)
    for start in range(0, len(samples) - 400, step):
        samples[start:start + 400] += rng.normal(0, 0.6, 400).astype("float32") * np.exp(-np.arange(400) / 80)
    return samples


class Estimate(unittest.TestCase):
    def assertSameTempo(self, found, bpm):
        self.assertIsNotNone(found)
        self.assertLess(tempo.tempo_distance(found, bpm), 0.04, (found, bpm))

    def test_finds_the_tempo_of_a_pulse(self):
        for bpm in (84, 110, 128, 150, 175):
            self.assertSameTempo(tempo.estimate(clicks(bpm), RATE), bpm)

    def test_other_sample_rates(self):
        self.assertSameTempo(tempo.estimate(clicks(120, rate=44100), 44100), 120)

    def test_silence_has_no_tempo(self):
        self.assertIsNone(tempo.estimate(np.zeros(RATE * 30), RATE))

    def test_too_short_has_no_tempo(self):
        self.assertIsNone(tempo.estimate(clicks(120, seconds=3), RATE))


class Sources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_reads_a_file_without_changing_it(self):
        path = self.folder / "song.flac"
        sf.write(path, clicks(128, seconds=90), RATE)
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.assertLess(tempo.tempo_distance(tempo.file_tempo(path), 128), 0.04)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_unreadable_file_has_no_tempo(self):
        path = self.folder / "broken.flac"
        path.write_bytes(b"not audio at all")
        self.assertIsNone(tempo.file_tempo(path))

    def test_missing_file_has_no_tempo(self):
        self.assertIsNone(tempo.file_tempo(self.folder / "gone.flac"))

    def test_garbage_data_has_no_tempo(self):
        self.assertIsNone(tempo.data_tempo(b"ID3\x04\x00\x00\x00\x00\x00\x00nothing"))


class Distance(unittest.TestCase):
    def test_half_and_double_are_the_same_tempo(self):
        self.assertAlmostEqual(tempo.tempo_distance(90, 180), 0)
        self.assertAlmostEqual(tempo.tempo_distance(160, 80), 0)

    def test_different_tempos_are_apart(self):
        self.assertGreater(tempo.tempo_distance(100, 130), 0.3)


class Fit(unittest.TestCase):
    def test_close_tempo_fits_and_a_far_one_does_not(self):
        seeds = [(120, 1)]
        self.assertGreater(tempo.tempo_fit(122, seeds), 0.9)
        self.assertLess(tempo.tempo_fit(150, seeds), 0.1)

    def test_a_rarely_played_outlier_barely_counts(self):
        # An album mostly at 100, with one rarely played track at 140: the mean
        # (about 102) is not what counts, and 140 stays a poor fit.
        seeds = [(100, 50), (100, 40), (140, 1)]
        self.assertGreater(tempo.tempo_fit(100, seeds), 0.9)
        self.assertLess(tempo.tempo_fit(140, seeds), 0.1)

    def test_two_tempos_stay_two_instead_of_their_mean(self):
        seeds = [(90, 10), (130, 10)]
        self.assertGreater(tempo.tempo_fit(90, seeds), 0.4)
        self.assertGreater(tempo.tempo_fit(130, seeds), 0.4)
        self.assertLess(tempo.tempo_fit(110, seeds), 0.1)

    def test_unknown_tempo_gives_no_answer(self):
        self.assertIsNone(tempo.tempo_fit(None, [(120, 1)]))
        self.assertIsNone(tempo.tempo_fit(120, [(None, 1)]))
        self.assertIsNone(tempo.tempo_fit(120, []))


if __name__ == "__main__":
    unittest.main()


class SoundProfile(unittest.TestCase):
    """How a file sounds where it starts and where it ends, past any silence."""

    def write(self, samples):
        folder = tempfile.mkdtemp()
        path = Path(folder) / "track.flac"
        sf.write(path, samples, RATE, format="FLAC")
        return path

    def test_a_track_that_starts_calm_and_ends_loud(self):
        rng = np.random.default_rng(2)
        t = np.arange(40 * RATE) / RATE
        calm = (0.03 * np.sin(2 * np.pi * 220 * t)).astype("float32")
        loud = (0.6 * rng.normal(0, 1, len(t))).clip(-1, 1).astype("float32")
        silence = np.zeros(5 * RATE, dtype="float32")
        profile = tempo.sound_profile(self.write(np.concatenate([silence, calm, loud, silence])))
        self.assertLess(profile["intro"]["energy"] + 0.3, profile["outro"]["energy"])
        self.assertAlmostEqual(1.0, sum(profile["outro"]["bands"]), places=3)

    def test_a_low_tone_sits_in_the_low_bands(self):
        t = np.arange(30 * RATE) / RATE
        found = tempo.describe((0.3 * np.sin(2 * np.pi * 60 * t)).astype("float32"), RATE)
        self.assertGreater(sum(found["bands"][:2]), 0.9)

    def test_silence_and_unreadable_files_have_no_profile(self):
        self.assertIsNone(tempo.describe(np.zeros(5 * RATE, dtype="float32"), RATE))
        self.assertIsNone(tempo.sound_profile("/nowhere/track.flac"))


class Loudness(unittest.TestCase):
    """EBU R128 loudness, as ReplayGain 2 uses it: the gain to reach -18 LUFS, and the peak."""

    def write(self, samples, rate=48000, name="tone.flac"):
        folder = tempfile.mkdtemp()
        path = Path(folder) / name
        sf.write(path, samples, rate)
        return path

    def sine(self, amplitude, seconds=10, rate=48000, channels=1):
        t = np.arange(int(seconds * rate)) / rate
        wave = (amplitude * np.sin(2 * np.pi * 1000 * t)).astype("float32")
        return wave if channels == 1 else np.stack([wave] * channels, axis=1)

    def test_loudness_of_a_full_scale_sine(self):
        gain, peak = tempo.loudness(self.write(self.sine(1.0)))
        self.assertAlmostEqual(-18 - (-3.01), gain, delta=0.1)
        self.assertAlmostEqual(1.0, peak, delta=0.001)

    def test_quieter_file_gets_more_gain(self):
        loud, _ = tempo.loudness(self.write(self.sine(1.0)))
        quiet, _ = tempo.loudness(self.write(self.sine(0.1)))
        self.assertAlmostEqual(20.0, quiet - loud, delta=0.1)

    def test_stereo_counts_both_channels(self):
        mono, _ = tempo.loudness(self.write(self.sine(0.5)))
        stereo, _ = tempo.loudness(self.write(self.sine(0.5, channels=2)))
        self.assertAlmostEqual(3.01, mono - stereo, delta=0.1)

    def test_other_sample_rates(self):
        gain, _ = tempo.loudness(self.write(self.sine(1.0, rate=44100), rate=44100))
        self.assertAlmostEqual(-14.99, gain, delta=0.1)

    def test_surround_is_not_measured(self):
        # BS.1770 weighs surround channels and leaves out the LFE: not measured rather than wrong.
        self.assertIsNone(tempo.loudness(self.write(self.sine(0.5, channels=6))))

    def test_silence_and_too_short_have_no_loudness(self):
        self.assertIsNone(tempo.loudness(self.write(np.zeros(5 * 48000, dtype="float32"))))
        self.assertIsNone(tempo.loudness(self.write(self.sine(1.0, seconds=0.2))))
        self.assertIsNone(tempo.loudness("/nowhere/track.flac"))
