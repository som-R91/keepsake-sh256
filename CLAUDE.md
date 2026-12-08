# CLAUDE.md

Context for AI assistants (and humans) working on Keepsake. Read this first.

## What Keepsake is

A guided, verified clean-up tool for photo library exports. Today it handles Google Photos Takeout: it writes the JSON sidecar metadata into the media files with exiftool, organizes files into `YYYY-MM/Album/` folders, verifies everything, then cleans up. It can also merge organized libraries. Long-term goal: a full photo management app with a GUI and more sources (see `docs/roadmap.md`).

## Non-negotiable principles

1. **Never lose a photo.** Nothing is deleted until a full verification passes (Step 6), and deletes re-check the twin first.
2. **Preview by default.** Steps change nothing without `--apply` or an explicit yes in the guided tool.
3. **Fill gaps, never overwrite** existing file metadata, except where the user decided otherwise in Step 3 or chose `--policy json`.
4. **Check every write.** After exiftool writes, compare `ImageDataHash` (SHA-256) before and after, the motion-photo trailer hash, every pre-existing tag, and read back each written value. On any failure, restore the `_original` backup.
5. **Cross-platform, standard library only.** Python 3.9+ on macOS, Windows and Linux. No third-party Python packages (Windows needs `tzdata` for zoneinfo; the tool says so). exiftool 12.60+ is the only external tool.
6. **exFAT-aware.** Compare names case-insensitively with NFC normalization (`common.fold`). Never overwrite on a name clash; rename with ` (2)`. Ignore `._*` AppleDouble files.

## Layout

```
keepsake/            the package
  __main__.py        guided tool: python3 -m keepsake
  common.py          settings, manifest (SQLite), prompts (UI), exiftool wrapper (-stay_open), date/GPS helpers
  s0_zips.py         Step 0: compare library against Takeout zips (central directory; optional CRC)
  s1_inventory.py    Step 1: walk, match JSON, checksum, read dates/GPS, group duplicates, resolve dates
  s2_albums.py       Step 2: albums.csv keep/drop/rename
  s3_conflicts.py    Step 3: conflicts.csv (date and location disagreements, suggested decision)
  s4_embed.py        Step 4: plan writes, exiftool write, per-file checks, restore on failure
  s5_organize.py     Step 5: build plan, name clashes, multi-album choice (copy/none/alias/lnk/choose), move
  s6_verify.py       Step 6: completeness, placement, picture data, metadata, copies, duplicates, pairs
  s7_cleanup.py      Step 7: JSON to _takeout-metadata/<export>/, file_map.csv, delete set-asides, ._ files
  s8_merge.py        Step 8: merge two organized libraries; --finish deletes verified set-asides
steps/NN_*.py        thin wrappers to run one step with options
tests/               make_fixture.py builds a fake Takeout; test_pipeline.py runs everything
docs/guide.md        user guide (keep in sync with the code's options)
scripts/make_release.sh   builds dist/keepsake-<version>.zip with git archive
local/               gitignored personal notes (never commit)
```

## Key concepts

- **Work folder** `<library>.work/` holds `settings.json` (user answers), `manifest.sqlite`, CSVs the user edits, reports and logs.
- **Manifest tables:** `media` (one row per path), `groups` (one row per unique content, by SHA-256; `keeper_relpath` is the copy that gets written and moved), `placements` (extra album copies or links), `setaside` (duplicates moved to `_pending-delete/`), `readcache` (resumable hashing and metadata reads), `state` (step status).
- **Only the keeper is written to.** Duplicates stay byte-identical to the original; clean-up compares them with the group's original SHA-256.
- **Partners:** Live Photo videos, Pixel `.MP` files and edited copies have `primary_relpath` and take the original's JSON and date, so they land in the same folder.
- **Dates:** the file's own date (with offset) first, else JSON `photoTakenTime` (UTC) converted to the time zone setting. Month folders use the local date.
- **Folder types:** a top-level folder with `metadata.json` is an album; names in `special_folders` stay at the root; names ending in a year are year folders.

## Commands

```
python3 -m unittest discover -s tests -v     # needs exiftool and ffmpeg
python3 tests/make_fixture.py /tmp/fake       # fake library at /tmp/fake/Google Photos
python3 -m keepsake                           # guided tool
PTK_FORCE_TTY=1 python3 -m keepsake < answers.txt   # drive the guided tool from a file in tests
scripts/make_release.sh                       # dist/keepsake-<version>.zip
```

## Conventions

- Python 3.9 compatible: `from __future__ import annotations`; no `match`, no `X | Y` at runtime.
- User-facing text: plain, short, specific. Every step prints a summary and writes a Markdown report.
- New options go in three places: the step's `main()`, `DEFAULTS` in `common.py` if persisted, and `docs/guide.md`.
- Bump `VERSION` in `keepsake/common.py` and add a `CHANGELOG.md` entry for each release; tag `vX.Y.Z`.

## Status and known gaps (0.1.0)

- Tested end to end on Linux with the fake library. Not yet run on a real library, macOS or Windows.
- Finder aliases (`osascript`) and Windows `.lnk` (PowerShell) are untested.
- exiftool structural tags that legitimately change on video writes are ignored in the diff (`IGNORE_TAGS` in `s4_embed.py`); real HEIC files may reveal more. Prefer adding narrowly to that list over loosening the check.
- Merge finds "same picture, different metadata" at other paths only among files with the same name by default; `--same-picture-check all` compares every photo and video but reads all picture data.

## Decisions log

- Default for photos in several albums is chosen after showing the extra space; real copies are the cross-platform option on exFAT (no links work on both macOS and Windows).
- JSON files are kept (not zipped) under `_takeout-metadata/<export name>/` with `file_map.csv`, because views, URLs, upload times and comments have no standard place in a file.
- A guided interactive tool is the main entry point; step scripts remain for power users and automation.
- Name: Keepsake (no "takeout", room to grow into a general photo manager).
