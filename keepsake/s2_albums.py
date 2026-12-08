"""Step 2: review the albums: keep or drop each one, and choose folder names."""
from __future__ import annotations

import collections
import datetime as dt
import json
from pathlib import Path

from .common import base_parser, make_ctx, run_main, read_csv, write_csv, safe_folder_name, fold

STEP = "2-albums"
HEADER = ["folder", "title", "files", "photos", "videos", "first_date", "last_date", "months", "only_here", "action", "name"]


def month_of(ctx, date_local):
    if not date_local:
        return "no-date"
    return dt.datetime.strptime(date_local, "%Y:%m:%d %H:%M:%S").strftime(ctx.get("month_format"))


def album_title(ctx, folder):
    p = ctx.library / folder / "metadata.json"
    try:
        t = (json.loads(p.read_text(encoding="utf-8")) or {}).get("title")
        return t.strip() if isinstance(t, str) else ""
    except Exception:
        return ""


def build_rows(ctx):
    db = ctx.db
    rows = db.execute("SELECT m.folder, m.kind, m.date_local, m.grp FROM media m WHERE m.folder_type='album'").fetchall()
    folders_of_grp = collections.defaultdict(set)
    for r in db.execute("SELECT grp, folder FROM media"):
        folders_of_grp[r["grp"]].add(r["folder"])
    info = collections.OrderedDict()
    for r in sorted(rows, key=lambda r: r["folder"]):
        a = info.setdefault(r["folder"], {"files": 0, "photos": 0, "videos": 0, "dates": [], "months": set(), "only": 0})
        a["files"] += 1
        a["photos" if r["kind"] == "photo" else "videos"] += 1
        if r["date_local"]:
            a["dates"].append(r["date_local"])
        a["months"].add(month_of(ctx, r["date_local"]))
        if folders_of_grp[r["grp"]] == {r["folder"]}:
            a["only"] += 1
    existing = {r["folder"]: r for r in read_csv(ctx.work / "albums.csv")}
    out = []
    for folder, a in info.items():
        title = album_title(ctx, folder)
        prev = existing.get(folder, {})
        default_name = folder if (ctx.get("use_folder_names") or not title) else title
        ds = sorted(a["dates"])
        out.append({
            "folder": folder, "title": title, "files": a["files"], "photos": a["photos"], "videos": a["videos"],
            "first_date": ds[0][:10].replace(":", "-") if ds else "", "last_date": ds[-1][:10].replace(":", "-") if ds else "",
            "months": " ".join(sorted(a["months"])), "only_here": a["only"],
            "action": (prev.get("action") or "keep").strip().lower(),
            "name": (prev.get("name") or default_name).strip(),
        })
    return out


def dedupe_names(rows):
    seen = collections.Counter()
    for r in rows:
        if r["action"] != "keep":
            continue
        r["name"] = safe_folder_name(r["name"] or r["folder"])
        k = fold(r["name"])
        seen[k] += 1
        if seen[k] > 1:
            r["name"] = f"{r['name']} ({seen[k]})"


def show(ui, rows):
    w = max([len(r["name"]) for r in rows] + [10])
    w = min(w, 48)
    for i, r in enumerate(rows, 1):
        dates = r["first_date"] if r["first_date"] == r["last_date"] else f"{r['first_date']} to {r['last_date']}"
        ui.say(f"  {i:>3}  {r['name'][:w]:<{w}}  {r['files']:>5} files  {dates:<24} {r['action'].upper()}")


def save(ctx, rows):
    write_csv(ctx.work / "albums.csv", HEADER, [[r[h] for h in HEADER] for r in rows])


def run(ctx, drops=(), renames=()):
    ui = ctx.ui
    ui.heading("Step 2: Albums")
    ctx.require("1-inventory", "Step 1 (inventory)")
    rows = build_rows(ctx)
    if not rows:
        ui.say("No albums found.")
        save(ctx, rows)
        ctx.mark(STEP, "done", "no albums")
        return rows
    by_key = {}
    for r in rows:
        by_key[fold(r["folder"])] = r
        if r["title"]:
            by_key.setdefault(fold(r["title"]), r)
        by_key.setdefault(fold(r["name"]), r)
    for d in drops:
        r = by_key.get(fold(d))
        if not r:
            raise SystemExit(f"No album named {d!r}. See albums.csv for the names.")
        r["action"] = "drop"
    for spec in renames:
        if "=" not in spec:
            raise SystemExit(f"--rename needs OLD=NEW, got {spec!r}")
        old, new = spec.split("=", 1)
        r = by_key.get(fold(old.strip()))
        if not r:
            raise SystemExit(f"No album named {old!r}.")
        r["name"] = new.strip()
    for r in rows:
        if r["action"] not in ("keep", "drop"):
            ui.warn(f"Album {r['folder']!r} has action {r['action']!r}; treating it as keep.")
            r["action"] = "keep"

    ui.say(f"{len(rows)} albums. Dropping an album never deletes photos: they go into the month folders instead.")
    ui.say("Albums with no title are photos shared directly with the people named.")
    if ui.interactive:
        while True:
            dedupe_names(rows)
            show(ui, rows)
            ans = ui.ask("Type numbers to switch keep/drop (e.g. 2 5), r<number> to rename, or Enter to continue", "")
            if not ans:
                break
            for tok in ans.replace(",", " ").split():
                if tok.lower().startswith("r") and tok[1:].isdigit():
                    i = int(tok[1:])
                    if 1 <= i <= len(rows):
                        new = ui.ask(f"New folder name for {rows[i - 1]['name']!r}", rows[i - 1]["name"])
                        rows[i - 1]["name"] = new
                elif tok.isdigit() and 1 <= int(tok) <= len(rows):
                    r = rows[int(tok) - 1]
                    r["action"] = "drop" if r["action"] == "keep" else "keep"
                else:
                    ui.say(f"  Not understood: {tok}")
    dedupe_names(rows)
    if not ui.interactive:
        show(ui, rows)
    save(ctx, rows)
    kept = sum(r["action"] == "keep" for r in rows)
    ui.say(f"Keeping {kept} of {len(rows)} albums. Saved to {ctx.work / 'albums.csv'} (you can edit it and run this step again).")
    ctx.mark(STEP, "done", f"{kept} kept, {len(rows) - kept} dropped")
    return rows


def kept_albums(ctx):
    """folder -> final folder name, for albums marked keep."""
    return {r["folder"]: r["name"] for r in read_csv(ctx.work / "albums.csv") if (r.get("action") or "keep").lower() == "keep"}


def main():
    p = base_parser("Step 2: review the albums.")
    p.add_argument("--drop", action="append", default=[], help="Mark an album drop. Repeat for several.")
    p.add_argument("--rename", action="append", default=[], help="OLD=NEW folder name.")
    p.add_argument("--use-folder-names", action="store_true", help="Start names from Takeout folder names.")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {"use_folder_names": True if a.use_folder_names else None})
    try:
        run(ctx, a.drop, a.rename)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
