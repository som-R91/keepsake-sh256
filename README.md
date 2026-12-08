# Keepsake

**Guided, verified clean-up for your photo library exports.**

Keepsake turns a messy photo export into a clean library you own: the metadata written back into every photo and video, everything sorted into `YYYY-MM/Album/` folders, and nothing deleted until every file has been checked.

It starts with Google Photos Takeout, which scatters your dates, locations and descriptions across thousands of separate JSON files. More sources are on the way: see [Compatibility](#compatibility).

[**Download the latest release**](../../releases/latest) · [Guide](docs/guide.md) · [Roadmap](docs/roadmap.md) · [Changelog](CHANGELOG.md)

---

## Why Keepsake

- **Nothing changes until you say yes.** Every step shows a preview first, and the guided tool asks before touching a file.
- **Nothing is deleted until it's proven safe.** Duplicates and JSON files are only removed after a full verification passes.
- **Every write is checked.** After writing metadata, Keepsake confirms the picture or video data is byte-identical to before, motion photos still hold their video, and every other tag is unchanged. Any file that fails is restored automatically.
- **Your camera's data comes first.** Values already in a file are kept. When the export disagrees with the file, for example a date you edited in Google Photos, you decide.
- **Albums survive.** Albums become folders, and album names are written into each file as keywords, so they survive any move.
- **Libraries merge without loss.** Combine several exports: identical files are kept once, and different files that share a name are both kept.

## What you get

```
Photos (organized)/
  2025-10/
    Vermont Trip 2025/
      PXL_20251012_174500698.jpg
    PXL_20251003_101500123.jpg          (not in any album)
  2024-12/
    IMG_1392_MP.JPG
    IMG_1392_MP.MP4                     (Live Photo halves stay together)
  Archive/
  Trash/
  _takeout-metadata/                    (the original JSON files, kept for reference)
```

## Quick start

1. **Install Python 3.9+ and exiftool 12.60+**
   - macOS: Python comes with the developer tools (`python3 --version` offers to install them). For exiftool, run `brew install exiftool` or use the installer from [exiftool.org](https://exiftool.org).
   - Windows: Python from [python.org](https://www.python.org/downloads/) (tick **Add python.exe to PATH**), then run `python -m pip install tzdata`. exiftool comes from [exiftool.org](https://exiftool.org); rename `exiftool(-k).exe` to `exiftool.exe`.
2. **[Download Keepsake](../../releases/latest)** and unzip it onto the same drive as your photos.
3. **Start it:**
   - macOS: double-click `Start.command`. The first time, right-click it and choose **Open**.
   - Windows: double-click `Start.bat`.
   - Any system: `python3 -m keepsake`.
4. **Drag in your export folder** (for example `Takeout/Google Photos`) and answer the questions.

The guided tool walks through inventory, albums, conflicts, writing metadata, organizing, verifying and cleaning up. It saves progress, so you can stop at any point and pick up later. Each step can also run on its own with options; see the [guide](docs/guide.md).

## Compatibility

### Photo sources

| Source | Status | Notes |
| --- | --- | --- |
| Google Photos (Google Takeout) | ✅ Supported | JSON metadata, albums, Archive and Trash, Live Photos, Pixel motion photos, edited copies |
| Apple iCloud Photos ("Request a copy of your data") | 🔜 Coming soon | Reads Apple's `Photo Details.csv` and album lists |
| Apple Photos library on a Mac (`.photoslibrary`) | 🔜 Coming soon | Albums, captions, keywords and favourites from the library |
| Amazon Photos | 🔜 Coming soon | |
| Microsoft OneDrive | 🔜 Coming soon | |
| Facebook and Instagram downloads | 🔜 Coming soon | |
| Phone, camera and plain folders | 🔜 Coming soon | |

Want a source sooner? [Open an issue](../../issues) and share how its export is laid out.

### Systems

| System | Status |
| --- | --- |
| macOS | ⚠️ Expected to work; real-world testing in progress |
| Windows | ⚠️ Expected to work; real-world testing in progress |
| Linux | ✅ Automated tests pass |

### File types

| Type | Metadata written | Organized |
| --- | --- | --- |
| JPEG, HEIC/HEIF, PNG, WebP, DNG, TIFF, AVIF | ✅ | ✅ |
| MP4, MOV, M4V, 3GP | ✅ | ✅ |
| GIF, Pixel `.MP`, RAW formats, other video | Kept in `_takeout-metadata/` | ✅ |

## Is it safe?

Keepsake was built around one rule: your photos come out the other side complete. It uses [exiftool](https://exiftool.org), which only rewrites metadata and never re-encodes pictures, and Keepsake checks every file it writes. Even so, **keep a backup** (or the original export zips) until you have looked through the result. The [guide](docs/guide.md) explains exactly what each step does.

## Download

- [Latest release](../../releases/latest): the zip under **Assets**.
- [All releases](../../releases)

To build a package yourself: `scripts/make_release.sh` creates `dist/keepsake-<version>.zip`.

## Contributing

Bug reports, export samples (with personal data removed), and code are all welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Keepsake is not affiliated with Google or Apple. Google Photos and iCloud are trademarks of their owners.
