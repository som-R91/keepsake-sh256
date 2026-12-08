"""Keepsake: the guided tool.

Walks through every step for one Google Takeout library, asking each decision from a list.
Run:  python3 -m keepsake            (or double-click Start.command / Start.bat)
      python3 -m keepsake --library PATH --yes     (repeat with saved answers, no questions)
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from keepsake.common import (VERSION, UI, Ctx, default_work, clean_dropped_path, get_zone, check_exiftool, run_main)  # noqa: E402
from keepsake import s0_zips, s1_inventory, s2_albums, s3_conflicts, s4_embed, s5_organize, s6_verify, s7_cleanup, s8_merge  # noqa: E402

KIT = Path(__file__).resolve().parent.parent   # the repository / download folder
STEPS = [("0-zips", "Check against the Takeout zips (optional)"), ("1-inventory", "Inventory"),
         ("2-albums", "Albums"), ("3-conflicts", "Conflicts"), ("4-embed", "Write metadata"),
         ("5-organize", "Organize into folders"), ("6-verify", "Verify"), ("7-cleanup", "Clean up")]


def find_exiftool(library: Path = None):
    """exiftool on the PATH, or an unpacked copy beside the kit or in the library."""
    hit = shutil.which("exiftool")
    if hit:
        return hit
    places = [KIT, KIT.parent] + ([library, library.parent] if library else [])
    for base in places:
        for pat in ("exiftool.exe", "exiftool*/exiftool.exe", "Image-ExifTool-*/exiftool", "exiftool/exiftool"):
            for c in sorted(glob.glob(str(base / pat))):
                if os.path.isfile(c):
                    return c
    return None


def ask_path(ui: UI, prompt: str, must_exist=True, default=""):
    while True:
        p = clean_dropped_path(ui.ask(prompt, default))
        if not p:
            continue
        if not must_exist or os.path.exists(p):
            return Path(p).resolve()
        ui.say(f"  Not found: {p}")


def status_line(ctx, step):
    st = ctx.status(step)
    if not st:
        return "not started"
    return f"{st['status']} ({st['summary']})" if st.get("summary") else st["status"]


def first_open_step(ctx):
    for step, _ in STEPS[1:]:
        st = ctx.status(step)
        if not st or st["status"] != "done":
            return step
    return None


def setup(ctx: Ctx, ui: UI, first_time: bool):
    exe = ctx.get("exiftool")
    if exe == "exiftool" or not (shutil.which(exe) or os.path.isfile(exe)):
        found = find_exiftool(ctx.library)
        if found:
            ctx.set("exiftool", found)
    while True:
        try:
            v = check_exiftool(ctx.get("exiftool"))
            ui.say(f"exiftool {v}: {ctx.get('exiftool')}")
            break
        except SystemExit as e:
            ui.say(str(e))
            if not ui.interactive:
                raise
            p = ask_path(ui, "Path to exiftool (drag it here)")
            ctx.set("exiftool", str(p))
    if first_time and ui.interactive:
        while True:
            tz = ui.ask("Time zone for photos without one", ctx.get("tz"))
            try:
                get_zone(tz)
                ctx.set("tz", tz)
                break
            except SystemExit as e:
                ui.say(str(e))
        sp = ui.ask("Folders kept at the root instead of sorted by month (comma-separated)", ", ".join(ctx.special))
        ctx.set("special_folders", [s.strip() for s in sp.split(",") if s.strip()])


def run_step(ctx: Ctx, ui: UI, step: str, assume_yes: bool) -> bool:
    if step == "0-zips":
        if not ui.interactive:
            return True
        if not ui.confirm("Do you have the Takeout zip files to check the library against?"):
            ctx.mark(step, "skipped", "no zips")
            return True
        ui.say("Drag the zip files, or the folder holding them, into this window, then press Enter.")
        raw = ui.ask("Zips")
        parts = [clean_dropped_path(x) for x in split_dropped(raw)]
        zips = []
        for p in parts:
            if os.path.isdir(p):
                zips += sorted(glob.glob(os.path.join(p, "*.zip")))
            elif os.path.isfile(p):
                zips.append(p)
        if not zips:
            ui.say("No zip files found; skipping this step.")
            ctx.mark(step, "skipped", "no zips found")
            return True
        crc = ui.choose("How thorough?", [("quick", "Names and sizes (seconds)"),
                                          ("crc", "Also checksum every file (about 1 hour per 100 GB)")], "quick") == "crc"
        ok = s0_zips.run(ctx, zips, None, crc, False, False)
        if ok is False and ui.confirm("Restore the missing or different files from the zips?"):
            s0_zips.run(ctx, zips, None, crc, True, True)
        return True
    if step == "1-inventory":
        s1_inventory.run(ctx)
    elif step == "2-albums":
        s2_albums.run(ctx)
    elif step == "3-conflicts":
        s3_conflicts.run(ctx, "suggested" if (assume_yes and not ui.interactive) else None)
    elif step == "4-embed":
        st = ctx.status("4-embed")
        if ui.interactive and not st:
            if ui.confirm("Test on 20 files first, so you can look at them before the full run?"):
                s4_embed.run(ctx, apply=True, limit=20)
                ui.say("Open a few of those files (Finder Get Info, Photos, or Windows Properties > Details) to check.")
                if not ui.confirm("Continue with all remaining files?"):
                    return False
        s4_embed.run(ctx, apply=assume_yes)
    elif step == "5-organize":
        s5_organize.run(ctx, apply=assume_yes)
    elif step == "6-verify":
        quick = False
        if ui.interactive:
            quick = ui.choose("Which check?", [("full", "Full: reads every file again (needed before clean-up)"),
                                               ("quick", "Quick: paths, sizes and metadata only")], "full") == "quick"
        s6_verify.run(ctx, quick=quick)
    elif step == "7-cleanup":
        q = None
        if ui.interactive:
            how = ui.choose("Remove the duplicates and '._' files how?", [
                ("delete", "Delete them"), ("quarantine", "Move them to a folder I delete myself later")], "delete")
            if how == "quarantine":
                q = str(ask_path(ui, "Folder to move them to (same drive)", must_exist=False,
                                 default=str(ctx.dest.parent / "To delete")))
        s7_cleanup.run(ctx, apply=assume_yes, quarantine=q)
    st = ctx.status(step)
    return bool(st and st["status"] in ("done", "skipped"))


def split_dropped(raw: str):
    """Split several dragged paths: quoted, or separated by unescaped spaces."""
    out, cur, q, esc = [], "", None, False
    for ch in raw.strip():
        if esc:
            cur += ch
            esc = False
        elif ch == "\\" and os.name != "nt":
            esc = True
        elif q:
            if ch == q:
                q = None
            else:
                cur += ch
        elif ch in "'\"":
            q = ch
        elif ch == " ":
            if cur:
                out.append(cur)
                cur = ""
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def process(ui: UI, library: Path = None, assume_yes=False):
    if library is None:
        ui.say("Drag the library folder (for example 'Google Photos' from the Takeout) into this window, then press Enter.")
        library = ask_path(ui, "Library folder")
    if not library.is_dir():
        raise SystemExit(f"Not a folder: {library}")
    work = default_work(library)
    first_time = not (work / "settings.json").exists()
    ctx = Ctx(library, work, ui, {}, "guided")
    try:
        setup(ctx, ui, first_time)
        ui.heading(f"Library: {library}")
        ui.say(f"Work folder: {work}")
        for i, (step, label) in enumerate(STEPS):
            ui.say(f"  {i}. {label:<44} {status_line(ctx, step)}")
        nxt = first_open_step(ctx)
        if nxt is None:
            ui.say("All steps are done for this library.")
            return
        order = [s for s, _ in STEPS]
        start = nxt
        if ui.interactive:
            opts = []
            if first_time:
                opts.append(("0-zips", "Start from the beginning (step 0)"))
                opts.append(("1-inventory", "Start with step 1 (skip the zip check)"))
            else:
                opts.append((nxt, f"Continue with step {order.index(nxt)}: {dict(STEPS)[nxt]}"))
            opts.append(("pick", "Choose a step to run"))
            opts.append(("quit", "Quit"))
            start = ui.choose("What next?", opts, opts[0][0])
            if start == "quit":
                return
            if start == "pick":
                start = ui.choose("Which step?", [(s, f"{i}. {lbl}") for i, (s, lbl) in enumerate(STEPS)], nxt)
        for step in order[order.index(start):]:
            if step == "0-zips" and start != "0-zips":
                continue
            ok = run_step(ctx, ui, step, assume_yes)
            if not ok:
                st = ctx.status(step)
                ui.say("")
                ui.say(f"Stopped at step {order.index(step)} ({dict(STEPS)[step]}): {st['status'] if st else 'not finished'}.")
                ui.say("Fix what the step reported, then start the tool again: it continues from here.")
                return
            if ui.interactive and step not in ("0-zips", "1-inventory") and step != order[-1]:
                nxt_label = dict(STEPS)[order[order.index(step) + 1]]
                if not ui.confirm(f"Go on to the next step ({nxt_label})?"):
                    ui.say("Paused. Start the tool again to continue.")
                    return
        ui.heading("All done")
        ui.say(f"Organized library: {ctx.dest}")
        ui.say(f"Reports and logs: {work}")
    finally:
        ctx.close()


def merge(ui: UI):
    ui.say("Merge moves everything from one organized library into another, keeping every distinct file.")
    src = ask_path(ui, "Library to merge in (it will be emptied)")
    dst = ask_path(ui, "Library to merge into")
    exe = find_exiftool()
    if exe:
        os.environ.setdefault("EXIFTOOL", exe)
    copy = not s5_organize.same_drive(src, dst)
    if copy:
        ui.say("They are on different drives, so files will be copied and checked instead of moved.")
    dedupe = ui.choose("Files with identical content at different paths:", [
        ("report", "List them only"), ("remove", "Set aside the copy in the later month")], "report")
    ok = s8_merge.run(src, dst, ui, apply=False, copy=copy, dedupe=dedupe)
    if ok and not copy and ui.confirm("Delete the set-aside identical files now? (They were checked byte for byte.)"):
        s8_merge.finish(src, dst, ui, apply=True)


def main():
    p = argparse.ArgumentParser(prog="keepsake", description="Keepsake: guided, verified clean-up of photo exports.")
    p.add_argument("--library", help="Library folder (skips the first question).")
    p.add_argument("--yes", action="store_true", help="No questions: use saved answers and apply each step.")
    p.add_argument("--verbose", action="store_true")
    a = p.parse_args()
    ui = UI(interactive=not a.yes, assume_yes=a.yes, verbose=a.verbose)
    ui.say(f"Keepsake {VERSION}")
    if a.library:
        process(ui, Path(clean_dropped_path(a.library)).resolve(), assume_yes=a.yes)
        return
    if not ui.interactive:
        raise SystemExit("Pass --library with --yes.")
    choice = ui.choose("What would you like to do?", [("process", "Process a library"),
                                                      ("merge", "Merge two finished libraries"), ("quit", "Quit")], "process")
    if choice == "process":
        process(ui)
    elif choice == "merge":
        merge(ui)


if __name__ == "__main__":
    try:
        run_main(main)
    except SystemExit as e:
        if e.code not in (0, None) and not isinstance(e.code, int):
            print(f"\n{e.code}")
            sys.exit(1)
        raise
