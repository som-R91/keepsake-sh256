"""Step 4: write the JSON metadata into the files with exiftool, and check every file afterwards."""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import fnmatch
import json
import os
import tempfile
from pathlib import Path

from .common import (base_parser, make_ctx, run_main, ExifPool, check_exiftool, WRITABLE_PHOTO, WRITABLE_VIDEO,
                     motion_tail_length, sha256_tail, fmt_offset, parse_offset, exif_str, file_gps, human_size)
from .s2_albums import kept_albums
from .s3_conflicts import decisions

STEP = "4-embed"
IGNORE_GROUPS = {"File", "System", "ExifTool", "Composite", "SourceFile"}
# Structural values that legitimately move when metadata grows (offsets, handler lists).
IGNORE_TAGS = {"XMP-x:XMPToolkit", "ImageDataHash", "File:ImageDataHash", "SourceFile",
               "QuickTime:MediaDataOffset", "QuickTime:HandlerType", "QuickTime:HandlerVendorID",
               "QuickTime:HandlerDescription"}
READ_EXTRA = ["-api", "ImageHashType=SHA256", "-all", "-ImageDataHash"]


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def json_date(m, tz, file_off=None):
    ji = dt.datetime.fromtimestamp(m["json_ts"], dt.timezone.utc)
    off = parse_offset(file_off) if file_off else None
    local = ji.astimezone(dt.timezone(off)) if off is not None else ji.astimezone(tz)
    return exif_str(local.replace(tzinfo=None)), fmt_offset(local.utcoffset()), exif_str(ji.replace(tzinfo=None))


def plan_writes(m, before, ctx, dec, album_names, tz):
    """Return (writes: list of (tag, value), expect: dict field -> value) for one file."""
    kind = "video" if m["ext"] in WRITABLE_VIDEO else "photo"
    policy = ctx.get("policy")
    writes, expect = [], {}
    has_json = m["json_ts"] is not None or m["json_lat"] is not None or m["json_desc"] or m["json_people"] or m["json_fav"]

    # Date -------------------------------------------------------------------------
    d_dec = dec.get((m["relpath"], "date"))
    want_date = m["json_ts"] and (d_dec == "json" or (d_dec is None and (policy == "json" or not m["file_dt"])))
    if want_date and d_dec != "skip" and d_dec != "file":
        local, off, utc = json_date(m, tz, m["file_off"] if m["file_dt"] else None)
        if kind == "photo":
            writes += [("ExifIFD:DateTimeOriginal", local), ("ExifIFD:OffsetTimeOriginal", off)]
            if not before.get("ExifIFD:CreateDate") or policy == "json" or d_dec == "json":
                writes += [("ExifIFD:CreateDate", local), ("ExifIFD:OffsetTimeDigitized", off)]
            if m["ext"] in (".png", ".webp", ".gif"):
                writes.append(("XMP-photoshop:DateCreated", f"{local}{off}"))
            expect["ExifIFD:DateTimeOriginal"] = local
        else:
            writes += [("QuickTime:CreateDate", utc), ("Keys:CreationDate", f"{local}{off}")]
            expect["QuickTime:CreateDate"] = utc

    # Location ------------------------------------------------------------------------
    g_dec = dec.get((m["relpath"], "location"))
    lat, lon, alt = m["json_lat"], m["json_lon"], m["json_alt"]
    if lat is None and m["json_lat_exif"] is not None:
        lat, lon = m["json_lat_exif"], m["json_lon_exif"]
    fl, _, _ = file_gps(before)
    want_gps = lat is not None and (g_dec == "json" or (g_dec is None and (policy == "json" or fl is None)))
    if want_gps and g_dec not in ("skip", "file"):
        if kind == "photo":
            writes += [("GPS:GPSLatitude", f"{abs(lat):.7f}"), ("GPS:GPSLatitudeRef", "N" if lat >= 0 else "S"),
                       ("GPS:GPSLongitude", f"{abs(lon):.7f}"), ("GPS:GPSLongitudeRef", "E" if lon >= 0 else "W")]
            if alt is not None:
                writes += [("GPS:GPSAltitude", f"{abs(alt):.2f}"), ("GPS:GPSAltitudeRef#", "0" if alt >= 0 else "1")]
        else:
            coords = f"{lat:.7f}, {lon:.7f}" + (f", {alt:.2f}" if alt is not None else "")
            writes += [("Keys:GPSCoordinates", coords), ("UserData:GPSCoordinates", coords)]
        expect["gps"] = (lat, lon)

    # Description ----------------------------------------------------------------------
    desc = m["json_desc"]
    if desc:
        existing = before.get("IFD0:ImageDescription") or before.get("XMP-dc:Description") or \
            before.get("Keys:Description") or before.get("ItemList:Description") or before.get("UserData:Description")
        if policy == "json" or not existing or str(existing).strip() == "":
            if kind == "photo":
                writes += [("IFD0:ImageDescription", desc), ("XMP-dc:Description", desc)]
                expect["XMP-dc:Description"] = desc
            else:
                writes += [("Keys:Description", desc), ("XMP-dc:Description", desc)]
                expect["XMP-dc:Description"] = desc

    # People ------------------------------------------------------------------------
    if ctx.get("people") and m["json_people"] and kind == "photo":
        have = {str(x) for x in as_list(before.get("XMP-iptcExt:PersonInImage"))}
        new = [p for p in json.loads(m["json_people"]) if p not in have]
        for p in new:
            writes.append(("XMP-iptcExt:PersonInImage+", p))
        if new:
            expect["people"] = new

    # Favourite ------------------------------------------------------------------------
    rating = int(ctx.get("favorites_rating") or 0)
    if rating and m["json_fav"] and not before.get("XMP-xmp:Rating") and not before.get("IFD0:Rating"):
        writes.append(("XMP-xmp:Rating", str(rating)))
        expect["XMP-xmp:Rating"] = rating

    # Album keywords --------------------------------------------------------------------
    if ctx.get("album_keywords") and album_names:
        have = {str(x) for x in as_list(before.get("XMP-dc:Subject"))}
        new = [a for a in album_names if a not in have]
        for a in new:
            writes.append(("XMP-dc:Subject+", a))
        if new:
            expect["keywords"] = new
    return writes, expect, has_json


