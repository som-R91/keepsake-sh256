"""Shared helpers for Keepsake.

Standard library only. Works on Python 3.9+ on macOS, Windows and Linux.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

VERSION = "0.1.0"

PHOTO_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".dng", ".gif",
             ".tif", ".tiff", ".bmp", ".avif", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".mts", ".m2ts", ".wmv", ".mp", ".webm"}
# Formats exiftool can write safely and that these scripts write to.
WRITABLE_PHOTO = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".dng", ".tif", ".tiff", ".avif"}
WRITABLE_VIDEO = {".mp4", ".mov", ".m4v", ".3gp"}
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini", ".picasa.ini", "picasa.ini"}
DEFAULT_SPECIAL = ["Archive", "Trash", "Failed Videos"]
ZERO_DATES = {"", "0000:00:00 00:00:00", "0000:00:00", "1904:01:01 00:00:00", "1970:01:01 00:00:00"}
PENDING_DIR = "_pending-delete"
META_DIR = "_takeout-metadata"
BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


# ----------------------------------------------------------------------------
# Small utilities
# ----------------------------------------------------------------------------

def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def fold(s: str) -> str:
    """Key for comparing names the way exFAT, Windows and macOS do: no case, NFC."""
    return nfc(s).casefold()


def is_junk(name: str) -> bool:
    return name.startswith("._") or name.lower() in JUNK_NAMES


def is_json(name: str) -> bool:
    return name.lower().endswith(".json")


def media_kind(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT:
        return "video"
    return "other"


def safe_folder_name(name: str) -> str:
    name = BAD_CHARS.sub("_", nfc(name)).strip().rstrip(".")
    return name or "_unnamed"


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000.0
    return f"{n:.1f} TB"


def parse_size(text: str) -> int:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmMgGtT]?)[bB]?\s*", text or "")
    if not m:
        raise ValueError(f"Not a size: {text!r} (examples: 50MB, 1.5GB)")
    mult = {"": 1, "k": 1e3, "m": 1e6, "g": 1e9, "t": 1e12}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def now_stamp() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(path, bufsize: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_tail(path, length: int) -> str:
    size = os.path.getsize(path)
    length = max(0, min(length, size))
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(size - length)
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def clean_dropped_path(text: str) -> str:
    """Accept a path pasted or dragged into a terminal (quotes, backslash escapes)."""
    t = (text or "").strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        t = t[1:-1]
    elif os.name != "nt":
        t = re.sub(r"\\(.)", r"\1", t)
    return os.path.expanduser(t.rstrip("/\\") if len(t) > 1 else t)


def write_csv(path: Path, header, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)


def read_csv(path: Path):
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ----------------------------------------------------------------------------
# Time zones and dates
# ----------------------------------------------------------------------------

def get_zone(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as e:  # Windows without the tzdata package, or a typo
        hint = ""
        if os.name == "nt":
            hint = "\nOn Windows, install time zone data once with:  python -m pip install tzdata"
        raise SystemExit(f"Unknown time zone {name!r}: {e}{hint}")


def fmt_offset(td: dt.timedelta) -> str:
    total = int(td.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


def parse_offset(s: str):
    m = re.fullmatch(r"\s*([+-])(\d{1,2}):?(\d{2})\s*", s or "")
    if not m:
        if (s or "").strip().upper() == "Z":
            return dt.timedelta(0)
        return None
    td = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return -td if m.group(1) == "-" else td


DATE_RE = re.compile(r"(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?")


def parse_exif_date(value):
    """Return (naive datetime, offset timedelta or None) from an exiftool date string."""
    if value is None:
        return None, None
    s = str(value).strip()
    if s in ZERO_DATES or s.startswith("0000"):
        return None, None
    m = DATE_RE.match(s)
    if not m:
        return None, None
    try:
        d = dt.datetime(*[int(m.group(i)) for i in range(1, 7)])
    except ValueError:
        return None, None
    off = parse_offset(m.group(7)) if m.group(7) else None
    return d, off


def exif_str(d: dt.datetime) -> str:
    return d.strftime("%Y:%m:%d %H:%M:%S")


# ----------------------------------------------------------------------------
# Settings, state and the manifest database
# ----------------------------------------------------------------------------

DEFAULTS = {
    "tz": "America/Toronto",
    "special_folders": DEFAULT_SPECIAL,
    "date_source": "file-first",
    "hash": True,
    "jobs": 4,
    "exiftool": "exiftool",
    "export_name": None,
    "dest": None,
    "month_format": "%Y-%m",
    "album_links": None,
    "copy_under": None,
    "rest": None,
    "on_name_clash": "rename",
    "policy": "fill",
    "people": True,
    "album_keywords": True,
    "favorites_rating": 5,
    "keep_backups": False,
    "time_tolerance": 60,
    "gps_tolerance": 50,
    "default_decision": None,
    "use_folder_names": False,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS state (step TEXT PRIMARY KEY, status TEXT, at TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS media (
  id INTEGER PRIMARY KEY,
  relpath TEXT UNIQUE,          -- path inside the library, '/' separated
  folder TEXT,                  -- top-level folder ('' for files at the root)
  folder_type TEXT,             -- album | special | year | root
  name TEXT, ext TEXT, kind TEXT,
  size INTEGER, mtime REAL,
  sha256 TEXT,
  json_relpath TEXT, match_rule TEXT,
  primary_relpath TEXT,         -- for Live Photo videos and edited copies: the original photo
  file_dt TEXT, file_off TEXT, file_date_tag TEXT,
  file_lat REAL, file_lon REAL, file_alt REAL,
  duration REAL,
  json_ts INTEGER, json_lat REAL, json_lon REAL, json_alt REAL,
  json_lat_exif REAL, json_lon_exif REAL,
  json_desc TEXT, json_people TEXT, json_fav INTEGER,
  date_local TEXT, date_off TEXT, date_source TEXT,
  read_error TEXT,
  grp INTEGER                   -- content group id (same sha256 = same group)
);
CREATE TABLE IF NOT EXISTS json_files (relpath TEXT PRIMARY KEY, media_relpath TEXT, rule TEXT);
CREATE TABLE IF NOT EXISTS groups (
  grp INTEGER PRIMARY KEY,
  keeper_relpath TEXT,          -- the copy that is kept, written to and moved
  sha256 TEXT, size INTEGER, kind TEXT,
  albums TEXT,                  -- JSON list of album folders holding this content
  special TEXT,                 -- special folder holding it, if any
  embed_status TEXT, embed_info TEXT,
  hash_before TEXT, hash_after TEXT, trailer_hash TEXT,
  dest_relpath TEXT, moved INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS placements (
  grp INTEGER, album TEXT, kind TEXT, dest_relpath TEXT, done INTEGER DEFAULT 0,
  PRIMARY KEY (grp, album)
);
CREATE TABLE IF NOT EXISTS setaside (src_relpath TEXT PRIMARY KEY, dest_relpath TEXT, grp INTEGER, reason TEXT, done INTEGER DEFAULT 0);
"""


