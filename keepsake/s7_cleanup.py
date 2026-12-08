"""Step 7: file away the JSON, delete set-aside duplicates, '._' files and empty folders."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .common import (base_parser, make_ctx, run_main, sha256_file, is_json, write_csv, clean_dropped_path,
                     PENDING_DIR, META_DIR)

STEP = "7-cleanup"


def remove(path: Path, quarantine: Path, base: Path):
    """Delete, or move into the quarantine folder keeping the relative path."""
    if quarantine:
        try:
            rel = path.relative_to(base)
        except ValueError:
            rel = Path(path.name)
        target = quarantine / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(path, target)
    else:
        os.remove(path)


def remove_empty_dirs(top: Path, keep_top=True):
    n = 0
    for root, dirs, files in os.walk(top, topdown=False):
        p = Path(root)
        if keep_top and p == top:
            continue
        try:
            if not any(p.iterdir()):
                p.rmdir()
                n += 1
        except OSError:
            pass
    return n


def run(ctx, apply=False, quarantine=None, keep_dot=False, force=False):
    ui = ctx.ui
    ui.heading("Step 7: Clean up")
    v = ctx.get("verify") or {}
    if not force and (v.get("result") != "passed" or v.get("mode") != "full"):
        raise SystemExit("Step 6 has not passed a full verification. Run 06_verify.py (without --quick) first.")
    dest = ctx.dest
    db = ctx.db
    export = ctx.get("export_name")
    meta_root = dest / META_DIR / export
    q = Path(clean_dropped_path(quarantine)).resolve() if quarantine else None

    jsons = []
    for root, dirs, files in os.walk(ctx.library):
        dirs[:] = [d for d in dirs if not d.endswith(".work")]
        for f in files:
            if is_json(f) and not f.startswith("._"):
                jsons.append(os.path.relpath(os.path.join(root, f), ctx.library).replace(os.sep, "/"))
    aside = db.execute("SELECT s.*, g.sha256, g.dest_relpath AS keeper_dest FROM setaside s JOIN groups g ON g.grp=s.grp "
                       "WHERE s.done=1").fetchall()
    dots, backups = [], []
    for top in (ctx.library, dest):
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if not d.endswith(".work")]
            for f in files:
                if f.startswith("._") and not keep_dot:
                    dots.append(Path(root) / f)
                elif f.endswith("_original"):
                    backups.append(Path(root) / f)
    ui.say(f"JSON files to move into {META_DIR}/{export}/: {len(jsons):,}")
    ui.say(f"Set-aside duplicates to {'move to quarantine' if q else 'delete'}: {len(aside):,}")
    ui.say(f"'._' files to {'move to quarantine' if q else 'delete'}: {len(dots):,}")
    ui.say(f"Leftover exiftool backups: {len(backups):,}")
    if not ui.confirm("Proceed with the clean-up?", apply):
        ui.say("Preview only: nothing was changed. Run with --apply.")
        return

    # 1-2. JSON and the file map ------------------------------------------------------
    for rel in jsons:
        src = ctx.abspath(rel)
        dst = meta_root.joinpath(*rel.split("/"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if sha256_file(dst) == sha256_file(src):
                os.remove(src)
                continue
            dst = dst.with_name(dst.stem + " (2)" + dst.suffix)
        os.rename(src, dst)
    rows = db.execute("""SELECT m.relpath, m.json_relpath, g.dest_relpath, g.keeper_relpath FROM media m
                         JOIN groups g ON g.grp = m.grp ORDER BY m.relpath""").fetchall()
    write_csv(meta_root / "file_map.csv", ["original_path", "json_file", "new_path", "note"],
              [[r["relpath"], r["json_relpath"] or "", r["dest_relpath"] or "",
                "" if r["relpath"] == r["keeper_relpath"] else "duplicate copy; identical to new_path before metadata was added"]
               for r in rows])
    shutil.copy2(ctx.work / "manifest.sqlite", meta_root / "manifest.sqlite")
    for name in ("albums.csv", "conflicts.csv", "verify_report.md", "embed_report.md", "inventory_report.md"):
        if (ctx.work / name).exists():
            shutil.copy2(ctx.work / name, meta_root / name)

    # 3. Duplicates -------------------------------------------------------------------
    removed = kept_back = 0
    for r in aside:
        p = ctx.destpath(r["dest_relpath"])
        keeper = ctx.destpath(r["keeper_dest"]) if r["keeper_dest"] else None
        if not p.exists():
            continue
        if keeper is None or not keeper.exists() or (r["sha256"] and sha256_file(p) != r["sha256"]):
            kept_back += 1
            ui.warn(f"Kept {r['dest_relpath']}: its identical copy could not be confirmed.")
            continue
        remove(p, q, dest)
        removed += 1
    # 4-5. '._' files and backups --------------------------------------------------------
    for p in dots:
        try:
            if p.exists():
                remove(p, q, p.parent)
        except OSError as e:
            ui.warn(f"Could not remove {p}: {e}")
    for p in backups:
        try:
            remove(p, q, p.parent)
        except OSError as e:
            ui.warn(f"Could not remove {p}: {e}")
    # 6. Empty folders ---------------------------------------------------------------------
    empties = remove_empty_dirs(ctx.library) + remove_empty_dirs(dest / PENDING_DIR, keep_top=False)
    lines = ["# Clean-up report", "", f"- JSON files moved to `{meta_root}`: {len(jsons):,}",
             f"- Duplicates {'quarantined' if q else 'deleted'}: {removed:,}; kept because unconfirmed: {kept_back:,}",
             f"- '._' files removed: {len(dots):,}", f"- exiftool backups removed: {len(backups):,}",
             f"- Empty folders removed: {empties:,}"]
    left = sorted(str(Path(root, f).relative_to(ctx.library)) for root, _, fs in os.walk(ctx.library) for f in fs)
    if left:
        lines += ["", "Files still in the library folder (not part of the export; check them yourself):", ""] + \
                 [f"- {x}" for x in left[:200]]
    (ctx.work / "cleanup_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.copy2(ctx.work / "cleanup_report.md", meta_root / "cleanup_report.md")
    for line in lines[2:7]:
        ui.say(line)
    ui.say(f"Report: {ctx.work / 'cleanup_report.md'}")
    ctx.mark(STEP, "done", f"{len(jsons)} JSON moved, {removed} duplicates removed")


def main():
    p = base_parser("Step 7: clean up after a passed verification.")
    p.add_argument("--dest", help="The organized library (default: from Step 5).")
    p.add_argument("--quarantine", help="Move items here instead of deleting.")
    p.add_argument("--keep-dot-files", action="store_true", help="Leave '._' files alone.")
    p.add_argument("--force", action="store_true", help="Run even if verification has not passed.")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {"dest": a.dest})
    try:
        run(ctx, a.apply, a.quarantine, a.keep_dot_files, a.force)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
