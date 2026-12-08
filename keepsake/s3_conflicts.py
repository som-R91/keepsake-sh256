"""Step 3: list where the JSON and the file disagree about date or location, and record decisions."""
from __future__ import annotations

import datetime as dt

from .common import (base_parser, make_ctx, run_main, read_csv, write_csv, parse_offset, haversine_m, get_zone)

STEP = "3-conflicts"
HEADER = ["file", "field", "file_value", "json_value", "difference", "likely_cause", "suggested", "decision"]
CHOICES = ("file", "json", "skip")


def file_instant(m, tz):
    d = dt.datetime.strptime(m["file_dt"], "%Y:%m:%d %H:%M:%S")
    off = parse_offset(m["file_off"]) if m["file_off"] else None
    if off is not None:
        return d.replace(tzinfo=dt.timezone(off))
    return d.replace(tzinfo=tz)


def fmt_diff(sec: float) -> str:
    sec = abs(sec)
    if sec < 3600:
        return f"{sec / 60:.0f} min"
    if sec < 86400 * 2:
        return f"{sec / 3600:.1f} h"
    return f"{sec / 86400:.1f} days"


def find_conflicts(ctx):
    tz = ctx.tz
    tol = float(ctx.get("time_tolerance"))
    gtol = float(ctx.get("gps_tolerance"))
    rows = ctx.db.execute("""SELECT m.* FROM media m JOIN groups g ON g.keeper_relpath = m.relpath
                             WHERE m.primary_relpath IS NULL""").fetchall()
    out = []
    for m in rows:
        if m["file_dt"] and m["json_ts"]:
            fi = file_instant(m, tz)
            ji = dt.datetime.fromtimestamp(m["json_ts"], dt.timezone.utc)
            diff = (ji - fi).total_seconds()
            limit = max(tol, (m["duration"] or 0) + 5) if m["kind"] == "video" else tol
            if abs(diff) > limit:
                quarter = round(diff / 900) * 900
                if quarter != 0 and abs(diff - quarter) <= limit and abs(diff) <= 14 * 3600 + limit:
                    cause, sug = "Time zone", "file"
                else:
                    cause, sug = "Edited in Google Photos", "json"
                jl = ji.astimezone(tz)
                out.append({"file": m["relpath"], "field": "date",
                            "file_value": f"{m['file_dt']}{m['file_off'] or ''}",
                            "json_value": jl.strftime("%Y:%m:%d %H:%M:%S") + jl.strftime("%z")[:3] + ":" + jl.strftime("%z")[3:],
                            "difference": fmt_diff(diff), "likely_cause": cause, "suggested": sug})
        if m["file_lat"] is not None and m["json_lat"] is not None:
            dist = haversine_m(m["file_lat"], m["file_lon"], m["json_lat"], m["json_lon"])
            if dist > gtol:
                edited = (m["json_lat_exif"] is not None and
                          haversine_m(m["file_lat"], m["file_lon"], m["json_lat_exif"], m["json_lon_exif"]) <= gtol)
                cause, sug = ("Edited in Google Photos", "json") if edited else ("Different location data", "file")
                out.append({"file": m["relpath"], "field": "location",
                            "file_value": f"{m['file_lat']:.6f}, {m['file_lon']:.6f}",
                            "json_value": f"{m['json_lat']:.6f}, {m['json_lon']:.6f}",
                            "difference": f"{dist / 1000:.2f} km" if dist >= 1000 else f"{dist:.0f} m",
                            "likely_cause": cause, "suggested": sug})
    return out


def run(ctx, default_decision=None):
    ui = ctx.ui
    ui.heading("Step 3: Conflicts between the JSON and the files")
    ctx.require("1-inventory", "Step 1 (inventory)")
    rows = find_conflicts(ctx)
    prev = {(r["file"], r["field"]): (r.get("decision") or "").strip().lower() for r in read_csv(ctx.work / "conflicts.csv")}
    for r in rows:
        r["decision"] = prev.get((r["file"], r["field"]), "")
        if r["decision"] not in CHOICES:
            r["decision"] = ""
        if not r["decision"] and default_decision:
            r["decision"] = r["suggested"] if default_decision == "suggested" else default_decision
    path = ctx.work / "conflicts.csv"
    if not rows:
        write_csv(path, HEADER, [])
        ui.say("No conflicts: wherever both have a value, the file and the JSON agree.")
        ctx.mark(STEP, "done", "0 conflicts")
        return rows
    open_rows = [r for r in rows if not r["decision"]]
    ui.say(f"{len(rows)} conflict{'s' if len(rows) != 1 else ''}, {len(open_rows)} without a decision.")
    if ui.interactive and open_rows:
        apply_all = None
        for i, r in enumerate(open_rows, 1):
            if apply_all:
                r["decision"] = r["suggested"] if apply_all == "suggested" else apply_all
                continue
            ui.say("")
            ui.say(f"[{i}/{len(open_rows)}] {r['file']}  ({r['field']})")
            ui.say(f"      File: {r['file_value']}")
            ui.say(f"      JSON: {r['json_value']}   {r['difference']} apart; likely cause: {r['likely_cause']}")
            sug = "the file's" if r["suggested"] == "file" else "the JSON"
            choice = ui.choose("  What should be written?", [
                ("file", "Keep the file's value"), ("json", "Use the JSON value"), ("skip", "Skip (change nothing)"),
                ("all-suggested", f"Use the suggested value for this and all remaining (here: {sug})"),
                ("all-file", "Keep the file's value for this and all remaining"),
                ("all-json", "Use the JSON value for this and all remaining"),
                ("stop", "Stop here and decide the rest later")], default=r["suggested"])
            if choice == "stop":
                break
            if choice.startswith("all-"):
                apply_all = choice[4:]
                r["decision"] = r["suggested"] if apply_all == "suggested" else apply_all
            else:
                r["decision"] = choice
        write_csv(path, HEADER, [[r[h] for h in HEADER] for r in rows])
    else:
        write_csv(path, HEADER, [[r[h] for h in HEADER] for r in rows])
    still = sum(1 for r in rows if not r["decision"])
    if still:
        ui.say(f"{still} conflicts still need a decision. Fill the 'decision' column in {path}")
        ui.say("with file, json or skip, or run with --default-decision suggested|file|json.")
        ctx.mark(STEP, "needs decisions", f"{len(rows)} conflicts, {still} undecided")
    else:
        ui.say(f"All {len(rows)} conflict{'s' if len(rows) != 1 else ''} decided. Saved to {path}")
        ctx.mark(STEP, "done", f"{len(rows)} conflicts decided")
    return rows


def decisions(ctx):
    """(relpath, field) -> decision, for decided rows."""
    return {(r["file"], r["field"]): r["decision"].strip().lower() for r in read_csv(ctx.work / "conflicts.csv")
            if (r.get("decision") or "").strip().lower() in CHOICES}


def main():
    p = base_parser("Step 3: review conflicts between the JSON and the files.")
    p.add_argument("--time-tolerance", type=float, help="Seconds apart before dates count as a conflict (60).")
    p.add_argument("--gps-tolerance", type=float, help="Meters apart before locations count as a conflict (50).")
    p.add_argument("--default-decision", choices=["suggested", "file", "json", "skip"],
                   help="Fill every empty decision with this.")
    a = p.parse_args()
    ctx = make_ctx(a, STEP, {"time_tolerance": a.time_tolerance, "gps_tolerance": a.gps_tolerance})
    try:
        run(ctx, a.default_decision)
    finally:
        ctx.close()


if __name__ == "__main__":
    run_main(main)
