"""Step 8: merge one organized library into another without losing any distinct file."""
from __future__ import annotations

import argparse
import collections
import os
import re
import shutil
import sys
from pathlib import Path

from .common import (UI, run_main, fold, nfc, is_junk, sha256_file, write_csv, read_csv, human_size, now_stamp,
                     clean_dropped_path, PENDING_DIR, media_kind)
from .s5_organize import split_stem, safe_move, same_drive
from .common import ExifTool


def walk(top: Path):
    out = {}
    for root, dirs, files in os.walk(top):
        if Path(root) == top:
            dirs[:] = [d for d in dirs if d != PENDING_DIR and not d.endswith(".work")]
        for f in files:
            if is_junk(f):
                continue
            p = Path(root) / f
            rel = p.relative_to(top).as_posix()
            out[fold(rel)] = (rel, p.stat().st_size)
    return out


_ET = []


class PictureHasher:
    """exiftool ImageDataHash (SHA-256 of the picture or video data only, not the metadata), cached."""

    BATCH = 200

    def __init__(self):
        self.cache = {}
        self.failed = None      # error text if exiftool could not be used

    def prime(self, paths, ui=None, label="pictures read"):
        todo = [p for p in dict.fromkeys(str(p) for p in paths) if p not in self.cache]
        for i in range(0, len(todo), self.BATCH):
            chunk = todo[i:i + self.BATCH]
            found = {}
            if self.failed is None:
                try:
                    if not _ET:
                        _ET.append(ExifTool(os.environ.get("EXIFTOOL", "exiftool")))
                    data, _ = _ET[0].read_json(chunk, ["ImageDataHash"], extra=["-api", "ImageHashType=SHA256"])
                    for d in data:
                        key = os.path.normcase(os.path.normpath(str(d.get("SourceFile", ""))))
                        found[key] = d.get("File:ImageDataHash")
                except (Exception, SystemExit) as e:
                    self.failed = str(e) or e.__class__.__name__
            for q in chunk:
                self.cache[q] = found.get(os.path.normcase(os.path.normpath(q)))
            if ui is not None:
                ui.progress(min(i + self.BATCH, len(todo)), len(todo), label)

    def __call__(self, p: Path):
        self.prime([p])
        return self.cache[str(p)]


def same_picture(a: Path, b: Path, ph=None) -> bool:
    """True when exiftool says both files hold the same picture or video data."""
    ph = ph or PictureHasher()
    ha = ph(a)
    return ha is not None and ha == ph(b)


def base_key(rel: str):
    """Folded name without its folder and without a ' (N)' counter: 'x/IMG_1 (2).jpg' -> ('img_1', '.jpg')."""
    stem, rest = split_stem(rel.rsplit("/", 1)[-1])
    m = re.match(r"^(.*?) \(\d+\)$", stem)
    if m:
        stem = m.group(1)
    return fold(stem), fold(rest)


def is_media(rel: str) -> bool:
    return (not rel.startswith("_takeout-metadata/") and not rel.startswith(PENDING_DIR + "/")
            and media_kind(rel) in ("photo", "video"))


class Hasher:
    def __init__(self):
        self.cache = {}

    def __call__(self, p: Path):
        k = str(p)
        if k not in self.cache:
            self.cache[k] = sha256_file(p)
        return self.cache[k]