class Ctx:
    """Everything a step needs: paths, settings, database, prompts and log."""

    def __init__(self, library: Path, work: Path, ui: "UI", overrides: dict, step: str):
        self.library = Path(library).resolve()
        self.work = Path(work).resolve()
        self.ui = ui
        self.step = step
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "logs").mkdir(exist_ok=True)
        self.settings_path = self.work / "settings.json"
        self.settings = dict(DEFAULTS)
        if self.settings_path.exists():
            try:
                self.settings.update(json.loads(self.settings_path.read_text(encoding="utf-8")))
            except Exception:
                pass
        for k, v in overrides.items():
            if v is not None:
                self.settings[k] = v
        if not self.settings.get("export_name"):
            self.settings["export_name"] = f"{dt.date.today():%Y-%m-%d} {self.library.name}"
        self.settings["library"] = str(self.library)
        self.save_settings()
        self.db = sqlite3.connect(str(self.work / "manifest.sqlite"))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.logf = open(self.work / "logs" / f"{step}-{dt.datetime.now():%Y%m%d-%H%M%S}.log", "a", encoding="utf-8")
        ui.logf = self.logf
        self.log(f"Keepsake {VERSION}, step {step}, library {self.library}")

    # settings -------------------------------------------------------------
    def get(self, key):
        return self.settings.get(key, DEFAULTS.get(key))

    def set(self, key, value):
        self.settings[key] = value
        self.save_settings()

    def save_settings(self):
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.settings, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.settings_path)

    @property
    def tz(self):
        return get_zone(self.get("tz"))

    @property
    def dest(self):
        d = self.get("dest")
        return Path(d).resolve() if d else None

    @property
    def special(self):
        return [s for s in self.get("special_folders") if s]

    # state ------------------------------------------------------------------
    def mark(self, step: str, status: str, summary: str = ""):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?,?,?)", (step, status, now_stamp(), summary))
        self.db.commit()

    def status(self, step: str):
        r = self.db.execute("SELECT * FROM state WHERE step=?", (step,)).fetchone()
        return dict(r) if r else None

    def require(self, step: str, label: str):
        st = self.status(step)
        if not st or st["status"] != "done":
            raise SystemExit(f"Run {label} first.")

    # logging ----------------------------------------------------------------
    def log(self, msg: str):
        self.logf.write(f"{now_stamp()}  {msg}\n")
        self.logf.flush()

    def abspath(self, rel: str) -> Path:
        return self.library.joinpath(*rel.split("/"))

    def destpath(self, rel: str) -> Path:
        return self.dest.joinpath(*rel.split("/"))

    def close(self):
        try:
            self.db.commit()
            self.db.close()
            self.logf.close()
        except Exception:
            pass


