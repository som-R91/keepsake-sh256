#!/bin/bash
# Build dist/keepsake-<version>.zip from the current commit (git archive respects .gitattributes export-ignore).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=$(python3 -c "import re;print(re.search(r'VERSION = \"([^\"]+)\"', open('keepsake/common.py').read()).group(1))")
mkdir -p dist
git archive --format=zip --prefix="keepsake-${VERSION}/" -o "dist/keepsake-${VERSION}.zip" HEAD
echo "dist/keepsake-${VERSION}.zip"
