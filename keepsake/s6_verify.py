"""Step 6: verify the organized library is complete and correct before anything is deleted."""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import os
import random

from .common import (base_parser, make_ctx, run_main, ExifPool, check_exiftool, sha256_file, sha256_tail, fold,
                     motion_tail_length, file_gps, is_junk, is_json, now_stamp, PENDING_DIR, META_DIR)
from .s2_albums import kept_albums
from .s5_organize import month_folder

STEP = "6-verify"
TAGS = ["ImageDataHash", "ExifIFD:DateTimeOriginal", "QuickTime:CreateDate", "Composite:GPSLatitude",
        "Composite:GPSLongitude", "XMP-dc:Description", "XMP-iptcExt:PersonInImage", "XMP-xmp:Rating", "XMP-dc:Subject",
        "XMP-GContainer:DirectoryItemSemantic", "XMP-GContainer:DirectoryItemLength", "XMP-GCamera:MicroVideoOffset"]


def as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def check_written(d, writes):
    bad = []
    w = {t: v for t, v in writes if not t.endswith("+")}
    adds = [(t[:-1], v) for t, v in writes if t.endswith("+")]
    for t in ("ExifIFD:DateTimeOriginal", "QuickTime:CreateDate", "XMP-dc:Description"):
        if t in w and str(d.get(t, "")).strip() != str(w[t]).strip():
            bad.append(f"{t} is {d.get(t)!r}, expected {w[t]!r}")
    if "XMP-xmp:Rating" in w and str(d.get("XMP-xmp:Rating")) != str(w["XMP-xmp:Rating"]):
        bad.append("rating missing")
    if "GPS:GPSLatitude" in w or "Keys:GPSCoordinates" in w:
        lat, lon, _ = file_gps(d)
        if "GPS:GPSLatitude" in w:
            elat = float(w["GPS:GPSLatitude"]) * (1 if w.get("GPS:GPSLatitudeRef") == "N" else -1)
        else:
            elat = float(w["Keys:GPSCoordinates"].split(",")[0])
        if lat is None or abs(lat - elat) > 1e-5:
            bad.append(f"GPS latitude is {lat}, expected {elat}")
    for t, v in adds:
        if v not in {str(x) for x in as_list(d.get(t))}:
            bad.append(f"{t} lacks {v!r}")
    return bad