# ----------------------------------------------------------------------------
# Prompts: the same code serves the guided tool (asks) and scripts (flags)
# ----------------------------------------------------------------------------

class UI:
    def __init__(self, interactive: bool, assume_yes: bool = False, verbose: bool = False):
        self.interactive = interactive and (sys.stdin.isatty() or bool(os.environ.get("PTK_FORCE_TTY")))
        self.assume_yes = assume_yes
        self.verbose = verbose
        self.logf = None
        self._last_progress = 0.0

    def _log(self, msg):
        if self.logf:
            self.logf.write(f"{now_stamp()}  {msg}\n")
            self.logf.flush()

    def say(self, msg: str = ""):
        print(msg, flush=True)
        self._log(msg)

    def detail(self, msg: str):
        self._log(msg)
        if self.verbose:
            print(msg, flush=True)

    def warn(self, msg: str):
        self.say(f"! {msg}")

    def heading(self, msg: str):
        self.say("")
        self.say(msg)
        self.say("-" * min(len(msg), 70))

    def progress(self, done: int, total: int, label: str = "", force: bool = False):
        t = time.time()
        if not force and t - self._last_progress < 1.0 and done != total:
            return
        self._last_progress = t
        pct = (100.0 * done / total) if total else 100.0
        sys.stdout.write(f"\r  {label} {done:,}/{total:,} ({pct:.0f}%)   ")
        if done >= total:
            sys.stdout.write("\n")
        sys.stdout.flush()

    def ask(self, prompt: str, default: str = "") -> str:
        if not self.interactive:
            return default
        suffix = f" [{default}]" if default else ""
        try:
            ans = input(f"{prompt}{suffix}: ").strip()
        except EOFError:
            ans = ""
        self._log(f"Q: {prompt} -> {ans or default}")
        return ans or default

    def choose(self, prompt: str, options, default=None):
        """options: list of (key, label). Returns the chosen key."""
        if not self.interactive:
            if default is None:
                raise SystemExit(f"A decision is needed: {prompt}. Run the guided tool, or pass the option.")
            return default
        print(prompt)
        for i, (_, label) in enumerate(options, 1):
            mark = "  (default)" if options[i - 1][0] == default else ""
            print(f"  {i}) {label}{mark}")
        while True:
            try:
                ans = input("Choice: ").strip()
            except EOFError:
                ans = ""
            if not ans and default is not None:
                self._log(f"Q: {prompt} -> {default}")
                return default
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                key = options[int(ans) - 1][0]
                self._log(f"Q: {prompt} -> {key}")
                return key
            for key, _ in options:
                if ans.lower() == str(key).lower():
                    return key
            print(f"  Type a number from 1 to {len(options)}.")

    def confirm(self, prompt: str, apply_flag: bool = False) -> bool:
        if not self.interactive:
            return apply_flag or self.assume_yes
        while True:
            try:
                ans = input(f"{prompt} (y/n): ").strip().lower()
            except EOFError:
                ans = "n"
            if ans in ("y", "yes"):
                self._log(f"Q: {prompt} -> yes")
                return True
            if ans in ("n", "no"):
                self._log(f"Q: {prompt} -> no")
                return False


