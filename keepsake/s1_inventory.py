"""Step 1: inventory. Pairs media with JSON, works out dates, finds duplicates. Changes nothing."""
from __future__ import annotations

import collections
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
from pathlib import Path

from .common import (base_parser, make_ctx, run_main, nfc, fold, is_junk, is_json, media_kind, sha256_file,
                     ExifPool, check_exiftool, file_date, file_gps, fmt_offset, exif_str, write_csv,
                     PENDING_DIR, META_DIR, human_size)

STEP = "1-inventory"
SUPP = "supplemental-metadata"
EDIT_RE = re.compile(r"^(?P<base>.+?)(?P<suf>-EFFECTS-edited|-edited|-EFFECTS|-bearbeitet|-modifié|-editado|-modificato|-bewerkt|-redigerad)(?P<num>\(\d+\))?(?P<ext>\.[^.]+)$", re.I)
NUM_RE = re.compile(r"^(?P<rest>.*?)\((?P<n>\d+)\)$")
READ_TAGS = ["ExifIFD:DateTimeOriginal", "ExifIFD:OffsetTimeOriginal", "ExifIFD:CreateDate",
             "ExifIFD:OffsetTimeDigitized", "XMP-exif:DateTimeOriginal", "XMP-photoshop:DateCreated",
             "XMP-xmp:CreateDate", "PNG:CreationTime", "Keys:CreationDate", "UserData:DateTimeOriginal",
             "ItemList:CreationDate", "QuickTime:CreateDate", "Track1:MediaCreateDate", "Track1:TrackCreateDate",
             "Composite:GPSLatitude", "Composite:GPSLongitude", "Composite:GPSAltitude", "QuickTime:Duration"]


def classify_folders(library: Path, special):
    sp = {fold(s) for s in special}
    types = {}
    for e in os.scandir(library):
        if not e.is_dir() or e.name.startswith(".") or e.name in (PENDING_DIR, META_DIR) or e.name.endswith(".work"):
            continue
        name = e.name
        if fold(name) in sp:
            types[name] = "special"
        elif (Path(e.path) / "metadata.json").exists():
            types[name] = "album"
        elif re.search(r"(?:^|\D)(?:19|20)\d{2}$", name):
            types[name] = "year"
        else:
            types[name] = "album"   # an album folder without metadata.json
    return types


def json_key(json_name: str):
    """'IMG_1.jpg.supplemental-metadata(1).json' -> ('IMG_1.jpg', 1, shortened?)."""
    base = json_name[:-5]
    num = None
    m = NUM_RE.match(base)
    if m:
        base, num = m.group("rest"), int(m.group("n"))
    shortened = False
    if "." in base:
        head, last = base.rsplit(".", 1)
        if last and SUPP.startswith(last.lower()) and len(last) >= 1 and last.lower() not in ("jpg", "png", "mp4", "mov", "heic", "gif", "jpeg", "webp", "dng"):
            shortened = last.lower() != SUPP
            base = head
    if base.lower().endswith(".json"):
        base = base[:-5]
    return base, num, shortened


def pkey(p) -> str:
    return fold(str(p).replace("\\", "/"))


def numbered(name: str, n):
    if not n:
        return name
    stem, ext = os.path.splitext(name)
    return f"{stem}({n}){ext}"


def stem_key(name: str) -> str:
    return fold(name.split(".", 1)[0])