def diff_tags(before: dict, after: dict, written: set):
    problems = []
    for k, v in before.items():
        grp = k.split(":", 1)[0] if ":" in k else k
        if grp in IGNORE_GROUPS or k in IGNORE_TAGS or k in written:
            continue
        if k not in after:
            problems.append(f"{k} disappeared")
        elif after[k] != v:
            problems.append(f"{k} changed")
    return problems


def check_expect(after: dict, expect: dict):
    bad = []
    for k, v in expect.items():
        if k == "gps":
            lat, lon, _ = file_gps(after)
            if lat is None or abs(lat - v[0]) > 1e-5 or abs(lon - v[1]) > 1e-5:
                bad.append(f"GPS reads back as {lat}, {lon}")
        elif k == "people":
            have = {str(x) for x in as_list(after.get("XMP-iptcExt:PersonInImage"))}
            if not set(v) <= have:
                bad.append("people not written")
        elif k == "keywords":
            have = {str(x) for x in as_list(after.get("XMP-dc:Subject"))}
            if not set(v) <= have:
                bad.append("album keywords not written")
        else:
            got = after.get(k)
            if str(got).strip() != str(v).strip():
                bad.append(f"{k} reads back as {got!r}")
    return bad


def process(ctx, pool, m, dec, album_names, tz, keep_backups):
    path = ctx.abspath(m["relpath"])
    backup = Path(str(path) + "_original")
    et = pool.get()
    if backup.exists():   # left by an interrupted run: it is the untouched original
        os.replace(backup, path)
    data, err = et.read_json([path], extra=READ_EXTRA)
    if not data:
        return {"status": "failed", "info": f"could not read: {err.strip()[:200]}"}
    before = data[0]
    tail_len = motion_tail_length(before)
    tail_before = sha256_tail(path, tail_len) if tail_len else None
    writes, expect, has_json = plan_writes(m, before, ctx, dec, album_names, tz)
    hb = before.get("File:ImageDataHash") or before.get("ImageDataHash")
    if not writes:
        return {"status": "nothing", "info": "" if has_json else "no JSON values", "hash_before": hb, "hash_after": hb,
                "trailer": tail_before}
    args, tmpfiles = ["-P"], []
    for t, v in writes:
        if "\n" in v or "\r" in v:
            fd, tmp = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(v)
            tmpfiles.append(tmp)
            args.append(f"-{t.rstrip('+')}<={tmp}")
        elif t.endswith("+"):
            args.append(f"-{t[:-1]}+={v}")
        else:
            args.append(f"-{t}={v}")
    out, err = et.run(args + [str(path)])
    for t in tmpfiles:
        try:
            os.remove(t)
        except OSError:
            pass
    text = out.decode("utf-8", "replace")
    if "1 image files updated" not in text:
        if backup.exists():
            os.replace(backup, path)
        return {"status": "failed", "info": f"exiftool did not write: {(err or text).strip()[:300]}", "hash_before": hb}
    data2, err2 = et.read_json([path], extra=READ_EXTRA)
    problems = []
    if not data2:
        problems.append("could not read the file after writing")
        after = {}
    else:
        after = data2[0]
        ha = after.get("File:ImageDataHash") or after.get("ImageDataHash")
        if hb and ha != hb:
            problems.append("picture or video data changed")
        if tail_before:
            tl2 = motion_tail_length(after) or tail_len
            if sha256_tail(path, tl2) != tail_before:
                problems.append("motion photo video changed")
        written = {t.rstrip("+#") for t, _ in writes}
        problems += diff_tags(before, after, written)
        problems += check_expect(after, expect)
    if problems:
        if backup.exists():
            os.replace(backup, path)
        return {"status": "failed", "info": "; ".join(problems[:6]) + " (original restored)", "hash_before": hb}
    if not keep_backups and backup.exists():
        try:
            os.remove(backup)
        except OSError as e:
            return {"status": "done", "info": f"backup not removed: {e}", "hash_before": hb, "hash_after": hb,
                    "trailer": tail_before, "written": writes}
    return {"status": "done", "info": "", "hash_before": hb, "hash_after": after.get("File:ImageDataHash") or hb,
            "trailer": tail_before, "written": writes}