# ----------------------------------------------------------------------------
# exiftool, kept running for speed (-stay_open)
# ----------------------------------------------------------------------------

class ExifTool:
    COMMON = ["-charset", "filename=utf8", "-charset", "utf8", "-api", "largefilesupport=1"]

    def __init__(self, exe: str = "exiftool"):
        cmd = [exe]
        if os.path.isfile(exe) and not os.access(exe, os.X_OK) or exe.endswith(".pl"):
            cmd = ["perl", exe]
        self.cmd = cmd
        try:
            self.p = subprocess.Popen(cmd + ["-stay_open", "True", "-@", "-"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except FileNotFoundError:
            raise SystemExit(
                f"exiftool was not found ({exe}). Install it (macOS: brew install exiftool; "
                "Windows: exiftool.exe from exiftool.org) or pass --exiftool PATH.")
        self.n = 0
        self.lock = threading.Lock()

    def _read_until(self, stream, token: bytes) -> bytes:
        buf = bytearray()
        fd = stream.fileno()
        while not buf.endswith(token):
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RuntimeError("exiftool stopped unexpectedly")
            buf.extend(chunk)
        return bytes(buf[: -len(token)])

    def run(self, args):
        with self.lock:
            self.n += 1
            n = self.n
            lines = self.COMMON + [str(a) for a in args] + ["-echo4", f"{{ready{n}}}", f"-execute{n}"]
            for a in lines:
                if "\n" in a or "\r" in a:
                    raise ValueError("exiftool arguments cannot contain line breaks")
            self.p.stdin.write(("\n".join(lines) + "\n").encode("utf-8"))
            self.p.stdin.flush()
            out = self._read_until(self.p.stdout, f"{{ready{n}}}\n".encode())
            err = self._read_until(self.p.stderr, f"{{ready{n}}}\n".encode())
            return out, err.decode("utf-8", "replace")

    def read_json(self, paths, tags=None, extra=None):
        args = ["-j", "-n", "-G1", "-a"] + (extra or [])
        if tags:
            args += [f"-{t}" for t in tags]
        args += [str(p) for p in paths]
        out, err = self.run(args)
        try:
            data = json.loads(out.decode("utf-8", "replace") or "[]")
        except json.JSONDecodeError:
            data = []
        return data, err

    def version(self) -> str:
        out, _ = self.run(["-ver"])
        return out.decode().strip()

    def close(self):
        try:
            self.p.stdin.write(b"-stay_open\nFalse\n")
            self.p.stdin.flush()
            self.p.wait(timeout=10)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass


class ExifPool:
    """One exiftool process per worker thread."""

    def __init__(self, exe: str):
        self.exe = exe
        self.local = threading.local()
        self.all = []
        self.lock = threading.Lock()

    def get(self) -> ExifTool:
        et = getattr(self.local, "et", None)
        if et is None:
            et = ExifTool(self.exe)
            self.local.et = et
            with self.lock:
                self.all.append(et)
        return et

    def close(self):
        for et in self.all:
            et.close()


def check_exiftool(exe: str) -> str:
    et = ExifTool(exe)
    try:
        v = et.version()
    finally:
        et.close()
    try:
        if float(v) < 12.60:
            raise SystemExit(f"exiftool {v} is too old; version 12.60 or later is needed.")
    except ValueError:
        pass
    return v


# ----------------------------------------------------------------------------
# Reading metadata
# ----------------------------------------------------------------------------

def tag(d: dict, *names):
    """First non-empty value among group-qualified tag names, e.g. 'ExifIFD:DateTimeOriginal'."""
    for n in names:
        v = d.get(n)
        if v not in (None, "", []):
            return v
    return None


def file_date(d: dict, kind: str):
    """Date taken from the file's own metadata.

    Returns (naive local datetime, offset timedelta or None, tag name, is_utc).
    """
    if kind == "video":
        v = tag(d, "Keys:CreationDate", "UserData:DateTimeOriginal", "ItemList:CreationDate")
        if v:
            x, off = parse_exif_date(v)
            if x:
                return x, off, "Keys:CreationDate", False
        v = tag(d, "QuickTime:CreateDate", "Track1:MediaCreateDate", "Track1:TrackCreateDate")
        if v:
            x, off = parse_exif_date(v)
            if x:
                return x, dt.timedelta(0), "QuickTime:CreateDate", True
        return None, None, None, False
    for name, off_name in (("ExifIFD:DateTimeOriginal", "ExifIFD:OffsetTimeOriginal"),
                           ("XMP-exif:DateTimeOriginal", None),
                           ("XMP-photoshop:DateCreated", None),
                           ("ExifIFD:CreateDate", "ExifIFD:OffsetTimeDigitized"),
                           ("XMP-xmp:CreateDate", None),
                           ("PNG:CreationTime", None)):
        v = d.get(name)
        if v:
            x, off = parse_exif_date(v)
            if x:
                if off is None and off_name and d.get(off_name):
                    off = parse_offset(str(d.get(off_name)))
                return x, off, name, False
    return None, None, None, False


def file_gps(d: dict):
    lat = tag(d, "Composite:GPSLatitude")
    lon = tag(d, "Composite:GPSLongitude")
    alt = tag(d, "Composite:GPSAltitude")
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None, None, None
    if lat == 0 and lon == 0:
        return None, None, None
    try:
        alt = float(alt) if alt is not None else None
    except (TypeError, ValueError):
        alt = None
    return lat, lon, alt


def motion_tail_length(d: dict):
    """Length of the video stored after the picture in a motion photo, or None."""
    sem = d.get("XMP-GContainer:DirectoryItemSemantic") or d.get("XMP-GContainer:ContainerDirectory")
    lengths = d.get("XMP-GContainer:DirectoryItemLength")
    if isinstance(sem, list) and isinstance(lengths, list) and len(sem) == len(lengths):
        total = 0
        for s, ln in zip(sem, lengths):
            if s != "Primary":
                try:
                    total += int(ln)
                except (TypeError, ValueError):
                    pass
        if total > 0:
            return total
    for key in ("XMP-GCamera:MicroVideoOffset",):
        v = d.get(key)
        try:
            if v and int(v) > 0:
                return int(v)
        except (TypeError, ValueError):
            pass
    return None


# ----------------------------------------------------------------------------
# Argument parsing shared by every step script
# ----------------------------------------------------------------------------

def base_parser(description: str, library_required: bool = True) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--library", required=library_required, help="The Takeout library folder.")
    p.add_argument("--work", help="Work folder (default: <library>.work beside the library).")
    p.add_argument("--apply", action="store_true", help="Make the changes. Without it, only preview.")
    p.add_argument("--exiftool", help="Path to exiftool.")
    p.add_argument("--tz", help="Time zone for files without one, e.g. America/Toronto.")
    p.add_argument("--jobs", type=int, help="Files processed in parallel.")
    p.add_argument("--limit", type=int, help="Process only the first N files.")
    p.add_argument("--verbose", action="store_true", help="Print every file.")
    p.add_argument("--interactive", action="store_true", help="Ask questions instead of failing when a decision is missing.")
    return p


def default_work(library: Path) -> Path:
    library = Path(library).resolve()
    return library.parent / (library.name + ".work")


def make_ctx(args, step: str, overrides: dict) -> Ctx:
    library = Path(clean_dropped_path(args.library))
    if not library.is_dir():
        raise SystemExit(f"Library folder not found: {library}")
    work = Path(clean_dropped_path(args.work)) if getattr(args, "work", None) else default_work(library)
    ui = UI(interactive=getattr(args, "interactive", False), verbose=getattr(args, "verbose", False))
    ov = {"tz": getattr(args, "tz", None), "jobs": getattr(args, "jobs", None),
          "exiftool": getattr(args, "exiftool", None)}
    ov.update(overrides)
    if ov.get("tz"):
        get_zone(ov["tz"])
    return Ctx(library, work, ui, ov, step)


def run_main(fn):
    """Run a step's main() with friendly handling of Ctrl+C."""
    try:
        fn()
    except KeyboardInterrupt:
        print("\nStopped. Progress so far is saved; run the same command again to continue.")
        sys.exit(130)