def plan_merge(src: Path, dst: Path, on_conflict: str, dedupe: str, ui, picture_check: str = "name"):
    S, D = walk(src), walk(dst)
    h = Hasher()
    ph = PictureHasher()
    d_sizes = collections.defaultdict(list)
    for k, (rel, size) in D.items():
        d_sizes[size].append(rel)
    actions = []          # (action, src_rel, dest_rel, note)
    families = collections.defaultdict(list)
    for k, (rel, size) in sorted(S.items()):
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        families[(fold(folder), fold(split_stem(rel.rsplit("/", 1)[-1])[0]))].append((k, rel, size))
    taken = set(D.keys())
    n = 0
    total = len(S)
    for fam in families.values():
        conflict_members, plain = [], []
        for k, rel, size in fam:
            n += 1
            ui.progress(n, total, "compared")
            if k in D:
                drel, dsize = D[k]
                if dsize == size and h(src / rel) == h(dst / drel):
                    actions.append(("set aside", rel, f"{PENDING_DIR}/merge-{src.name}/{rel}", f"identical to {drel}"))
                else:
                    conflict_members.append((k, rel, size))
            else:
                plain.append((k, rel, size))
        if conflict_members:
            if on_conflict == "stop":
                raise SystemExit(f"Different file with the same name: {conflict_members[0][1]}. "
                                 "Rename one of them, or use --on-conflict rename.")
            members = conflict_members + plain
            i = 2
            while True:
                cand = []
                for _, rel, _ in members:
                    folder, name = (rel.rsplit("/", 1) if "/" in rel else ("", rel))
                    stem, rest = split_stem(name)
                    new = f"{stem} ({i}){rest}"
                    cand.append(f"{folder}/{new}" if folder else new)
                if all(fold(c) not in taken for c in cand):
                    break
                i += 1
            for (k, rel, size), c in zip(members, cand):
                note = "renamed: a different file has this name"
                if k in D and same_picture(src / rel, dst / D[k][0], ph):
                    note = "renamed: same picture as " + D[k][0] + " but different metadata"
                actions.append(("move", rel, c, note))
                taken.add(fold(c))
        else:
            for k, rel, size in plain:
                actions.append(("move", rel, rel, ""))
                taken.add(k)
    # Same content at a different path
    dupes = []
    for a in actions:
        if a[0] != "move":
            continue
        rel = a[1]
        size = S[fold(rel)][1]
        for drel in d_sizes.get(size, []):
            if fold(rel) != fold(drel) and h(src / rel) == h(dst / drel):
                dupes.append((rel, drel))
                break
    if dedupe == "remove":
        dup_src = {r: d for r, d in dupes}
        new = []
        for a in actions:
            if a[0] == "move" and a[1] in dup_src and not a[1].startswith("_takeout-metadata/"):
                d = dup_src[a[1]]
                # Only across different months: copies in two albums of one month are deliberate.
                if a[1].split("/")[0] != d.split("/")[0] and a[1].split("/")[0] >= d.split("/")[0]:
                    new.append(("set aside", a[1], f"{PENDING_DIR}/merge-{src.name}/{a[1]}", f"same content as {d}"))
                    continue
            new.append(a)
        actions = new
    same_pics = find_same_pictures(src, dst, D, actions, dupes, ph, picture_check, ui)
    if same_pics:
        actions = [(a[0], a[1], a[2], same_pics[a[1]]) if a[0] == "move" and a[1] in same_pics else a
                   for a in actions]
    if ph.failed:
        ui.warn(f"Could not compare picture data with exiftool ({ph.failed}); "
                "files with the same picture but different metadata are not flagged.")
    return actions, dupes, h


def find_same_pictures(src, dst, D, actions, dupes, ph, picture_check, ui):
    """Incoming files whose picture data matches a destination file at a different path.

    Same-path clashes are handled while planning. Here the incoming file and the destination file
    have different bytes (identical files are already in `dupes`) but the same ImageDataHash: the
    same photo with different metadata, often moved to another month because its date differs.
    `name` compares only files with the same name (ignoring folder and a ' (N)' counter);
    `all` reads the picture data of every photo and video in both libraries.
    Returns {source relpath: note}.
    """
    if picture_check == "off":
        return {}
    identical = {r for r, _ in dupes}
    cands = [a for a in actions
             if a[0] == "move" and "same picture" not in a[3] and a[1] not in identical and is_media(a[1])]
    if not cands:
        return {}
    d_media = [rel for rel, _ in D.values() if is_media(rel)]
    pairs = []          # (incoming action, [destination candidates])
    if picture_check == "all":
        pairs = [(a, d_media) for a in cands]
    else:
        by_name = collections.defaultdict(list)
        for rel in d_media:
            by_name[base_key(rel)].append(rel)
        pairs = [(a, by_name[base_key(a[1])]) for a in cands if base_key(a[1]) in by_name]
    if not pairs:
        return {}
    ui.say("Comparing picture data to find the same picture with different metadata...")
    ph.prime([src / a[1] for a, _ in pairs], ui, "incoming pictures read")
    pairs = [(a, ds) for a, ds in pairs if ph(src / a[1]) is not None]
    d_needed = d_media if picture_check == "all" else sorted({d for _, ds in pairs for d in ds})
    ph.prime([dst / d for d in d_needed], ui, "destination pictures read")
    index = collections.defaultdict(list)
    for d in d_needed:
        hv = ph(dst / d)
        if hv is not None:
            index[hv].append(d)
    out = {}
    for a, ds in pairs:
        hv = ph(src / a[1])
        match = [d for d in index.get(hv, []) if fold(d) != fold(a[1])]
        if not match:
            continue
        twin = sorted(match)[0]
        note = f"same picture as {twin} but different metadata"
        out[a[1]] = f"{a[3]}; {note}" if a[3] else note
    return out


