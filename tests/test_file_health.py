import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf
from mutagen.flac import FLAC, Picture
from PIL import Image

from core import file_health as health, metadata_fix, mixes_db


def jpeg(px):
    out = io.BytesIO()
    Image.new("RGB", (px, px), (200, 30, 30)).save(out, "JPEG")
    return out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for suffix in ("", "-wal", "-shm"):
            Path(f"{mixes_db.db_path()}{suffix}").unlink(missing_ok=True)
        shutil.rmtree(metadata_fix._journal_dir(), ignore_errors=True)
        self.conn = mixes_db.connect()
        self.addCleanup(self.conn.close)
        gain = mock.patch("core.file_health._writes_replaygain", return_value=True)
        gain.start()
        self.addCleanup(gain.stop)

    def flac(self, name="Album/a.flac", cover=512, **tags):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(path, np.random.default_rng(3).normal(0, 0.2, 22050 * 8).astype("float32"), 22050)
        audio = FLAC(path)
        for key, value in {"artist": "Arone", "title": "Song", "album": "Album", **tags}.items():
            if value:
                audio[key] = value
        if cover:
            picture = Picture()
            picture.type, picture.mime, picture.data = 3, "image/jpeg", jpeg(cover)
            audio.add_picture(picture)
        audio.save()
        return path

    def damage(self, path):
        data = bytearray(path.read_bytes())
        start = len(data) // 2
        data[start:start + 4000] = bytes(4000)
        path.write_bytes(bytes(data))


class Inspect(Base):
    def test_a_sound_file_with_every_tag_is_fine(self):
        found = health.inspect(self.flac(cover=1200, replaygain_track_gain="-3 dB"), replaygain=True)
        self.assertEqual(found, {"damaged": "", "missing": [], "cover_px": 1200})

    def test_finds_damaged_audio(self):
        path = self.flac()
        self.damage(path)
        self.assertTrue(health.inspect(path)["damaged"])

    def test_lists_missing_tags_cover_and_replaygain(self):
        found = health.inspect(self.flac(cover=0, album=""), replaygain=True)
        self.assertEqual(found["missing"], ["album", "cover", "replaygain"])

    def test_a_folder_cover_wins_over_the_embedded_one(self):
        path = self.flac(cover=512)
        (path.parent / "cover.jpg").write_bytes(jpeg(1400))
        self.assertEqual(health.inspect(path)["cover_px"], 1400)


class Check(Base):
    def test_reads_again_only_changed_files_and_forgets_gone_ones(self):
        a, b = self.flac("A/a.flac"), self.flac("B/b.flac")
        self.assertEqual(health.check(self.conn, [str(a), str(b)])["checked"], 2)
        self.assertEqual(health.check(self.conn, [str(a), str(b)])["checked"], 0)
        self.damage(b)
        self.assertEqual(health.check(self.conn, [str(a), str(b)])["checked"], 1)
        found = health.report(self.conn)
        self.assertEqual([d["path"] for d in found["damaged"]], [str(b)])
        self.assertEqual(found["small_covers"], [{"folder": str(a.parent), "px": 512}])
        health.check(self.conn, [str(a)])
        self.assertEqual(health.report(self.conn)["files"], 1)

    def test_damaged_files_are_not_also_listed_for_tags(self):
        path = self.flac(cover=0)
        self.damage(path)
        health.check(self.conn, [str(path)])
        found = health.report(self.conn)
        self.assertEqual((len(found["damaged"]), found["missing_tags"], found["missing_replaygain"]), (1, [], []))


class Covers(Base):
    def test_write_cover_replaces_the_picture_and_keeps_audio_and_tags(self):
        path = self.flac(cover=512, genre="Rap")
        before = sf.read(path)[0]
        self.assertTrue(metadata_fix.write_cover(path, jpeg(1200), self.conn))
        audio = FLAC(path)
        self.assertEqual([health.image_px(p.data) for p in audio.pictures], [1200])
        self.assertEqual((audio["genre"], audio["title"]), (["Rap"], ["Song"]))
        np.testing.assert_array_equal(sf.read(path)[0], before)

    def test_upgrade_covers_skips_an_album_deezer_does_not_have(self):
        path = self.flac(cover=512)
        health.check(self.conn, [str(path)])
        with mock.patch("core.file_health._album_cover", return_value=None):
            done = health.upgrade_covers(self.conn, [str(path.parent)])
        self.assertEqual(done["unknown"], [str(path.parent)])
        self.assertEqual(health.inspect(path)["cover_px"], 512)

    def test_upgrade_covers_writes_the_big_one(self):
        path = self.flac(cover=512)
        health.check(self.conn, [str(path)])
        with mock.patch("core.file_health._album_cover", return_value=jpeg(1200)):
            done = health.upgrade_covers(self.conn, [str(path.parent)], in_folder=False)
        self.assertEqual(done["fixed"], [str(path.parent)])
        self.assertEqual(health.report(self.conn)["small_covers"], [])


    def test_upgrade_covers_in_folder_leaves_the_files_alone(self):
        path = self.flac(cover=512)
        before = path.read_bytes()
        health.check(self.conn, [str(path)])
        with mock.patch("core.file_health._album_cover", return_value=jpeg(1200)):
            done = health.upgrade_covers(self.conn, [str(path.parent)], in_folder=True)
        self.assertEqual(done["fixed"], [str(path.parent)])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(health.image_px((path.parent / "cover.jpg").read_bytes()), 1200)
        self.assertEqual(health.report(self.conn)["small_covers"], [])


class Fixes(Base):
    def test_fill_tags_adds_only_what_is_missing(self):
        path = self.flac(album="", cover=0)
        song = {"SNG_TITLE": "Other", "ART_NAME": "Someone", "ALB_TITLE": "The album", "ALB_PICTURE": "x"}
        with mock.patch("core.file_health.identify", return_value=song), \
                mock.patch("core.deezer_dl._cover", return_value=jpeg(1200)):
            done = health.fill_tags(self.conn, [str(path)])
        self.assertEqual(done["fixed"], [str(path)])
        audio = FLAC(path)
        self.assertEqual((audio["album"], audio["title"], audio["artist"]), (["The album"], ["Song"], ["Arone"]))
        self.assertEqual(len(audio.pictures), 1)

    def test_redownload_keeps_the_file_when_the_new_one_is_damaged_too(self):
        path = self.flac()
        self.damage(path)
        before = path.read_bytes()
        with mock.patch("core.file_health.identify", return_value={"SNG_ID": "1"}), \
                mock.patch("core.file_health._download", return_value=b"not audio"), \
                mock.patch("core.deezer_dl._write_tags"):
            done = health.redownload(self.conn, [str(path)])
        self.assertEqual(len(done["errors"]), 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(path.parent.glob("*.redownload")))


if __name__ == "__main__":
    unittest.main()