def load_json(path: Path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def json_fields(j):
    out = {"json_ts": None, "json_lat": None, "json_lon": None, "json_alt": None,
           "json_lat_exif": None, "json_lon_exif": None, "json_desc": None, "json_people": None, "json_fav": 0}
    if not isinstance(j, dict):
        return out
    try:
        out["json_ts"] = int((j.get("photoTakenTime") or {}).get("timestamp"))
    except (TypeError, ValueError):
        pass
    for key, a, b in (("geoData", "json_lat", "json_lon"), ("geoDataExif", "json_lat_exif", "json_lon_exif")):
        g = j.get(key) or {}
        try:
            lat, lon = float(g.get("latitude", 0)), float(g.get("longitude", 0))
            if not (lat == 0 and lon == 0):
                out[a], out[b] = lat, lon
                if key == "geoData":
                    out["json_alt"] = float(g.get("altitude", 0) or 0)
        except (TypeError, ValueError):
            pass
    d = (j.get("description") or "").strip()
    out["json_desc"] = d or None
    people = [p.get("name") for p in (j.get("people") or []) if isinstance(p, dict) and p.get("name")]
    out["json_people"] = json.dumps(people, ensure_ascii=False) if people else None
    out["json_fav"] = 1 if j.get("favorited") else 0
    return out


def run(ctx, limit=None, no_hash=False):
    ui = ctx.ui
    ui.heading("Step 1: Inventory")
    lib = ctx.library
    exe = ctx.get("exiftool")
    ui.say(f"exiftool {check_exiftool(exe)}; time zone {ctx.get('tz')}; date source {ctx.get('date_source')}")
    types = classify_folders(lib, ctx.special)
    tz = ctx.tz

    # 1. Walk ------------------------------------------------------------------
    media, jsons, junk, others = [], [], 0, []
    for root, dirs, files in os.walk(lib):
        relroot = Path(root).relative_to(lib).as_posix()
        if relroot == ".":
            relroot = ""
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in (PENDING_DIR, META_DIR) and not d.endswith(".work")]
        dirs.sort()
        for f in sorted(files):
            name = f
            rel = f"{relroot}/{name}" if relroot else name
            if is_junk(name):
                junk += 1
                continue
            if is_json(name):
                jsons.append(rel)
                continue
            if media_kind(name) == "other":
                others.append(rel)
                continue
            top = rel.split("/")[0] if "/" in rel else ""
            st = os.stat(os.path.join(root, f))
            media.append({"relpath": rel, "folder": top, "folder_type": types.get(top, "root"), "name": name,
                          "ext": os.path.splitext(name)[1].lower(), "kind": media_kind(name),
                          "size": st.st_size, "mtime": st.st_mtime})
    if limit:
        media = media[:limit]
    ui.say(f"Found {len(media):,} media files, {len(jsons):,} JSON files, {junk:,} '._' and other junk files"
           + (f", {len(others):,} other files (left alone)." if others else "."))

    # 2. Match JSON ------------------------------------------------------------------
    by_folder = collections.defaultdict(dict)       # folder relpath -> folded name -> media dict
    for m in media:
        d = m["relpath"].rsplit("/", 1)[0] if "/" in m["relpath"] else ""
        by_folder[d][fold(m["name"])] = m
    json_rows = []
    for jr in jsons:
        d, jn = (jr.rsplit("/", 1) if "/" in jr else ("", jr))
        if jn.lower() in ("metadata.json", "shared_album_comments.json", "user-generated-memory-titles.json",
                          "print-subscriptions.json") or jn.lower().startswith("metadata("):
            json_rows.append((jr, None, "album or export info"))
            continue
        base, num, shortened = json_key(jn)
        folder = by_folder.get(d, {})
        target, rule = None, None
        cand = folder.get(fold(numbered(base, num)))
        if cand:
            target, rule = cand, ("numbered copy" if num else ("shortened name" if shortened else "exact"))
        if not target and not num:
            cand = folder.get(fold(base))
            if cand:
                target, rule = cand, "exact"
        if not target:
            hits = [m for k, m in folder.items() if k.startswith(fold(base)) and "json_relpath" not in m and len(base) >= 20]
            if num:
                hits = [m for m in hits if f"({num})" in m["name"]]
            if len(hits) == 1:
                target, rule = hits[0], "shortened name"
        if not target:
            j = load_json(lib / jr)
            title = (j or {}).get("title") if isinstance(j, dict) else None
            if title:
                cand = folder.get(fold(numbered(nfc(title), num)))
                if cand:
                    target, rule = cand, "title field"
        if target and "json_relpath" not in target:
            target["json_relpath"], target["match_rule"] = jr, rule
            json_rows.append((jr, target["relpath"], rule))
        else:
            json_rows.append((jr, None, None))

    # Edited copies and Live Photo / motion halves take their original's JSON.
    for d, folder in by_folder.items():
        stems = collections.defaultdict(list)
        for m in folder.values():
            stems[stem_key(m["name"])].append(m)
        for m in folder.values():
            if m.get("json_relpath"):
                continue
            em = EDIT_RE.match(m["name"])
            if em:
                orig = folder.get(fold(em.group("base") + (em.group("num") or "") + em.group("ext"))) or \
                    folder.get(fold(em.group("base") + em.group("ext")))
                if orig is None:
                    for k, o in folder.items():
                        if k.startswith(fold(em.group("base") + ".")) and o is not m:
                            orig = o
                            break
                if orig is not None:
                    m["primary_relpath"] = orig["relpath"]
                    m["match_rule"] = "edited copy"
                    continue
            partners = [o for o in stems[stem_key(m["name"])] if o is not m and o.get("json_relpath")]
            partners.sort(key=lambda o: (o["kind"] != "photo", o["name"]))
            if partners:
                m["primary_relpath"] = partners[0]["relpath"]
                m["match_rule"] = "live photo or motion half"

    # 3. Hash + read metadata (parallel), saving progress as it goes -----------------------
    db = ctx.db
    db.execute("CREATE TABLE IF NOT EXISTS readcache (relpath TEXT PRIMARY KEY, size INTEGER, mtime REAL, sha256 TEXT, meta TEXT)")
    cache = {}
    for r in db.execute("SELECT * FROM readcache"):
        cache[r["relpath"]] = dict(r)
    def cached(m):
        c = cache.get(m["relpath"])
        return c if c and c["size"] == m["size"] and abs((c["mtime"] or 0) - m["mtime"]) < 2 else None
    def save_cache(m, sha=None, meta=None):
        c = cached(m) or {"sha256": None, "meta": None}
        sha = sha or c["sha256"]
        meta = meta if meta is not None else c["meta"]
        db.execute("INSERT OR REPLACE INTO readcache VALUES (?,?,?,?,?)", (m["relpath"], m["size"], m["mtime"], sha, meta))
        cache[m["relpath"]] = {"size": m["size"], "mtime": m["mtime"], "sha256": sha, "meta": meta}
    todo_hash = []
    for m in media:
        c = cached(m)
        if c and c["sha256"]:
            m["sha256"] = c["sha256"]
        elif not no_hash:
            todo_hash.append(m)
    jobs = max(1, int(ctx.get("jobs") or 4))
    if todo_hash:
        total_bytes = sum(m["size"] for m in todo_hash)
        ui.say(f"Checksumming {len(todo_hash):,} files ({human_size(total_bytes)}) ...")
        done = 0
        with cf.ThreadPoolExecutor(jobs) as ex:
            futs = {ex.submit(sha256_file, lib / m["relpath"]): m for m in todo_hash}
            for fut in cf.as_completed(futs):
                m = futs[fut]
                try:
                    m["sha256"] = fut.result()
                    save_cache(m, sha=m["sha256"])
                except OSError as e:
                    m["read_error"] = f"checksum failed: {e}"
                done += 1
                if done % 50 == 0:
                    db.commit()
                ui.progress(done, len(todo_hash), "checksummed")
        db.commit()

    META_KEYS = ("file_dt", "file_off", "file_date_tag", "file_lat", "file_lon", "file_alt", "duration", "read_error")
    to_read = []
    for m in media:
        c = cached(m)
        if c and c["meta"]:
            m.update(json.loads(c["meta"]))
        else:
            to_read.append(m)
    ui.say(f"Reading dates and locations from {len(to_read):,} files"
           + (f" ({len(media) - len(to_read):,} already read earlier)" if len(to_read) < len(media) else "") + " ...")
    pool = ExifPool(exe)
    batches = [to_read[i:i + 40] for i in range(0, len(to_read), 40)]

    def read_batch(batch):
        et = pool.get()
        data, err = et.read_json([lib / m["relpath"] for m in batch], READ_TAGS)
        return batch, data, err

    done = 0
    with cf.ThreadPoolExecutor(jobs) as ex:
        for batch, data, err in ex.map(read_batch, batches):
            bypath = {pkey(d.get("SourceFile", "")): d for d in data}
            for m in batch:
                d = bypath.get(pkey(lib / m["relpath"]))
                if d is None:
                    m["read_error"] = (m.get("read_error") or "") + " metadata not readable"
                    continue
                x, off, tagname, is_utc = file_date(d, m["kind"])
                if x:
                    if is_utc:
                        local = x.replace(tzinfo=dt.timezone.utc).astimezone(tz)
                        m["file_dt"], m["file_off"] = exif_str(local.replace(tzinfo=None)), fmt_offset(local.utcoffset())
                    else:
                        m["file_dt"] = exif_str(x)
                        m["file_off"] = fmt_offset(off) if off is not None else None
                    m["file_date_tag"] = tagname
                lat, lon, alt = file_gps(d)
                m["file_lat"], m["file_lon"], m["file_alt"] = lat, lon, alt
                try:
                    m["duration"] = float(d.get("QuickTime:Duration")) if d.get("QuickTime:Duration") is not None else None
                except (TypeError, ValueError):
                    m["duration"] = None
            for m in [x for x in batch if not x.get("read_error")]:
                save_cache(m, meta=json.dumps({k: m.get(k) for k in META_KEYS}))
            db.commit()
            done += len(batch)
            ui.progress(done, len(to_read), "read")
    pool.close()

    # 4. JSON fields, groups, dates ------------------------------------------------
    byrel = {m["relpath"]: m for m in media}
    for m in media:
        m.update(json_fields(load_json(lib / m["json_relpath"])) if m.get("json_relpath") else json_fields(None))
    for m in media:   # partners take the original's JSON values
        p = byrel.get(m.get("primary_relpath") or "")
        if p and not m.get("json_relpath"):
            for k in ("json_ts", "json_lat", "json_lon", "json_alt", "json_lat_exif", "json_lon_exif",
                      "json_desc", "json_people", "json_fav"):
                m[k] = p.get(k)
    groups = collections.defaultdict(list)
    for m in media:
        key = m.get("sha256") or f"{m['size']}|{fold(m['name'])}"
        groups[key].append(m)
    for members in groups.values():   # copies without JSON take a sibling copy's JSON
        src = next((x for x in members if x.get("json_relpath")), None)
        if src:
            for m in members:
                if not m.get("json_relpath") and not m.get("primary_relpath"):
                    m["match_rule"] = "same content as " + src["relpath"]
                    for k in ("json_ts", "json_lat", "json_lon", "json_alt", "json_lat_exif", "json_lon_exif",
                              "json_desc", "json_people", "json_fav"):
                        m[k] = src.get(k)

    prefer_json = ctx.get("date_source") == "json-first"

    def resolve(m):
        jdt = None
        if m.get("json_ts"):
            j = dt.datetime.fromtimestamp(m["json_ts"], dt.timezone.utc).astimezone(tz)
            jdt = (exif_str(j.replace(tzinfo=None)), fmt_offset(j.utcoffset()), "json")
        fdt = None
        if m.get("file_dt"):
            off = m.get("file_off")
            if not off:
                naive = dt.datetime.strptime(m["file_dt"], "%Y:%m:%d %H:%M:%S")
                try:
                    off = fmt_offset(naive.replace(tzinfo=tz).utcoffset())
                except Exception:
                    off = None
            fdt = (m["file_dt"], off, "file")
        pick = (jdt or fdt) if prefer_json else (fdt or jdt)
        return pick

    for m in media:
        pick = resolve(m)
        if pick:
            m["date_local"], m["date_off"], m["date_source"] = pick
    for m in media:   # keep partners in the same month as their original
        p = byrel.get(m.get("primary_relpath") or "")
        if p and p.get("date_local"):
            m["date_local"], m["date_off"], m["date_source"] = p["date_local"], p["date_off"], "original's date"

    # 5. Save --------------------------------------------------------------------
    db.execute("DELETE FROM media")
    db.execute("DELETE FROM json_files")
    db.execute("DELETE FROM groups")
    cols = ["relpath", "folder", "folder_type", "name", "ext", "kind", "size", "mtime", "sha256", "json_relpath",
            "match_rule", "primary_relpath", "file_dt", "file_off", "file_date_tag", "file_lat", "file_lon", "file_alt",
            "duration", "json_ts", "json_lat", "json_lon", "json_alt", "json_lat_exif", "json_lon_exif", "json_desc",
            "json_people", "json_fav", "date_local", "date_off", "date_source", "read_error", "grp"]
    rank = {"album": 0, "special": 1, "year": 2, "root": 3}
    gid = 0
    for key, members in groups.items():
        gid += 1
        members.sort(key=lambda x: (rank.get(x["folder_type"], 9), bool(x.get("primary_relpath")), x["relpath"]))
        keeper = members[0]
        albums = sorted({x["folder"] for x in members if x["folder_type"] == "album"})
        special = next((x["folder"] for x in members if x["folder_type"] == "special"), None)
        for x in members:
            x["grp"] = gid
        db.execute("INSERT INTO groups (grp, keeper_relpath, sha256, size, kind, albums, special) VALUES (?,?,?,?,?,?,?)",
                   (gid, keeper["relpath"], keeper.get("sha256"), keeper["size"], keeper["kind"],
                    json.dumps(albums, ensure_ascii=False), special))
    db.executemany(f"INSERT INTO media ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                   [[m.get(c) for c in cols] for m in media])
    db.executemany("INSERT INTO json_files VALUES (?,?,?)", json_rows)
    db.commit()

    # 6. Report --------------------------------------------------------------------
    no_json = [m for m in media if not m.get("json_relpath") and not m.get("primary_relpath")
               and not (m.get("match_rule") or "").startswith("same content")]
    unmatched = [(jr, rule) for jr, target, rule in json_rows if target is None and rule is None]
    no_date = [m for m in media if not m.get("date_local")]
    errors = [m for m in media if m.get("read_error")]
    dup_groups = [g for g in groups.values() if len(g) > 1]
    write_csv(ctx.work / "unmatched.csv", ["json_file"], [[jr] for jr, _ in unmatched])
    per_folder = collections.Counter(m["folder"] or "(root)" for m in media)
    per_folder_json = collections.Counter((jr.split("/")[0] if "/" in jr else "(root)") for jr in jsons)
    rules = collections.Counter(m.get("match_rule") or "none" for m in media)
    kinds = collections.Counter(m["kind"] for m in media)
    lines = ["# Inventory report", "", f"Library: `{lib}`", f"Time zone: {ctx.get('tz')}", "",
             f"- Media files: {len(media):,} ({kinds.get('photo', 0):,} photos, {kinds.get('video', 0):,} videos, "
             f"{kinds.get('other', 0):,} other)",
             f"- Unique contents: {len(groups):,} ({len(dup_groups):,} stored more than once)",
             f"- JSON files: {len(jsons):,}; junk files ignored: {junk:,}",
             f"- Total size: {human_size(sum(m['size'] for m in media))}", "",
             "## How media were matched to JSON", ""] + [f"- {k}: {v:,}" for k, v in rules.most_common()] + [
             "", "## Folders", "", "| Folder | Type | Media | JSON |", "| --- | --- | --- | --- |"]
    for f in sorted(per_folder):
        lines.append(f"| {f} | {types.get(f, 'root')} | {per_folder[f]:,} | {per_folder_json.get(f, 0):,} |")
    def section(title, items):
        if items:
            lines.extend(["", f"## {title} ({len(items):,})", ""] + [f"- {i}" for i in items[:1000]])
    section("Media with no JSON that no rule could explain", [m["relpath"] for m in no_json])
    section("JSON files with no media (also in unmatched.csv)", [jr for jr, _ in unmatched])
    section("Files with no date anywhere", [m["relpath"] for m in no_date])
    section("Other files, not photos or videos (left where they are)", others)
    section("Files that could not be read", [f"{m['relpath']}: {m['read_error']}" for m in errors])
    (ctx.work / "inventory_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    ui.say("")
    ui.say(f"  {len(media):,} media files, {len(groups):,} unique ({len(dup_groups):,} stored more than once)")
    ui.say(f"  {len(no_json):,} without any JSON; {len(unmatched):,} JSON files without media")
    ui.say(f"  {len(no_date):,} without a date; {len(errors):,} unreadable")
    ui.say(f"Report: {ctx.work / 'inventory_report.md'}")
    summary = f"{len(media)} media, {len(groups)} unique, {len(no_date)} without date, {len(errors)} unreadable"
    ctx.mark(STEP, "done", summary)
    for later in ("2-albums", "3-conflicts"):
        st = ctx.status(later)
        if st and st["status"] == "done":
            ctx.mark(later, "stale", "Inventory changed; run again")
    return {"media": len(media), "no_date": len(no_date), "errors": len(errors), "no_json": len(no_json),
            "unmatched": len(unmatched)}


def main():
    p = base_parser("Step 1: inventory. Pairs media with JSON, works out dates, finds duplicates. Changes nothing.")
    p.add_argument("--date-source", choices=["file-first", "json-first"])
    p.add_argument("--special-folders", help="Comma-separated folders kept at the root.")
    p.add_argument("--no-hash", action="store_true", help="Skip checksums (not recommended).")
    p.add_argument("--export-name", help="Label for this export in _takeout-metadata and merges.")
    a = p.parse_args()
    ov = {"date_source": a.date_source, "export_name": a.export_name,
          "special_folders": [s.strip() for s in a.special_folders.split(",")] if a.special_folders else None}
    ctx = make_ctx(a, STEP, ov)
    try:
        run(ctx, a.limit, a.no_hash)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