def run(ctx, apply=False, limit=None, only=None, retry_failed=False):
    ui = ctx.ui
    ui.heading("Step 4: Write metadata into the files")
    for s, label in (("1-inventory", "Step 1 (inventory)"), ("2-albums", "Step 2 (albums)")):
        ctx.require(s, label)
    st3 = ctx.status("3-conflicts")
    if not st3 or st3["status"] != "done":
        raise SystemExit("Step 3 (conflicts) has undecided rows. Decide them first.")
    exe = ctx.get("exiftool")
    check_exiftool(exe)
    tz = ctx.tz
    dec = decisions(ctx)
    kept = kept_albums(ctx)
    rows = ctx.db.execute("""SELECT m.*, g.grp AS g, g.albums AS galbums, g.embed_status FROM groups g
                             JOIN media m ON m.relpath = g.keeper_relpath ORDER BY m.relpath""").fetchall()
    todo = []
    for r in rows:
        if retry_failed:
            if r["embed_status"] != "failed":
                continue
        elif r["embed_status"] in ("done", "nothing", "not writable"):
            continue
        if only and not fnmatch.fnmatch(r["relpath"], only):
            continue
        todo.append(r)
    if limit:
        todo = todo[:limit]
    writable = [r for r in todo if r["ext"] in WRITABLE_PHOTO | WRITABLE_VIDEO]
    not_writable = [r for r in todo if r not in writable]
    ui.say(f"{len(rows):,} unique files; {len(todo):,} still to process "
           f"({len(writable):,} writable, {len(not_writable):,} formats exiftool cannot write safely).")
    ui.say(f"Policy: {ctx.get('policy')} (fill = only add missing values, plus your Step 3 decisions).")
    if not todo:
        ctx.mark(STEP, "done", summarize(ctx))
        ui.say("Nothing left to do.")
        return
    if not apply:
        if not ui.confirm(f"Write metadata to {len(writable):,} files now?"):
            ui.say("Preview only: nothing was written. Run with --apply to write.")
            return
    keep_backups = bool(ctx.get("keep_backups"))
    pool = ExifPool(exe)
    db = ctx.db
    for r in not_writable:
        db.execute("UPDATE groups SET embed_status='not writable', embed_info=? WHERE grp=?",
                   (f"{r['ext']} files are not written; JSON kept in _takeout-metadata", r["g"]))
    db.commit()
    counts = {"done": 0, "nothing": 0, "failed": 0}

    def job(r):
        names = [kept[a] for a in json.loads(r["galbums"] or "[]") if a in kept]
        try:
            return r, process(ctx, pool, r, dec, names, tz, keep_backups)
        except Exception as e:  # keep going; report it
            return r, {"status": "failed", "info": f"error: {e}"}

    jobs = max(1, int(ctx.get("jobs") or 4))
    n = 0
    try:
        with cf.ThreadPoolExecutor(jobs) as ex:
            for r, res in ex.map(job, writable):
                n += 1
                counts[res["status"]] = counts.get(res["status"], 0) + 1
                info = res.get("info", "")
                if res.get("written"):
                    info = json.dumps({"written": res["written"], "note": info}, ensure_ascii=False)
                db.execute("""UPDATE groups SET embed_status=?, embed_info=?, hash_before=?, hash_after=?, trailer_hash=?
                              WHERE grp=?""", (res["status"], info, res.get("hash_before"), res.get("hash_after"),
                                              res.get("trailer"), r["g"]))
                if n % 25 == 0:
                    db.commit()
                ui.detail(f"{res['status']:8} {r['relpath']} {res.get('info', '')}")
                if res["status"] == "failed":
                    ui.say(f"\n  ! {r['relpath']}: {res.get('info')}")
                ui.progress(n, len(writable), "processed")
    finally:
        db.commit()
        pool.close()
    ui.say(f"Written: {counts['done']:,}; nothing needed: {counts['nothing']:,}; failed (restored): {counts['failed']:,}.")
    report(ctx)
    remaining = db.execute("SELECT COUNT(*) FROM groups WHERE embed_status IS NULL").fetchone()[0]
    ctx.mark(STEP, "done" if remaining == 0 else "partial", summarize(ctx))


