# Roadmap

Keepsake starts as a command-line tool for Google Takeout and grows into a photo library manager. Order is a plan, not a promise.

## Now: 0.x (command line)

- [x] Google Takeout: inventory, albums, conflicts, metadata, organize, verify, clean up, merge
- [x] Guided interactive tool with resume
- [ ] Real-world testing on macOS and Windows (HEIC, iPhone and Pixel videos)
- [ ] Finder alias and Windows shortcut creation tested on their systems
- [ ] Merge: detect the same picture with different metadata across different paths (not only same-path clashes)

## Next: more sources

The pipeline already separates reading a source (steps 0 to 3) from everything after it (steps 4 to 8). Each new source is a reader that fills the same inventory.

- [ ] Apple iCloud Photos data copy (privacy.apple.com): `Photo Details.csv` for dates, favourites and hidden or deleted flags; `Albums/*.csv` for albums
- [ ] Apple Photos library on a Mac (`.photoslibrary`): albums, captions, keywords, people and favourites from the library database
- [ ] Plain folders from phones and cameras (dates from the files; folders as albums, optionally)
- [ ] Amazon Photos, Microsoft OneDrive
- [ ] Facebook and Instagram downloads (metadata in JSON, like Takeout)

## Later: the app

- [ ] Packaged downloads (no Python install needed)
- [ ] Desktop GUI: browse the library, review albums and conflicts visually, run steps with progress
- [ ] Ongoing library management: import new photos, find duplicates, edit metadata
