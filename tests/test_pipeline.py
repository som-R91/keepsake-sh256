"""End-to-end tests on a small fake Google Takeout library.

Run:  python3 -m unittest discover -s tests -v
Needs exiftool and ffmpeg on the PATH; skipped otherwise.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HAVE_TOOLS = bool(shutil.which("exiftool") and shutil.which("ffmpeg"))


def step(name, *args, check=True):
    r = subprocess.run([sys.executable, str(ROOT / "steps" / name), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"{name} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def exif(path, *tags):
    out = subprocess.run(["exiftool", "-j", "-n", "-G1", *[f"-{t}" for t in tags], str(path)],
                         capture_output=True, text=True).stdout
    return json.loads(out)[0]


@unittest.skipUnless(HAVE_TOOLS, "exiftool and ffmpeg are needed")
class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="keepsake-test-"))
        subprocess.run([sys.executable, str(ROOT / "tests" / "make_fixture.py"), str(cls.tmp)], check=True,
                       capture_output=True)
        cls.lib = cls.tmp / "Google Photos"
        cls.dest = cls.tmp / "Organized"
        L = ["--library", str(cls.lib)]
        step("01_inventory.py", *L)
        step("02_albums.py", *L, "--drop", "Shared stuff")
        step("03_conflicts.py", *L, "--default-decision", "suggested")
        step("04_embed.py", *L, "--apply")
        step("05_organize.py", *L, "--dest", str(cls.dest), "--apply")
        cls.verify = step("06_verify.py", *L, check=False)
        cls.db = sqlite3.connect(str(cls.tmp / "Google Photos.work" / "manifest.sqlite"))

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_01_every_file_matched(self):
        rules = dict(self.db.execute("SELECT COALESCE(match_rule,'none'), COUNT(*) FROM media GROUP BY 1").fetchall())
        self.assertNotIn("none", rules)
        self.assertGreaterEqual(rules.get("numbered copy", 0), 1)
        self.assertGreaterEqual(rules.get("shortened name", 0), 1)
        self.assertGreaterEqual(rules.get("live photo or motion half", 0), 1)
        self.assertGreaterEqual(rules.get("edited copy", 0), 1)

    def test_02_no_embed_failures(self):
        failed = self.db.execute("SELECT COUNT(*) FROM groups WHERE embed_status='failed'").fetchone()[0]
        self.assertEqual(failed, 0)

    def test_03_layout(self):
        d = self.dest
        self.assertTrue((d / "2025-10" / "Trip to Vermont" / "PXL_20251012_134500000.jpg").exists())
        self.assertTrue((d / "2025-10" / "Trip to Vermont" / "PXL_20251101_030000000.mp4").exists(),
                        "a video taken 03:00 UTC on 1 Nov is 31 Oct in Toronto")
        self.assertTrue((d / "2025-07" / "IMG_1306_MP.JPG").exists())
        self.assertTrue((d / "2025-07" / "IMG_1306_MP.MP4").exists(), "Live Photo halves stay together")
        self.assertTrue((d / "Archive" / "IMG_5000.jpg").exists(), "special folders stay at the root")
        self.assertFalse((d / "2025-05" / "Roma's shared stuff").exists(), "dropped album")

    def test_04_metadata_written(self):
        t = exif(self.dest / "2025-10" / "Trip to Vermont" / "PXL_20251012_134500000.jpg",
                 "Composite:GPSLatitude", "XMP-iptcExt:PersonInImage", "XMP-xmp:Rating", "XMP-dc:Subject")
        self.assertAlmostEqual(t["Composite:GPSLatitude"], 43.7765833, places=5)
        self.assertEqual(t["XMP-iptcExt:PersonInImage"], ["Som", "Roma"])
        self.assertEqual(t["XMP-xmp:Rating"], 5)
        self.assertEqual(t["XMP-dc:Subject"], "Trip to Vermont")

    def test_05_conflict_decision_applied(self):
        t = exif(self.dest / "2025-06" / "IMG_0002.jpg", "ExifIFD:DateTimeOriginal")
        self.assertEqual(t["ExifIFD:DateTimeOriginal"], "2025:06:03 10:00:00")

    def test_06_motion_photo_kept_its_video(self):
        row = self.db.execute("SELECT trailer_hash FROM groups WHERE keeper_relpath LIKE '%.MP.jpg'").fetchone()
        self.assertIsNotNone(row[0])

    def test_07_verify_passes(self):
        self.assertIn("PASSED", self.verify.stdout, self.verify.stdout)

    def test_08_verify_catches_damage_then_cleanup(self):
        victim = self.dest / "2025-06" / "IMG_0002.jpg"
        backup = victim.read_bytes()
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-XMP-dc:Description=tampered", str(victim)], check=True)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-ExifIFD:DateTimeOriginal=2000:01:01 00:00:00",
                        str(victim)], check=True)
        r = step("06_verify.py", "--library", str(self.lib), check=False)
        self.assertIn("FAILED", r.stdout)
        r = step("07_cleanup.py", "--library", str(self.lib), "--apply", check=False)
        self.assertNotEqual(r.returncode, 0, "clean-up must refuse after a failed verification")
        victim.write_bytes(backup)
        step("06_verify.py", "--library", str(self.lib))
        step("07_cleanup.py", "--library", str(self.lib), "--apply")
        meta = self.dest / "_takeout-metadata"
        self.assertEqual(len(list(meta.rglob("*.json"))), 18, "every JSON from the export is kept")
        self.assertFalse((self.dest / "_pending-delete").exists())
        left = [p for p in self.lib.rglob("*") if p.is_file()]
        self.assertEqual(left, [], f"library should be empty, found {left}")


@unittest.skipUnless(HAVE_TOOLS, "exiftool and ffmpeg are needed")
class MergeTest(unittest.TestCase):
    def test_merge_keeps_every_distinct_file(self):
        tmp = Path(tempfile.mkdtemp(prefix="keepsake-merge-"))
        try:
            a, b = tmp / "A", tmp / "B"
            for p in (a / "2025-01", b / "2025-01"):
                p.mkdir(parents=True)
            (a / "2025-01" / "same.jpg").write_bytes(b"identical")
            (b / "2025-01" / "same.jpg").write_bytes(b"identical")
            (a / "2025-01" / "clash.jpg").write_bytes(b"one")
            (b / "2025-01" / "clash.jpg").write_bytes(b"two")
            (b / "2025-01" / "CASE.jpg").write_bytes(b"case")
            (a / "2025-01" / "case.jpg").write_bytes(b"case")
            (b / "2025-01" / "new.jpg").write_bytes(b"new")
            step("08_merge.py", "--source", str(b), "--dest", str(a), "--apply")
            names = sorted(p.name for p in (a / "2025-01").iterdir())
            self.assertEqual(names, ["case.jpg", "clash (2).jpg", "clash.jpg", "new.jpg", "same.jpg"])
            self.assertEqual((a / "2025-01" / "clash (2).jpg").read_bytes(), b"two")
            step("08_merge.py", "--source", str(b), "--dest", str(a), "--finish", "--apply")
            self.assertFalse(b.exists(), "source removed once empty")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