def run(src: Path, dst: Path, ui: UI, apply=False, copy=False, on_conflict="rename", dedupe="report", work=None,
        picture_check="name"):
    ui.heading("Step 8: Merge libraries")
    if not src.is_dir() or not dst.is_dir():
        raise SystemExit("Both --source and --dest must be existing folders.")
    if src == dst or str(dst).startswith(str(src) + os.sep) or str(src).startswith(str(dst) + os.sep):
        raise SystemExit("The two libraries must be separate folders, not inside each other.")
    if not copy and not same_drive(src, dst):
        raise SystemExit("The libraries are on different drives. Use --copy.")
    work = work or dst.parent / f"merge {src.name} into {dst.name}.work"
    work.mkdir(parents=True, exist_ok=True)
    logf = open(work / f"merge-{now_stamp().replace(':', '').replace(' ', '-')}.log", "a", encoding="utf-8")
    ui.logf = logf
    ui.say(f"Source (emptied): {src}")
    ui.say(f"Destination:      {dst}")
    actions, dupes, h = plan_merge(src, dst, on_conflict, dedupe, ui, picture_check)
    moves = [a for a in actions if a[0] == "move"]
    renamed = [a for a in moves if a[1] != a[2]]
    aside = [a for a in actions if a[0] == "set aside"]
    write_csv(work / "merge_plan.csv", ["action", "from", "to", "note"], actions)
    ui.say(f"To move: {len(moves):,} ({len(renamed):,} renamed because a different file has the same name)")
    ui.say(f"Identical, set aside: {len(aside):,}")
    ui.say(f"Same content at a different path: {len(dupes):,} ({'set aside where later' if dedupe == 'remove' else 'listed only'})")
    if picture_check != "off":
        n_pic = len([a for a in actions if "same picture as" in a[3]])
        ui.say(f"Same picture, different metadata: {n_pic:,} (both kept, listed in the report)")
    ui.say(f"Plan: {work / 'merge_plan.csv'}")
    if not actions:
        ui.say("Nothing to merge.")
        return True
    if not ui.confirm("Proceed with the merge?", apply):
        ui.say("Preview only: nothing was changed. Run with --apply.")
        return None
    errors = []
    done_rows = []
    for i, (act, s_rel, d_rel, note) in enumerate(actions, 1):
        sp, dp = src / s_rel, dst / d_rel
        try:
            if copy:
                if act == "move":
                    dp.parent.mkdir(parents=True, exist_ok=True)
                    if dp.exists():
                        raise FileExistsError(f"{dp} exists")
                    shutil.copy2(sp, dp)
                    if sha256_file(dp) != h(sp):
                        os.remove(dp)
                        raise IOError("copy did not match")
            else:
                safe_move(sp, dp)
            done_rows.append((act, s_rel, d_rel, note))
        except Exception as e:
            errors.append(f"{s_rel}: {e}")
        ui.progress(i, len(actions), "merged")
    write_csv(work / "merge_done.csv", ["action", "from", "to", "note"], done_rows)
    lines = ["# Merge report", "", f"Source: `{src}`", f"Destination: `{dst}`", "",
             f"- Moved{' (copied)' if copy else ''}: {len([r for r in done_rows if r[0] == 'move']):,}",
             f"- Renamed: {len([r for r in done_rows if r[0] == 'move' and r[1] != r[2]]):,}",
             f"- Set aside in {PENDING_DIR}/merge-{src.name}/: {len([r for r in done_rows if r[0] == 'set aside']):,}",
             f"- Problems: {len(errors):,}", ""]
    same_pic = [r for r in done_rows if "same picture as" in r[3]]
    if same_pic:
        lines += [f"## Same picture, different metadata ({len(same_pic)})", "",
                  "Both kept. Usually the same photo with different album keywords, dates or edits; "
                  "delete one if you like.", ""]
        lines += [f"- {r[2]}: {r[3][r[3].index('same picture as'):]}" for r in same_pic] + [""]
    if dupes:
        lines += [f"## Same content at different paths ({len(dupes)})", ""] + [f"- {a}  =  {b}" for a, b in dupes] + [""]
    if errors:
        lines += ["## Problems", ""] + [f"- {e}" for e in errors]
    (work / "merge_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not copy:
        for root, dirs, files in os.walk(src, topdown=False):
            for f in files:
                if f.startswith("._"):
                    try:
                        os.remove(os.path.join(root, f))
                    except OSError:
                        pass
            try:
                if Path(root) != src and not os.listdir(root):
                    os.rmdir(root)
            except OSError:
                pass
    for line in lines[5:9]:
        ui.say(line)
    ui.say(f"Report: {work / 'merge_report.md'}")
    if not errors and not copy:
        ui.say(f"When you are happy with the result, run with --finish to delete the set-aside identical files.")
    return not errors


def finish(src: Path, dst: Path, ui: UI, apply=False, work=None):
    """Delete set-aside identical files after re-checking each one."""
    work = work or dst.parent / f"merge {src.name} into {dst.name}.work"
    rows = [r for r in read_csv(work / "merge_done.csv") if r["action"] == "set aside"]
    ui.heading("Step 8: Finish the merge")
    ui.say(f"{len(rows):,} set-aside files to delete after re-checking.")
    if not ui.confirm("Delete them?", apply):
        ui.say("Preview only. Run with --finish --apply.")
        return
    removed = kept = 0
    for r in rows:
        p = dst / r["to"]
        note = r["note"]
        twin = note[len("identical to "):] if note.startswith("identical to ") else note[len("same content as "):]
        q = dst / twin
        if p.exists() and q.exists() and sha256_file(p) == sha256_file(q):
            os.remove(p)
            removed += 1
        elif p.exists():
            kept += 1
            ui.warn(f"Kept {r['to']}: could not confirm its twin {twin}")
    for root, dirs, files in os.walk(dst / PENDING_DIR, topdown=False):
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    try:
        if src.exists() and not any(src.iterdir()):
            src.rmdir()
    except OSError:
        pass
    ui.say(f"Deleted {removed:,}; kept {kept:,}.")


def main():
    p = argparse.ArgumentParser(description="Step 8: merge one organized library into another.")
    p.add_argument("--source", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--copy", action="store_true", help="Copy instead of move (libraries on different drives).")
    p.add_argument("--on-conflict", choices=["rename", "stop"], default="rename")
    p.add_argument("--dedupe-across-paths", choices=["report", "remove"], default="report")
    p.add_argument("--same-picture-check", choices=["name", "all", "off"], default="name",
                   help="Find the same picture with different metadata at another path: compare files with the "
                        "same name (name), every photo and video (all, slow), or skip (off).")
    p.add_argument("--finish", action="store_true", help="Delete set-aside identical files from an earlier merge.")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--interactive", action="store_true")
    a = p.parse_args()
    ui = UI(interactive=a.interactive, verbose=a.verbose)
    src = Path(clean_dropped_path(a.source)).resolve()
    dst = Path(clean_dropped_path(a.dest)).resolve()
    if a.finish:
        finish(src, dst, ui, a.apply)
        return
    ok = run(src, dst, ui, a.apply, a.copy, a.on_conflict, a.dedupe_across_paths,
             picture_check=a.same_picture_check)
    raise SystemExit(0 if ok in (True, None) else 1)


if __name__ == "__main__":
    run_main(main)
