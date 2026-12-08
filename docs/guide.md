# Keepsake guide

Keepsake turns a Google Takeout photo export into a clean library: metadata written into each photo and video, one folder per month, albums kept as subfolders, and the JSON files moved out of the way. The guided tool asks each decision from a list, and nothing changes until you confirm. Nothing is deleted until a verification step has passed.

Run it once per export, then use [Step 8](#step-8-merge-organized-libraries) to merge finished libraries into one.

- [The end result](#the-end-result)
- [Quick start](#quick-start)
- [Before you start](#before-you-start)
- [The workflow at a glance](#the-workflow-at-a-glance)
- Steps [0](#step-0-check-the-library-against-the-takeout-zips) · [1](#step-1-inventory) · [2](#step-2-review-the-albums) · [3](#step-3-review-conflicts) · [4](#step-4-write-the-metadata-into-the-files) · [5](#step-5-organize-into-month-and-album-folders) · [6](#step-6-verify) · [7](#step-7-clean-up) · [8](#step-8-merge-organized-libraries)
- [Notes and troubleshooting](#notes-and-troubleshooting)

## The end result

```
Photos (organized)/
  2025-10/
    Vermont Trip 2025/
      PXL_20251012_174500698.jpg
    PXL_20251003_101500123.jpg          (not in any album)
  2025-11/
    Vermont Trip 2025/                  (same album, next month)
  2024-12/
    IMG_1392_MP.JPG
    IMG_1392_MP.MP4                     (Live Photo halves stay together)
  Archive/
  Trash/
  Failed Videos/
  _takeout-metadata/
    2026-12-08 Google Photos/           (original JSON files, one folder per export)
```

- Month folders are named `YYYY-MM`, using the local date the photo was taken.
- An album becomes a subfolder inside each month it covers.
- A photo in no album, or only in albums you dropped, sits directly in its month folder.
- Archive, Trash and Failed Videos stay at the root.
- Each photo is stored once. A photo in two albums can get a real copy, a shortcut, or nothing in its second album: you choose after seeing the extra space copies would take.
- Album names are written into each file as keywords.
- `_takeout-metadata/` keeps every original JSON file, including fields with no place inside a photo: view counts, Google URLs, upload times and shared-album comments.

### Safety rules every step follows

1. **Preview by default.** Without `--apply` (or a "yes" in the guided tool) a step only reports what it would do.
2. **Fill gaps, never overwrite.** Metadata already in a file is kept. Disagreements go to you (Step 3).
3. **Check every write.** The picture or video data must be byte-identical afterwards, and every written value must read back correctly. A failed file is restored.
4. **Move, then delete last.** Files are moved on the same drive. Duplicates, JSON files and `._` files are removed only in Step 7, after Step 6 passes.
5. **Logs for everything.** Every run writes a log and a report to the work folder.

## Quick start

1. Install Python 3 and exiftool ([Before you start](#before-you-start)).
2. Put the Keepsake folder on the same drive as your photos.
3. Start the tool:
   - macOS: double-click `Start.command`. The first time, right-click it and choose **Open**.
   - Windows: double-click `Start.bat`.
   - Any system: `python3 -m keepsake`.
4. Choose **Process a library** or **Merge two finished libraries**.
5. Drag the library folder into the window and press Enter.
6. Answer the questions. Enter accepts the default shown in [brackets].

| Step | It asks you |
| --- | --- |
| 0. Zip check | Whether you have the Takeout zips to check against, and where they are |
| 1. Inventory | Time zone and which folders stay at the root |
| 2. Albums | Album numbers to drop or rename, from a numbered list with sizes and dates |
| 3. Conflicts | For each disagreement: keep the file's value, use the JSON's, or skip, with "same for all remaining" choices |
| 4. Metadata | Whether to test on 20 files first, then whether to run on all |
| 5. Organize | The destination folder, then copies or shortcuts for files in several albums, after showing the extra space |
| 6. Verify | Full check or quick check |
| 7. Clean up | Delete, or move to a folder you delete yourself later |

Progress is saved in the work folder: start the tool again and it offers to continue. Press Ctrl+C to stop at any time. To repeat a run with saved answers and no questions: `python3 -m keepsake --library PATH --yes`.

## Before you start

You need Python 3.9 or later and exiftool 12.60 or later. Keepsake uses only Python's standard library. On Windows, also run `python -m pip install tzdata` once for time zone data. The guided tool finds exiftool on your PATH, or an unpacked exiftool folder placed beside the Keepsake folder.

**macOS:** run `python3 --version` in Terminal (accept the offer to install developer tools if shown), then `brew install exiftool` or the installer from [exiftool.org](https://exiftool.org). Check with `exiftool -ver`.

**Windows:** install Python from [python.org](https://www.python.org/downloads/) with **Add python.exe to PATH** ticked. Download the Windows exiftool zip from [exiftool.org](https://exiftool.org), rename `exiftool(-k).exe` to `exiftool.exe`, keep it with its `exiftool_files` folder, and put both on your PATH (or pass `--exiftool PATH`). On Windows, type `python` where this guide says `python3`.

### Where things live

| Folder | What it holds | Example |
| --- | --- | --- |
| Keepsake | The downloaded tool. Keep it outside every library. | `/Volumes/Photos/keepsake` |
| Library | A merged Takeout export, the input. | `/Volumes/Photos/Takeout/Google Photos` |
| Destination | The organized library. Must be on the **same drive**, so files are moved, not copied. | `/Volumes/Photos/Photos (organized)` |
| Work folder | Inventory database, CSV files you edit, reports and logs. Created automatically. | `/Volumes/Photos/Takeout/Google Photos.work` |

### Options every step accepts

| Option | Default | What it does |
| --- | --- | --- |
| `--library PATH` | required | The library being processed. |
| `--work PATH` | `<library>.work` | The work folder. |
| `--apply` | off | Make the changes. Without it, only preview. |
| `--exiftool PATH` | `exiftool` | A specific exiftool. |
| `--tz ZONE` | `America/Toronto` | Time zone for files that carry none. |
| `--jobs N` | 4 | Files processed in parallel. Use 2 for slow USB drives. |
| `--limit N` | none | Process only the first N files. |
| `--verbose` | off | Print every file. |
| `--interactive` | off | Ask instead of failing when a decision is missing. |

### Notes for exFAT drives

- exFAT treats `IMG_1.JPG` and `img_1.jpg` as the same name. Keepsake compares names without regard to case and renames instead of overwriting.
- macOS writes a hidden `._` file beside each file on exFAT. They hold no photo data. Step 7 removes them; `dot_clean -m <folder>` does too.
- exFAT has no links that work on both macOS and Windows, which is why a real copy is the default for photos in a second album.
- Leave at least 10 GB free: writing metadata needs room for one temporary copy of the largest video.

## The workflow at a glance

| Step | Script | Changes your files? | Produces |
| --- | --- | --- | --- |
| 0 | `steps/00_check_zips.py` | No (unless `--restore`) | `zip_check_report.md` |
| 1 | `steps/01_inventory.py` | No | `manifest.sqlite`, `inventory_report.md`, `unmatched.csv` |
| 2 | `steps/02_albums.py` | No | `albums.csv` |
| 3 | `steps/03_conflicts.py` | No | `conflicts.csv` |
| 4 | `steps/04_embed.py` | Metadata only | `embed_report.md` |
| 5 | `steps/05_organize.py` | Moves files | the organized library, `organize_plan.csv` |
| 6 | `steps/06_verify.py` | No | `verify_report.md` |
| 7 | `steps/07_cleanup.py` | Removes duplicates, JSON, `._` files | `_takeout-metadata/`, `cleanup_report.md` |
| 8 | `steps/08_merge.py` | Moves files between libraries | `merge_report.md` |

Every step picks up where it stopped if run again.

## Step 0: Check the library against the Takeout zips

Proves your merged folder holds every file from every zip, unchanged, by reading each zip's built-in file list. Nothing is extracted. Skip it if you never merged zips by hand.

Download the zips again before the Takeout links expire, and stop your browser from extracting them (Safari: **Settings → General**, untick **Open "safe" files after downloading**). If space is short, check one or two zips at a time.

```
python3 steps/00_check_zips.py --library "/Volumes/Photos/Takeout/Google Photos" --zips ~/Downloads/takeout-*.zip
```

| Option | Default | What it does |
| --- | --- | --- |
| `--zips FILES` | required | Zip files; wildcards work. |
| `--prefix PATH` | detected | The folder inside the zip matching your library, e.g. `Takeout/Google Photos/`. |
| `--crc` | off | Also checksum every file (about 1 hour per 100 GB). |
| `--restore` | off | With `--apply`, extract missing or different files. Different files are saved as `name (from zip).ext`, never over the existing one. |

The report lists **matched**, **missing**, **different** (usually an exFAT upper/lower-case clash) and **extra** files.

## Step 1: Inventory

Pairs every photo and video with its JSON, works out the date taken, and finds duplicates. It changes nothing. Progress is saved as it goes.

```
python3 steps/01_inventory.py --library "/Volumes/Photos/Takeout/Google Photos"
```

| Option | Default | What it does |
| --- | --- | --- |
| `--date-source` | `file-first` | `file-first` prefers the file's own date; `json-first` prefers the JSON (which holds edits made in Google Photos). |
| `--special-folders` | `Archive,Trash,Failed Videos` | Folders kept at the root. Add localized names, e.g. `Archiv`. |
| `--no-hash` | off | Skip checksums (duplicates then judged by name and size). Not recommended. |
| `--export-name` | date + folder name | Label for this export inside `_takeout-metadata/`. |

**How files are matched to JSON**, in order: exact name (`photo.jpg.supplemental-metadata.json`); shortened JSON names (`.supplemental-metad.json`, `.suppl.json`); numbered copies (`photo(1).jpg` ↔ `photo.jpg.supplemental-metadata(1).json`); edited copies (`-edited`, `-EFFECTS-edited`) use the original's JSON; Live Photo and motion video halves (`IMG_1306_MP.MP4`, Pixel `.MP`) use their photo's JSON; finally the `title` field inside the JSON.

**How the date is chosen:** the file's own date taken (with its time zone when present); for videos, the creation date (stored in UTC, converted to `--tz`); then the JSON `photoTakenTime` (UTC, converted to `--tz`). Folders use the **local** date, so a photo taken at 11:30 pm on 31 January stays in January.

`inventory_report.md` lists totals, how files were matched, and anything needing attention: media without JSON, JSON without media (`unmatched.csv`), files without a date, unreadable files, and non-photo files (left where they are).

## Step 2: Review the albums

Writes `albums.csv`, where you mark which albums to keep. Dropping an album never deletes a photo.

```
python3 steps/02_albums.py --library "..." [--drop "Album name"] [--rename "Old=New"] [--use-folder-names]
```

Columns: `folder`, `title` (the real title from `metadata.json`; empty for photos shared directly with people), `files`, `photos`, `videos`, `first_date`, `last_date`, `months`, `only_here` (photos found in no other folder), `action` (`keep` or `drop`), `name` (the folder name to use). Edit the file and run again: your edits are kept. Characters that macOS or Windows refuse in folder names are replaced with `_`.

## Step 3: Review conflicts

Lists every photo where the JSON and the file disagree about when or where it was taken. Usually this means you edited the date or location in Google Photos.

```
python3 steps/03_conflicts.py --library "..." [--default-decision suggested|file|json|skip]
```

| Option | Default | Conflict when |
| --- | --- | --- |
| `--time-tolerance SECONDS` | 60 (videos: their length + 5) | Dates are further apart than this. |
| `--gps-tolerance METERS` | 50 | Locations are further apart than this. |

`conflicts.csv` columns: `file`, `field`, `file_value`, `json_value`, `difference`, `likely_cause`, `suggested`, `decision`. Fill `decision` with `file`, `json` or `skip`. Likely causes: **Time zone** (whole hours apart; the file is usually right), **Edited in Google Photos** (the JSON is usually right), **Different location data**. A value missing from the file is not a conflict: Step 4 fills it.

## Step 4: Write the metadata into the files

Writes the JSON's date, location, description, people and favourite flag into each file with exiftool, and checks every file. Only missing values are added, plus your Step 3 decisions. Test first:

```
python3 steps/04_embed.py --library "..." --limit 20 --apply
python3 steps/04_embed.py --library "..." --apply
```

| JSON field | Photos | Videos |
| --- | --- | --- |
| `photoTakenTime` | EXIF date taken, digitized date and time zone offsets (plus XMP date for PNG/WebP) | QuickTime creation date (UTC) and Apple's local creation date with time zone |
| `geoData` | EXIF GPS latitude, longitude, altitude | GPS coordinates (Apple and Android tags) |
| `description` | Image description and XMP description | Description (Apple and XMP) |
| `people` | XMP "person in image" | kept in `_takeout-metadata/` |
| `favorited` | XMP rating 5 | XMP rating 5 |
| Album names | XMP keywords | XMP keywords |
| Views, URL, upload time, origin | kept in `_takeout-metadata/` | same |

Files written: JPEG, HEIC/HEIF, PNG, WebP, DNG, TIFF, AVIF, MP4, MOV, M4V, 3GP. Others (GIF, Pixel `.MP`, RAW) get nothing written; their JSON is kept.

| Option | Default | What it does |
| --- | --- | --- |
| `--policy` | `fill` | `fill` adds only missing values (plus Step 3 decisions); `json` writes every JSON value over the file's. |
| `--people` / `--no-people` | on | Write people's names. |
| `--album-keywords` / `--no-album-keywords` | on | Write kept album names as keywords. |
| `--favorites-rating N` | 5 | Rating for favourites; 0 turns it off. |
| `--keep-backups` | off | Keep exiftool's `_original` copies until Step 7 (needs as much free space as the library). |
| `--only PATTERN` | all | Only matching paths, e.g. `"*/Photos from 2024/*"`. |
| `--retry-failed` | off | Only files that failed last time. |

**Checked after each file:** the picture or video data is byte-identical (exiftool's `ImageDataHash`); a motion photo's embedded video is byte-identical; every tag that was in the file before reads the same afterwards (this covers panorama and 360 data); each written value reads back correctly. Any failure restores the original.

## Step 5: Organize into month and album folders

Moves every file into the new layout. Duplicate copies are set aside in `_pending-delete/`, not deleted.

```
python3 steps/05_organize.py --library "..." --dest "/Volumes/Photos/Photos (organized)"
python3 steps/05_organize.py --library "..." --apply
```

| Option | Default | What it does |
| --- | --- | --- |
| `--dest PATH` | `<library> (organized)` | The organized library; same drive. An existing one is fine. |
| `--month-format` | `%Y-%m` | `%Y/%Y-%m` gives year folders with month folders inside. |
| `--album-links` | asked | What goes in a file's other kept albums (below). |
| `--copy-under SIZE` | none | With `choose`: copy files smaller than SIZE, e.g. `50MB`. |
| `--rest VALUE` | none | With `choose`: `copy`, `none`, `alias` or `lnk` (`link` accepted) for rows still empty. |
| `--special-folders` | from Step 1 | Folders kept at the root. |
| `--on-name-clash` | `rename` | `rename` adds ` (2)` to the incoming file and its Live Photo partner; `stop` halts. |

### Photos in more than one album

The file goes into the first kept album alphabetically. Before anything moves, the preview shows how many files are in several albums and the extra space copies would take:

```
Files in more than one kept album: 23 (4 videos, 19 photos)
Extra space if every one is copied: 3.4 GB (27 copies)
  Videos: 3.3 GB   Photos: 0.1 GB
  Largest: PXL_20250510_194107233.mp4 (1.2 GB); files over 100 MB: 3
```

| `--album-links` | Result | Opens on |
| --- | --- | --- |
| `copy` | A real copy in every other album | everything |
| `none` | Nothing; album names stay in the keywords | apps that read keywords |
| `alias` | Finder aliases (made only when running on macOS) | macOS |
| `lnk` | Windows shortcuts (made only when running on Windows) | Windows |
| `choose` | File by file in `multi_album.csv` (largest first) | per file |

With `choose`, fill the `action` column of `multi_album.csv`. If rows are still empty, the guided tool shows how many are left and how much space copying them would take, then asks once for all of them (or lets you stop and edit). Deliberate copies are never removed as duplicates.

## Step 6: Verify

Proves the organized library is complete and correct before anything is deleted.

```
python3 steps/06_verify.py --library "..." [--quick] [--sample N]
```

Checks: **completeness** (every unique file is in the destination, nothing left behind), **placement** (right month and album), **picture data** (unchanged since Step 4, or identical to the original if untouched), **metadata** (written values still present), **album copies**, **set-aside duplicates** (identical to the original), **pairs** (Live Photo halves together) and **motion photos**. `--quick` skips re-reading whole files. The report ends with **PASSED** or **FAILED**; Step 7 needs a full PASSED.

## Step 7: Clean up

```
python3 steps/07_cleanup.py --library "..." [--quarantine PATH] [--keep-dot-files] --apply
```

1. Moves every JSON file into `<dest>/_takeout-metadata/<export name>/`, keeping its folder structure.
2. Writes `file_map.csv` there (original path → JSON → new path), plus a copy of the manifest and every report.
3. Deletes the set-aside duplicates, each after confirming its twin.
4. Deletes `._` files, leftover exiftool backups and empty folders.

`--quarantine PATH` moves items there instead of deleting. On an external drive, deleting is permanent.

## Step 8: Merge organized libraries

Combines two organized libraries without losing any distinct file.

```
python3 steps/08_merge.py --source "/Volumes/Photos/Library 2 (organized)" --dest "/Volumes/Photos/Photos (organized)"
python3 steps/08_merge.py ... --apply
python3 steps/08_merge.py ... --finish --apply
```

| Situation | Action |
| --- | --- |
| Path free in the destination | Moved. |
| Same path, identical content | Kept once; the incoming copy is set aside. |
| Same path, different content | Both kept; the incoming file and its Live Photo partner get ` (2)`. The report says when only the metadata differs. |
| Name differs only in upper/lower case | Treated as the same path. |
| Same content at a different path | Both kept and listed, or set aside with `--dedupe-across-paths remove` (incoming copy in a later month only). |
| Same picture, different metadata, at a different path | Both kept; listed in the report. Found by comparing the picture data only (exiftool `ImageDataHash`), so it catches a photo whose date or album keywords differ and that landed in another month or folder. |

| Option | Default | What it does |
| --- | --- | --- |
| `--copy` | off | Copy and checksum instead of moving (different drives). |
| `--on-conflict` | `rename` | `stop` halts at the first conflict. |
| `--dedupe-across-paths` | `report` | `report` or `remove`. |
| `--same-picture-check` | `name` | How to look for the same picture with different metadata at another path: `name` compares files with the same name (ignoring the folder and a ` (2)` counter), `all` reads the picture data of every photo and video in both libraries (slow on a large library), `off` skips it. |
| `--finish` | off | Re-check each set-aside file byte for byte against its twin, delete it, and remove the empty source. |

**Why not plain rsync?** When the same path holds different content, rsync replaces it (or skips it with `--ignore-existing`, and deleting the source then loses it). And rsync doesn't know that exFAT and Windows ignore case, so `IMG_1.JPG` arriving over `img_1.jpg` overwrites it. If you use rsync anyway: `rsync -rt --checksum --dry-run --itemize-changes SRC/ DEST/` to preview, and `--backup --backup-dir=DEST/_merge-replaced` to keep anything replaced.

## Notes and troubleshooting

- **exiftool and data loss.** exiftool rewrites only metadata and never re-encodes. Lost data almost always comes from how it is run: overwriting camera dates with UTC times, wiping whole metadata blocks, or no backups. Keepsake only adds tags and checks every file.
- **Motion photos (`.MP.jpg`).** The video sits after the end of the JPEG. exiftool keeps it, and Step 4 checksums it before and after. Keepsake never rebuilds the XMP block, which would break playback in Google Photos.
- **Live Photos.** Apple links the halves by an ID inside both files; Keepsake keeps them together and never touches that ID.
- **Time zones.** Google stores times in UTC. Files with their own time zone use it; the rest use `--tz`. For a library shot mostly elsewhere, use that zone for Steps 1 to 4.
- **Windows: "Unknown time zone".** Run `python -m pip install tzdata`.
- **A step stopped part-way.** Run it again; finished files are skipped.
