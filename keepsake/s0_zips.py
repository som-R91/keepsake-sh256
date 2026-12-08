"""Step 0: check the merged library against the original Takeout zip files."""
from __future__ import annotations

import collections
import glob
import os
import zipfile
import zlib
from pathlib import Path

from .common import base_parser, make_ctx, run_main, nfc, fold, is_junk, human_size, clean_dropped_path

STEP = "0-zips"


def crc32_file(path) -> int:
    crc = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            crc = zlib.crc32(b, crc)
    return crc & 0xFFFFFFFF


def detect_prefix(names, library_name: str) -> str:
    """Find the folder inside the zip that corresponds to the library, e.g. 'Takeout/Google Photos/'."""
    counts = collections.Counter()
    for n in names:
        parts = n.split("/")
        if len(parts) >= 3:
            counts["/".join(parts[:2]) + "/"] += 1
    for pre, _ in counts.most_common():
        if fold(pre.split("/")[1]) == fold(library_name):
            return pre
    return counts.most_common(1)[0][0] if counts else ""


def index_library(library: Path):
    """Map folded relative path -> (actual relative path, size)."""
    idx = {}
    for root, dirs, files in os.walk(library):
        dirs[:] = [d for d in dirs if not d.endswith(".work")]
        for f in files:
            full = Path(root) / f
            rel = nfc(full.relative_to(library).as_posix())
            idx[fold(rel)] = (rel, full.stat().st_size)
    return idx


def run(ctx, zips, prefix=None, crc=False, restore=False, apply=False):
    ui = ctx.ui
    ui.heading("Step 0: Check the library against the Takeout zips")
    if not zips:
        ui.say("No zip files given; skipping.")
        return None
    ui.say("Indexing the library ...")
    idx = index_library(ctx.library)
    ui.say(f"  {len(idx):,} files in the library.")
    seen = set()
    report = {"matched": [], "missing": [], "different": [], "case_clash": []}
    total_restore = 0
    for zp in zips:
        zp = Path(zp)
        ui.say(f"Reading {zp.name} ...")
        try:
            z = zipfile.ZipFile(zp)
        except zipfile.BadZipFile as e:
            ui.warn(f"{zp.name} is not a readable zip ({e}). Download it again.")
            report["different"].append((zp.name, "(whole zip unreadable)", ""))
            continue
        infos = [i for i in z.infolist() if not i.is_dir()]
        pre = prefix if prefix is not None else detect_prefix([i.filename for i in infos], ctx.library.name)
        if pre and not pre.endswith("/"):
            pre += "/"
        ui.say(f"  {len(infos):,} files; folder inside the zip: {pre or '(top level)'}")
        within = collections.Counter()
        checked = 0
        for i in infos:
            name = nfc(i.filename)
            if pre and not name.startswith(pre):
                continue
            rel = name[len(pre):]
            if not rel or is_junk(Path(rel).name):
                continue
            k = fold(rel)
            within[k] += 1
            if within[k] == 2:
                report["case_clash"].append((zp.name, rel))
            seen.add(k)
            hit = idx.get(k)
            checked += 1
            if crc and hit:
                ui.progress(checked, len(infos), "checksums")
            if not hit:
                report["missing"].append((zp.name, rel, i.file_size))
                if restore and apply:
                    _extract(z, i, ctx.library / rel)
                    total_restore += 1
                continue
            actual, size = hit
            same = size == i.file_size
            if same and crc:
                same = crc32_file(ctx.library / actual) == i.CRC
            if same:
                report["matched"].append(rel)
            else:
                report["different"].append((zp.name, rel, actual))
                if restore and apply:
                    p = ctx.library / actual
                    alt = p.with_name(p.stem + " (from zip)" + p.suffix)
                    _extract(z, i, alt)
                    total_restore += 1
        if crc:
            ui.progress(checked, checked, "checksums", force=True)
        z.close()

    extra = [rel for k, (rel, _) in idx.items() if k not in seen and not is_junk(Path(rel).name)]
    lines = ["# Zip check report", "",
             f"Library: `{ctx.library}`", f"Zips: {', '.join(Path(z).name for z in zips)}",
             f"Compared: names and sizes{' and checksums' if crc else ''}", "",
             f"- Matched: {len(report['matched']):,}",
             f"- Missing from the library: {len(report['missing']):,}",
             f"- Different from the zip: {len(report['different']):,}",
             f"- Names that clash on exFAT inside a zip: {len(report['case_clash']):,}",
             f"- Extra (in the library, in none of these zips): {len(extra):,}", ""]
    if report["missing"]:
        lines += ["## Missing", ""] + [f"- {r} ({z}, {human_size(s)})" for z, r, s in report["missing"]] + [""]
    if report["different"]:
        lines += ["## Different", ""] + [f"- {r} ({z})" for z, r, _ in report["different"]] + [""]
    if report["case_clash"]:
        lines += ["## Case clashes", ""] + [f"- {r} ({z})" for z, r in report["case_clash"]] + [""]
    if extra:
        lines += ["## Extra", ""] + [f"- {r}" for r in sorted(extra)[:2000]] + [""]
    out = ctx.work / "zip_check_report.md"
    out.write_text("\n".join(lines), encoding="utf-8")

    ok = not report["missing"] and not report["different"]
    ui.say("")
    ui.say(f"Matched {len(report['matched']):,}; missing {len(report['missing']):,}; "
           f"different {len(report['different']):,}; extra {len(extra):,}.")
    if total_restore:
        ui.say(f"Restored {total_restore:,} files from the zips.")
    elif (report["missing"] or report["different"]) and restore and not apply:
        ui.say("Preview only: add --apply to restore these files from the zips.")
    ui.say(f"Report: {out}")
    summary = f"{len(report['matched'])} matched, {len(report['missing'])} missing, {len(report['different'])} different"
    ctx.mark(STEP, "done" if ok or total_restore else "problems", summary)
    return ok


def _extract(z, info, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".partial")
    with z.open(info) as src, open(tmp, "wb") as dst:
        while True:
            b = src.read(4 * 1024 * 1024)
            if not b:
                break
            dst.write(b)
    os.replace(tmp, target)


def expand_zips(patterns):
    out = []
    for p in patterns:
        p = clean_dropped_path(p)
        hits = sorted(glob.glob(os.path.expanduser(p)))
        out.extend(hits if hits else [p])
    return [z for z in out if os.path.isfile(z)]


def main():
    p = base_parser("Step 0: check the library against the Takeout zip files.")
    p.add_argument("--zips", nargs="+", required=True, help="Takeout zip files; wildcards work.")
    p.add_argument("--prefix", help="Folder inside the zip that matches the library (auto-detected).")
    p.add_argument("--crc", action="store_true", help="Also checksum every file (slow).")
    p.add_argument("--restore", action="store_true", help="Extract missing or different files (needs --apply).")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {})
    try:
        ok = run(ctx, expand_zips(a.zips), a.prefix, a.crc, a.restore, a.apply)
    finally:
        ctx.close()
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    run_main(main)
