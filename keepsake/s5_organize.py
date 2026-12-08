"""Step 5: move every file into YYYY-MM / Album folders. Duplicates are set aside, not deleted."""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

from .common import (base_parser, make_ctx, run_main, fold, write_csv, read_csv, human_size, parse_size,
                     sha256_file, PENDING_DIR, safe_folder_name, clean_dropped_path)
from .s2_albums import kept_albums

STEP = "5-organize"
LINK_CHOICES = ("copy", "none", "alias", "lnk")
MA_HEADER = ["file", "type", "size_mb", "kept_in", "also_in", "month", "action"]


def norm_link(v):
    v = (v or "").strip().lower()
    return "lnk" if v == "link" else v


def month_folder(ctx, date_local):
    if not date_local:
        return "Undated"
    return dt.datetime.strptime(date_local, "%Y:%m:%d %H:%M:%S").strftime(ctx.get("month_format"))


def split_stem(name):
    if "." in name:
        stem, rest = name.split(".", 1)
        return stem, "." + rest
    return name, ""


def default_dest(ctx):
    return ctx.library.parent / f"{ctx.library.name} (organized)"


def existing_names(dest: Path, folder: str, cache: dict):
    if folder not in cache:
        p = dest.joinpath(*folder.split("/")) if folder else dest
        cache[folder] = {fold(n) for n in os.listdir(p)} if p.is_dir() else set()
    return cache[folder]


def build_plan(ctx):
    db = ctx.db
    kept = kept_albums(ctx)
    special = {fold(s): s for s in ctx.special}
    rows = db.execute("""SELECT g.grp, g.keeper_relpath, g.albums, g.special, g.size, g.kind, g.moved, g.dest_relpath,
                         m.name, m.folder, m.date_local, m.primary_relpath
                         FROM groups g JOIN media m ON m.relpath = g.keeper_relpath ORDER BY m.relpath""").fetchall()
    plan, extras = [], []
    for r in rows:
        month = month_folder(ctx, r["date_local"])
        names = sorted({kept[a] for a in json.loads(r["albums"] or "[]") if a in kept}, key=fold)
        if r["special"]:
            folder = safe_folder_name(special.get(fold(r["special"]), r["special"]))
            names = []
        elif names:
            folder = f"{month}/{names[0]}"
        else:
            folder = month
        plan.append({"grp": r["grp"], "src": r["keeper_relpath"], "folder": folder, "name": r["name"],
                     "src_folder": r["folder"], "size": r["size"], "kind": r["kind"], "moved": r["moved"],
                     "dest_relpath": r["dest_relpath"], "month": month})
        if len(names) > 1:
            extras.append({"grp": r["grp"], "albums": names[1:], "kept_in": names[0], "month": month,
                           "size": r["size"], "kind": r["kind"], "file": r["keeper_relpath"]})
    # Resolve name clashes, keeping Live Photo / motion halves under matching names.
    dest = ctx.dest
    cache = {}
    taken = collections.defaultdict(set)
    families = collections.defaultdict(list)
    for p in plan:
        if p["moved"] and p["dest_relpath"]:
            folder, name = p["dest_relpath"].rsplit("/", 1)
            p["folder"], p["name"] = folder, name
            taken[folder].add(fold(name))
            continue
        families[(p["folder"], p["src_folder"], fold(split_stem(p["name"])[0]))].append(p)
    clashes = 0
    for (folder, _, _), fam in sorted(families.items(), key=lambda kv: kv[0]):
        exist = existing_names(dest, folder, cache) if dest else set()
        def free(names):
            return all(fold(n) not in exist and fold(n) not in taken[folder] for n in names)
        names = [p["name"] for p in fam]
        if len({fold(n) for n in names}) < len(names) or not free(names):
            clashes += 1
            if ctx.get("on_name_clash") == "stop":
                raise SystemExit(f"Name clash in {folder}: {names[0]}. Rename it, or use --on-name-clash rename.")
            n = 2
            while True:
                cand = []
                for p in fam:
                    stem, rest = split_stem(p["name"])
                    cand.append(f"{stem} ({n}){rest}")
                if free(cand) and len({fold(c) for c in cand}) == len(cand):
                    break
                n += 1
            for p, c in zip(fam, cand):
                p["name"] = c
        for p in fam:
            taken[folder].add(fold(p["name"]))
    for p in plan:
        p["dest"] = f"{p['folder']}/{p['name']}"
    for e in extras:
        primary = next(p for p in plan if p["grp"] == e["grp"])
        e["primary_dest"] = primary["dest"]
        e["dests"] = [f"{e['month']}/{a}/{primary['name']}" for a in e["albums"]]
    aside = db.execute("""SELECT m.relpath, m.grp FROM media m JOIN groups g ON g.grp = m.grp
                          WHERE m.relpath != g.keeper_relpath ORDER BY m.relpath""").fetchall()
    return plan, extras, [(r["relpath"], r["grp"]) for r in aside], clashes


