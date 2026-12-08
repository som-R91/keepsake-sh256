"""Build a small fake Google Takeout library for testing. Needs ffmpeg and exiftool."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
if root.exists():
    shutil.rmtree(root)
lib = root / "Google Photos"
for d in ["Photos from 2025", "Photos from 2024", "Trip to Vermont", "Shared stuff", "Archive"]:
    (lib / d).mkdir(parents=True)


def run(*a):
    subprocess.run(a, check=True, capture_output=True)


def jpg(path, color="red", size="640x480"):
    run("ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}", "-frames:v", "1", str(path))


def mp4(path, secs=2):
    run("ffmpeg", "-y", "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=10", "-t", str(secs),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))


def side(media: Path, ts, lat=0.0, lon=0.0, desc="", people=(), fav=False, name=None, title=None):
    j = {"title": title or media.name, "description": desc, "imageViews": "3",
         "creationTime": {"timestamp": str(ts + 86400)},
         "photoTakenTime": {"timestamp": str(ts), "formatted": ""},
         "geoData": {"latitude": lat, "longitude": lon, "altitude": 100.0},
         "geoDataExif": {"latitude": lat, "longitude": lon, "altitude": 100.0},
         "url": "https://photos.google.com/photo/x"}
    if people:
        j["people"] = [{"name": p} for p in people]
    if fav:
        j["favorited"] = True
    (media.parent / (name or (media.name + ".supplemental-metadata.json"))).write_text(json.dumps(j))


y25 = lib / "Photos from 2025"
# 1. photo with EXIF date (Toronto local, no offset) matching JSON; JSON adds GPS + people + fav
a = y25 / "PXL_20251012_134500000.jpg"; jpg(a, "red")
run("exiftool", "-overwrite_original", "-DateTimeOriginal=2025:10:12 13:45:00", str(a))
side(a, 1760291100, 43.7765833, -72.7725056, desc="Leaves", people=["Som", "Roma"], fav=True)
# 2. photo with no metadata at all
b = y25 / "IMG_0001.jpg"; jpg(b, "blue")
side(b, 1748000000, 44.5, -79.2)
# 3. date conflict: file says 2025-06-01 10:00 -04:00, JSON says one day later
c = y25 / "IMG_0002.jpg"; jpg(c, "green")
run("exiftool", "-overwrite_original", "-DateTimeOriginal=2025:06:01 10:00:00", "-OffsetTimeOriginal=-04:00", str(c))
side(c, 1748872800 + 86400)
# 4. Live Photo pair: JSON only for the still
lp = y25 / "IMG_1306_MP.JPG"; jpg(lp, "yellow"); side(lp, 1752000000)
mp4(y25 / "IMG_1306_MP.MP4", 1)
# 5. motion photo: JPEG + XMP container + appended MP4, and an edited copy without JSON
mot = y25 / "PXL_20250510_194107233.MP.jpg"; jpg(mot, "purple")
mp4(root / "tail.mp4", 1)
tail = (root / "tail.mp4").read_bytes()
run("exiftool", "-overwrite_original", "-XMP-GCamera:MotionPhoto=1", "-XMP-GCamera:MotionPhotoVersion=1",
    "-XMP-GCamera:MotionPhotoPresentationTimestampUs=0",
    "-XMP-GContainer:DirectoryItemSemantic=Primary", "-XMP-GContainer:DirectoryItemMime=image/jpeg",
    "-XMP-GContainer:DirectoryItemLength=0",
    "-XMP-GContainer:DirectoryItemSemantic+=MotionPhoto", "-XMP-GContainer:DirectoryItemMime+=video/mp4",
    f"-XMP-GContainer:DirectoryItemLength+={len(tail)}",
    "-DateTimeOriginal=2025:05:10 15:41:07", "-OffsetTimeOriginal=-04:00", str(mot))
with open(mot, "ab") as f:
    f.write(tail)
side(mot, 1746906067, 45.4215, -75.6972)
jpg(y25 / "PXL_20250510_194107233.MP-EFFECTS-edited.jpg", "magenta")
# 6. numbered copy quirk
n1 = y25 / "PXL_20250725_232755123(1).jpg"; jpg(n1, "white")
side(n1, 1753486075, name="PXL_20250725_232755123.jpg.supplemental-metadata(1).json")
n0 = y25 / "PXL_20250725_232755123.jpg"; jpg(n0, "gray"); side(n0, 1753486075)
# 7. long name with shortened JSON name
ln = y25 / "Screenshot_20250301-101112_Some Very Long Application Name.png"; jpg(ln, "orange")
side(ln, 1740841872, name="Screenshot_20250301-101112_Some Very Long Application N.json",
     title="Screenshot_20250301-101112_Some Very Long Application Name.png")
# 8. video with JSON and no internal date, spanning into November
v = y25 / "PXL_20251101_030000000.mp4"; mp4(v, 2); side(v, 1761966000, 43.65, -79.38)
# 9. 2024 photo in no album
d = lib / "Photos from 2024" / "IMG_9000.jpg"; jpg(d, "black"); side(d, 1704067200)
# Albums: copies of a and v in "Trip to Vermont"; b in "Shared stuff"; a also in Shared stuff
for src, alb in ((a, "Trip to Vermont"), (v, "Trip to Vermont"), (b, "Shared stuff"), (a, "Shared stuff")):
    shutil.copy(src, lib / alb / src.name)
    shutil.copy(src.parent / (src.name + ".supplemental-metadata.json"), lib / alb / (src.name + ".supplemental-metadata.json"))
(lib / "Trip to Vermont" / "metadata.json").write_text(json.dumps({"title": "Trip to Vermont"}))
(lib / "Shared stuff" / "metadata.json").write_text(json.dumps({"title": "Roma's shared stuff"}))
# Archive item only there
e = lib / "Archive" / "IMG_5000.jpg"; jpg(e, "pink"); side(e, 1730000000)
# junk
(lib / "._Archive").write_bytes(b"\0" * 4096)
(y25 / "._IMG_0001.jpg").write_bytes(b"\0" * 4096)
(lib / "shared_album_comments.json").write_text(json.dumps({"sharedAlbumComments": []}))
(root / "tail.mp4").unlink()
print("fixture at", lib)
