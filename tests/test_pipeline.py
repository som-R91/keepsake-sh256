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


    def test_same_picture_different_metadata_at_another_path(self):
        tmp = Path(tempfile.mkdtemp(prefix="keepsake-merge-pic-"))

        def jpeg(path, color, **tags):
            path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=64x48",
                            "-frames:v", "1", str(path)], check=True)
            if tags:
                subprocess.run(["exiftool", "-q", "-overwrite_original", *[f"-{k}={v}" for k, v in tags.items()],
                                str(path)], check=True)

        def plan(*opts):
            step("08_merge.py", "--source", str(b), "--dest", str(a), *opts)
            import csv
            with open(tmp / "merge B into A.work" / "merge_plan.csv", newline="", encoding="utf-8") as f:
                return {r["from"]: r for r in csv.DictReader(f)}

        try:
            a, b = tmp / "A", tmp / "B"
            # Same picture, date differs, so it sits in another month under the same name.
            jpeg(a / "2025-01" / "IMG_10.jpg", "red", DateTimeOriginal="2025:01:31 23:00:00")
            jpeg(b / "2025-02" / "IMG_10.jpg", "red", DateTimeOriginal="2025:02:01 01:00:00")
            # Same picture under a different name and folder: found only with --same-picture-check all.
            jpeg(a / "2025-03" / "Album" / "beach.jpg", "blue", **{"XMP-dc:Subject": "Album"})
            jpeg(b / "2025-03" / "IMG_20.jpg", "blue")
            # Same name, different picture: not flagged.
            jpeg(a / "2025-04" / "IMG_30.jpg", "green")
            jpeg(b / "2025-05" / "IMG_30 (2).jpg", "yellow", **{"XMP-dc:Description": "x"})
            # Identical bytes at another path: a duplicate, not a metadata difference.
            jpeg(a / "2025-06" / "IMG_40.jpg", "white")
            (b / "2025-07").mkdir(parents=True)
            shutil.copy2(a / "2025-06" / "IMG_40.jpg", b / "2025-07" / "IMG_40.jpg")
            # Same path, same picture, different metadata: the existing clash check still works.
            jpeg(a / "2025-08" / "IMG_50.jpg", "purple")
            jpeg(b / "2025-08" / "IMG_50.jpg", "purple", **{"XMP-dc:Description": "edited"})

            rows = plan()
            self.assertEqual(rows["2025-02/IMG_10.jpg"]["note"],
                             "same picture as 2025-01/IMG_10.jpg but different metadata")
            self.assertEqual(rows["2025-02/IMG_10.jpg"]["to"], "2025-02/IMG_10.jpg", "both kept, nothing renamed")
            self.assertEqual(rows["2025-03/IMG_20.jpg"]["note"], "")
            self.assertEqual(rows["2025-05/IMG_30 (2).jpg"]["note"], "")
            self.assertNotIn("same picture", rows["2025-07/IMG_40.jpg"]["note"])
            self.assertEqual(rows["2025-08/IMG_50.jpg"]["note"],
                             "renamed: same picture as 2025-08/IMG_50.jpg but different metadata")

            rows = plan("--same-picture-check", "all")
            self.assertEqual(rows["2025-03/IMG_20.jpg"]["note"],
                             "same picture as 2025-03/Album/beach.jpg but different metadata")
            self.assertEqual(rows["2025-05/IMG_30 (2).jpg"]["note"], "")

            rows = plan("--same-picture-check", "off")
            self.assertEqual(rows["2025-02/IMG_10.jpg"]["note"], "")

            step("08_merge.py", "--source", str(b), "--dest", str(a), "--apply")
            self.assertTrue((a / "2025-01" / "IMG_10.jpg").exists())
            self.assertTrue((a / "2025-02" / "IMG_10.jpg").exists())
            report = (tmp / "merge B into A.work" / "merge_report.md").read_text(encoding="utf-8")
            self.assertIn("## Same picture, different metadata (2)", report)
            self.assertIn("- 2025-02/IMG_10.jpg: same picture as 2025-01/IMG_10.jpg but different metadata", report)
            self.assertIn("- 2025-08/IMG_50 (2).jpg: same picture as 2025-08/IMG_50.jpg but different metadata",
                          report)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