def extras_summary(ui, extras):
    vids = [e for e in extras if e["kind"] == "video"]
    copies = sum(len(e["albums"]) for e in extras)
    total = sum(e["size"] * len(e["albums"]) for e in extras)
    vsize = sum(e["size"] * len(e["albums"]) for e in vids)
    big = max(extras, key=lambda e: e["size"])
    over = sum(1 for e in extras if e["size"] >= 100e6)
    ui.say(f"Files in more than one kept album: {len(extras):,} ({len(vids):,} videos, {len(extras) - len(vids):,} photos)")
    ui.say(f"Extra space if every one is copied: {human_size(total)} ({copies:,} copies)")
    ui.say(f"  Videos: {human_size(vsize)}   Photos: {human_size(total - vsize)}")
    ui.say(f"  Largest: {big['file'].rsplit('/', 1)[-1]} ({human_size(big['size'])}); files over 100 MB: {over}")


def decide_links(ctx, extras):
    """Fill e['action'] for each multi-album file. Returns False if the user stopped."""
    ui = ctx.ui
    path = ctx.work / "multi_album.csv"
    prev = {r["file"]: norm_link(r.get("action")) for r in read_csv(path)}
    extras.sort(key=lambda e: -e["size"])
    for e in extras:
        e["action"] = prev.get(e["file"]) if prev.get(e["file"]) in LINK_CHOICES else ""
    def save():
        write_csv(path, MA_HEADER, [[e["file"], e["kind"], f"{e['size'] / 1e6:.1f}", e["kept_in"],
                                     "; ".join(e["albums"]), e["month"], e["action"]] for e in extras])
    ui.say("")
    extras_summary(ui, extras)
    ui.say(f"Details: {path}")
    mode = norm_link(ctx.get("album_links"))
    if mode not in LINK_CHOICES + ("choose",):
        save()
        mode = ui.choose("What should go in the other albums?", [
            ("copy", "Copy every file (works on macOS, Windows, any app)"),
            ("none", "Nothing; album names stay in each file's keywords"),
            ("alias", "Finder aliases (macOS only)"),
            ("lnk", "Windows shortcuts (Windows only)"),
            ("choose", "Choose file by file in multi_album.csv")], default=None)
        ctx.set("album_links", mode)
    if mode in LINK_CHOICES:
        for e in extras:
            e["action"] = mode
        save()
        return True
    # choose
    if ctx.get("copy_under"):
        limit = parse_size(str(ctx.get("copy_under")))
        for e in extras:
            if not e["action"] and e["size"] < limit:
                e["action"] = "copy"
    rest = norm_link(ctx.get("rest"))
    if rest in LINK_CHOICES:
        for e in extras:
            if not e["action"]:
                e["action"] = rest
    save()
    while True:
        empty = [e for e in extras if not e["action"]]
        if not empty:
            return True
        size = sum(e["size"] * len(e["albums"]) for e in empty)
        vids = sum(1 for e in empty if e["kind"] == "video")
        ui.say(f"{len(empty):,} of {len(extras):,} files still have no action "
               f"({vids} videos, {len(empty) - vids} photos; {human_size(size)} if copied).")
        if not ui.interactive:
            raise SystemExit(f"Fill the 'action' column in {path}, or pass --rest copy|none|alias|lnk.")
        ans = ui.choose("Apply to the remaining files:", [("copy", "copy"), ("none", "none"), ("alias", "alias (macOS only)"),
                                                          ("lnk", "lnk (Windows only)"),
                                                          ("reload", "I edited multi_album.csv; read it again"),
                                                          ("stop", "stop and edit multi_album.csv first")], default=None)
        if ans == "stop":
            return False
        if ans == "reload":
            prev = {r["file"]: norm_link(r.get("action")) for r in read_csv(path)}
            for e in extras:
                if prev.get(e["file"]) in LINK_CHOICES:
                    e["action"] = prev[e["file"]]
            continue
        for e in empty:
            e["action"] = ans
        save()