def run(ctx, quick=False, sample=None):
    ui = ctx.ui
    ui.heading("Step 6: Verify")
    ctx.require("5-organize", "Step 5 (organize)")
    dest = ctx.dest
    db = ctx.db
    kept = kept_albums(ctx)
    special = {fold(s) for s in ctx.special}
    groups = [dict(r) for r in db.execute("""SELECT g.*, m.date_local FROM groups g
                                             JOIN media m ON m.relpath = g.keeper_relpath""")]
    problems = []
    full_set = set(range(len(groups)))
    if sample and not quick:
        full_set = set(random.sample(range(len(groups)), min(sample, len(groups))))
    mode = "quick" if quick else (f"sample of {sample}" if sample else "full")
    ui.say(f"Checking {len(groups):,} files ({mode}) in {dest}")

    # 1. Completeness and placement ---------------------------------------------------
    for i, g in enumerate(groups):
        rel = g["dest_relpath"]
        g["_full"] = i in full_set
        if not g["moved"] or not rel:
            problems.append(("Completeness", g["keeper_relpath"], "not moved into the organized library"))
            continue
        p = ctx.destpath(rel)
        if not p.exists():
            problems.append(("Completeness", rel, "missing from the organized library"))
            g["_missing"] = True
            continue
        parts = rel.split("/")
        albums = {kept[a] for a in json.loads(g["albums"] or "[]") if a in kept}
        if g["special"]:
            if fold(parts[0]) not in special:
                problems.append(("Placement", rel, f"should be in {g['special']}/"))
        else:
            month = month_folder(ctx, g["date_local"])
            if parts[0] != month:
                problems.append(("Placement", rel, f"should be in {month}/"))
            if albums and (len(parts) < 3 or parts[1] not in albums):
                problems.append(("Placement", rel, f"should be in an album folder: {', '.join(sorted(albums))}"))
            if not albums and len(parts) != 2:
                problems.append(("Placement", rel, "should be directly in its month folder"))
        if g["embed_status"] not in ("done",) and g["sha256"] and not g["_full"]:
            if p.stat().st_size != g["size"]:
                problems.append(("Picture data", rel, "size differs from the original"))

    # 2. Picture data, metadata, motion photos ----------------------------------------------
    exe = ctx.get("exiftool")
    check_exiftool(exe)
    pool = ExifPool(exe)
    to_read = [g for g in groups if not g.get("_missing") and g["moved"] and g["dest_relpath"] and
               (g["_full"] or (quick and g["embed_status"] == "done"))]

    def check(g):
        out = []
        p = ctx.destpath(g["dest_relpath"])
        if g["embed_status"] != "done":
            if not quick and g["sha256"] and sha256_file(p) != g["sha256"]:
                out.append(("Picture data", g["dest_relpath"], "file differs from the original"))
            return out
        et = pool.get()
        extra = ["-api", "ImageHashType=SHA256"]
        data, err = et.read_json([p], TAGS, extra=extra if not quick else [])
        if not data:
            return [("Metadata", g["dest_relpath"], f"could not read: {err.strip()[:120]}")]
        d = data[0]
        if not quick and g["hash_after"]:
            h = d.get("File:ImageDataHash") or d.get("ImageDataHash")
            if h != g["hash_after"]:
                out.append(("Picture data", g["dest_relpath"], "picture or video data changed since Step 4"))
        try:
            info = json.loads(g["embed_info"] or "{}")
        except json.JSONDecodeError:
            info = {}
        for b in check_written(d, info.get("written") or []):
            out.append(("Metadata", g["dest_relpath"], b))
        if g["trailer_hash"] and not quick:
            ln = motion_tail_length(d)
            if not ln or sha256_tail(p, ln) != g["trailer_hash"]:
                out.append(("Special content", g["dest_relpath"], "motion photo video missing or changed"))
        return out

    n = 0
    with cf.ThreadPoolExecutor(max(1, int(ctx.get("jobs") or 4))) as ex:
        for res in ex.map(check, to_read):
            problems.extend(res)
            n += 1
            ui.progress(n, len(to_read), "checked")
    pool.close()

    # 3. Album copies, set-aside duplicates, pairs, leftovers ---------------------------------
    by_grp = {g["grp"]: g for g in groups}
    for r in db.execute("SELECT * FROM placements"):
        if r["kind"] == "copy":
            g = by_grp.get(r["grp"])
            p = ctx.destpath(r["dest_relpath"])
            if not p.exists():
                problems.append(("Album copies", r["dest_relpath"], "copy missing"))
            elif g and g.get("dest_relpath") and not quick and sha256_file(p) != sha256_file(ctx.destpath(g["dest_relpath"])):
                problems.append(("Album copies", r["dest_relpath"], "copy differs from the file in the first album"))
    for r in db.execute("SELECT s.*, g.sha256, g.size FROM setaside s JOIN groups g ON g.grp = s.grp"):
        p = ctx.destpath(r["dest_relpath"])
        if not p.exists():
            problems.append(("Duplicates", r["dest_relpath"], "set-aside copy missing"))
        elif quick and p.stat().st_size != r["size"]:
            problems.append(("Duplicates", r["dest_relpath"], "set-aside copy is not identical"))
        elif not quick and r["sha256"] and sha256_file(p) != r["sha256"]:
            problems.append(("Duplicates", r["dest_relpath"], "set-aside copy is not identical to the original"))
    folder_of = {}
    for r in db.execute("SELECT m.relpath, g.dest_relpath FROM media m JOIN groups g ON g.grp = m.grp"):
        if r["dest_relpath"]:
            folder_of[r["relpath"]] = r["dest_relpath"].rsplit("/", 1)[0]
    for r in db.execute("SELECT relpath, primary_relpath, match_rule FROM media WHERE primary_relpath IS NOT NULL"):
        if r["match_rule"] == "live photo or motion half":
            a, b = folder_of.get(r["relpath"]), folder_of.get(r["primary_relpath"])
            if a and b and a != b:
                problems.append(("Pairs", r["relpath"], f"not beside its partner ({b})"))
    left = []
    for root, dirs, files in os.walk(ctx.library):
        dirs[:] = [d for d in dirs if not d.endswith(".work")]
        for f in files:
            if not is_junk(f) and not is_json(f) and not f.endswith("_original"):
                rel = os.path.relpath(os.path.join(root, f), ctx.library).replace(os.sep, "/")
                left.append(rel)
    known = {r[0] for r in db.execute("SELECT relpath FROM media")}
    for rel in left:
        if rel in known:
            problems.append(("Completeness", rel, "still in the library, not moved"))

    # Report -------------------------------------------------------------------------------
    passed = not problems
    lines = ["# Verification report", "", f"Checked: {now_stamp()}, {mode}", f"Library: `{ctx.library}`",
             f"Organized library: `{dest}`", "", f"Files: {len(groups):,} unique; read in depth: {len(to_read):,}", ""]
    others = [rel for rel in left if rel not in known]
    if others:
        lines += [f"Other files left in the library (not photos or videos from the inventory): {len(others)}", ""] + \
                 [f"- {o}" for o in others[:200]] + [""]
    if problems:
        lines += [f"## Problems ({len(problems)})", "", "| Check | File | Problem |", "| --- | --- | --- |"]
        lines += [f"| {c} | {f} | {m} |" for c, f, m in problems[:5000]]
        lines += ["", "Fix: run the step named by the check again (Completeness and Placement: Step 5; "
                      "Metadata and Picture data: Step 4 with --retry-failed), then verify again."]
    lines += ["", "**PASSED**" if passed else "**FAILED**"]
    out = ctx.work / "verify_report.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ui.say("")
    ui.say(("PASSED" if passed else f"FAILED: {len(problems)} problems") + f" ({mode} check)")
    for c, f, m in problems[:10]:
        ui.say(f"  {c}: {f}: {m}")
    ui.say(f"Report: {out}")
    ctx.set("verify", {"result": "passed" if passed else "failed", "mode": mode, "at": now_stamp()})
    ctx.mark(STEP, "done" if passed else "failed", f"{'PASSED' if passed else 'FAILED'} ({mode}), {len(problems)} problems")
    return passed


def main():
    p = base_parser("Step 6: verify the organized library.")
    p.add_argument("--dest", help="The organized library (default: from Step 5).")
    p.add_argument("--quick", action="store_true", help="Check paths, sizes and metadata only.")
    p.add_argument("--sample", type=int, help="Check N random files fully, the rest quickly.")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {"dest": a.dest})
    try:
        ok = run(ctx, a.quick, a.sample)
    finally:
        ctx.close()
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    run_main(main)