def summarize(ctx):
    c = dict(ctx.db.execute("SELECT COALESCE(embed_status,'pending'), COUNT(*) FROM groups GROUP BY 1").fetchall())
    return ", ".join(f"{k}: {v}" for k, v in sorted(c.items()))


def report(ctx):
    db = ctx.db
    lines = ["# Metadata report", "", summarize(ctx), ""]
    for status, title in (("failed", "Failed (original restored)"), ("not writable", "Not written (format)")):
        rows = db.execute("SELECT keeper_relpath, embed_info FROM groups WHERE embed_status=? ORDER BY 1", (status,)).fetchall()
        if rows:
            lines += [f"## {title} ({len(rows)})", ""] + [f"- {r[0]}: {r[1]}" for r in rows] + [""]
    out = ctx.work / "embed_report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    ctx.ui.say(f"Report: {out}")


def main():
    p = base_parser("Step 4: write metadata into the files and check each one.")
    p.add_argument("--policy", choices=["fill", "json"])
    p.add_argument("--people", dest="people", action="store_true", default=None)
    p.add_argument("--no-people", dest="people", action="store_false")
    p.add_argument("--album-keywords", dest="album_keywords", action="store_true", default=None)
    p.add_argument("--no-album-keywords", dest="album_keywords", action="store_false")
    p.add_argument("--favorites-rating", type=int)
    p.add_argument("--keep-backups", action="store_true", default=None)
    p.add_argument("--only", help="Process only matching paths, e.g. '*/Photos from 2024/*'.")
    p.add_argument("--retry-failed", action="store_true")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {"policy": a.policy, "people": a.people, "album_keywords": a.album_keywords,
                             "favorites_rating": a.favorites_rating, "keep_backups": a.keep_backups})
    try:
        run(ctx, a.apply, a.limit, a.only, a.retry_failed)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