def safe_move(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise FileExistsError(f"{dst} already exists")
    os.rename(src, dst)


def make_alias(target: Path, folder: Path):
    if platform.system() != "Darwin":
        raise RuntimeError("Finder aliases can only be made on macOS")
    folder.mkdir(parents=True, exist_ok=True)
    script = (f'tell application "Finder" to make alias file to (POSIX file "{target}") '
              f'at (POSIX file "{folder}")')
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True)


def make_lnk(target: Path, link: Path):
    if os.name != "nt":
        raise RuntimeError("Windows shortcuts can only be made on Windows")
    link.parent.mkdir(parents=True, exist_ok=True)
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{str(link) + '.lnk'}'.Replace('`','``'));"
          f"$s.TargetPath='{target}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True)


def same_drive(a: Path, b: Path) -> bool:
    b = b if b.exists() else next((p for p in b.parents if p.exists()), b)
    return os.stat(a).st_dev == os.stat(b).st_dev


def run(ctx, apply=False):
    ui = ctx.ui
    ui.heading("Step 5: Organize into month and album folders")
    for s, label in (("1-inventory", "Step 1"), ("2-albums", "Step 2"), ("4-embed", "Step 4 (metadata)")):
        ctx.require(s, label)
    if not ctx.get("dest"):
        d = ui.ask("Destination folder for the organized library", str(default_dest(ctx)))
        ctx.set("dest", str(Path(clean_dropped_path(d)).resolve()))
    dest = ctx.dest
    if not same_drive(ctx.library, dest):
        raise SystemExit(f"The destination must be on the same drive as the library, so files are moved, not copied.\n"
                         f"  Library: {ctx.library}\n  Destination: {dest}")
    if str(dest).startswith(str(ctx.library) + os.sep):
        raise SystemExit("The destination cannot be inside the library folder.")
    plan, extras, aside, clashes = build_plan(ctx)
    todo = [p for p in plan if not p["moved"]]
    aside_done = {r[0] for r in ctx.db.execute("SELECT src_relpath FROM setaside WHERE done=1")}
    aside_todo = [(rel, g) for rel, g in aside if rel not in aside_done]
    folders = collections.Counter(p["folder"].split("/")[0] for p in plan)
    ui.say(f"Destination: {dest}")
    ui.say(f"{len(plan):,} files into {len(folders):,} top-level folders; {len(todo):,} still to move.")
    ui.say(f"{len(aside_todo):,} duplicate copies to set aside in {PENDING_DIR}/ (deleted only in Step 7).")
    if clashes:
        ui.say(f"{clashes:,} name clashes resolved by adding ' (2)' and so on.")
    if extras:
        if not decide_links(ctx, extras):
            ui.say("Stopped. Edit multi_album.csv and run this step again.")
            return
    write_csv(ctx.work / "organize_plan.csv", ["action", "from", "to"],
              [["move", p["src"], p["dest"]] for p in plan] +
              [["set aside", rel, f"{PENDING_DIR}/duplicates/{rel}"] for rel, _ in aside] +
              [[e["action"], e["primary_dest"], d] for e in extras for d in e["dests"] if e.get("action") != "none"])
    ui.say(f"Plan: {ctx.work / 'organize_plan.csv'}")
    sample = todo[:5]
    for p in sample:
        ui.say(f"  {p['src']}  ->  {p['dest']}")
    if len(todo) > len(sample):
        ui.say(f"  ... and {len(todo) - len(sample):,} more")
    if not todo and not aside_todo and not extras:
        ctx.mark(STEP, "done", f"{len(plan)} files placed")
        ui.say("Everything is already in place.")
        return
    if not ui.confirm("Proceed with moving the files?", apply):
        ui.say("Preview only: nothing was moved. Run with --apply to move.")
        return
    db = ctx.db
    errors = []
    n = 0
    total = len(todo) + len(aside_todo)
    for p in todo:
        try:
            safe_move(ctx.abspath(p["src"]), ctx.destpath(p["dest"]))
            db.execute("UPDATE groups SET moved=1, dest_relpath=? WHERE grp=?", (p["dest"], p["grp"]))
        except Exception as e:
            errors.append(f"{p['src']}: {e}")
        n += 1
        if n % 50 == 0:
            db.commit()
        ui.progress(n, total, "moved")
    for rel, g in aside_todo:
        target = f"{PENDING_DIR}/duplicates/{rel}"
        try:
            safe_move(ctx.abspath(rel), ctx.destpath(target))
            db.execute("INSERT OR REPLACE INTO setaside VALUES (?,?,?,?,1)", (rel, target, g, "duplicate copy"))
        except Exception as e:
            errors.append(f"{rel}: {e}")
        n += 1
        ui.progress(n, total, "moved")
    db.commit()
    made = 0
    for e in extras:
        for album, d in zip(e["albums"], e["dests"]):
            done = db.execute("SELECT done FROM placements WHERE grp=? AND album=?", (e["grp"], album)).fetchone()
            if done and done[0]:
                continue
            try:
                src, dst = ctx.destpath(e["primary_dest"]), ctx.destpath(d)
                if e["action"] == "copy":
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.exists():
                        raise FileExistsError(f"{dst} already exists")
                    shutil.copy2(src, dst)
                    if sha256_file(src) != sha256_file(dst):
                        os.remove(dst)
                        raise IOError("copy did not match the original")
                elif e["action"] == "alias":
                    make_alias(src, dst.parent)
                elif e["action"] == "lnk":
                    make_lnk(src, dst)
                db.execute("INSERT OR REPLACE INTO placements VALUES (?,?,?,?,1)", (e["grp"], album, e["action"], d))
                made += 1
            except Exception as ex:
                errors.append(f"{d}: {ex}")
    db.commit()
    if errors:
        (ctx.work / "organize_errors.txt").write_text("\n".join(errors), encoding="utf-8")
        ui.warn(f"{len(errors)} problems; see {ctx.work / 'organize_errors.txt'}")
    moved = db.execute("SELECT COUNT(*) FROM groups WHERE moved=1").fetchone()[0]
    ui.say(f"Moved {moved:,} of {len(plan):,} files; {made:,} album copies or shortcuts made.")
    ctx.mark(STEP, "done" if not errors and moved == len(plan) else "partial",
             f"{moved} of {len(plan)} placed, {len(errors)} problems")


def main():
    p = base_parser("Step 5: organize into month and album folders.")
    p.add_argument("--dest", help="Where the organized library is built (same drive).")
    p.add_argument("--month-format", help="Folder pattern, default %%Y-%%m.")
    p.add_argument("--album-links", choices=["copy", "none", "alias", "lnk", "link", "choose"])
    p.add_argument("--copy-under", help="With choose: copy files smaller than this, e.g. 50MB.")
    p.add_argument("--rest", choices=["copy", "none", "alias", "lnk", "link"], help="With choose: value for rows left empty.")
    p.add_argument("--special-folders", help="Comma-separated folders kept at the root.")
    p.add_argument("--on-name-clash", choices=["rename", "stop"])
    a = p.parse_args()
    ov = {"dest": str(Path(clean_dropped_path(a.dest)).resolve()) if a.dest else None, "month_format": a.month_format,
          "album_links": norm_link(a.album_links) if a.album_links else None, "copy_under": a.copy_under,
          "rest": norm_link(a.rest) if a.rest else None, "on_name_clash": a.on_name_clash,
          "special_folders": [s.strip() for s in a.special_folders.split(",")] if a.special_folders else None}
    ctx = make_ctx(a, STEP, ov)
    try:
        run(ctx, a.apply)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
