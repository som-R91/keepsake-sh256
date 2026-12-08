# Contributing to Keepsake

Thanks for helping. Keepsake handles people's irreplaceable photos, so the bar is: **never lose a file**.

## Ways to help

- **Report a bug.** Include your system, Python and exiftool versions (`exiftool -ver`), the step, and the relevant report from the work folder. Remove personal information first.
- **Share an export layout.** For a source we don't support yet, describe its folder structure and metadata files, or attach a tiny sample with personal data removed.
- **Test on your system.** macOS and Windows results on real libraries are especially welcome.
- **Send code.** Open an issue first for anything large.

## Development

```
git clone <your fork>
cd keepsake
python3 -m unittest discover -s tests -v      # needs exiftool and ffmpeg
```

Rules for code changes:

1. Python 3.9+, standard library only, working on macOS, Windows and Linux.
2. Anything that changes files must preview by default and be checked afterwards.
3. Never delete anything that hasn't been verified to have an identical copy.
4. Compare file names case-insensitively (`keepsake.common.fold`): exFAT and Windows ignore case.
5. Add or update a test in `tests/test_pipeline.py`, and document new options in `docs/guide.md`.

`CLAUDE.md` describes the architecture in more detail.

## Releases

1. Update `VERSION` in `keepsake/common.py` and `CHANGELOG.md`.
2. Commit, then `git tag vX.Y.Z && git push --tags`.
3. The release workflow builds `keepsake-X.Y.Z.zip` and attaches it to the GitHub release.
