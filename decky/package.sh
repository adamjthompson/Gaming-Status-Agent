#!/usr/bin/env bash
# Builds the frontend and packages the plugin the way Decky installs it:
#   decky/out/gaming-status-decky-<version>.zip
#     gaming-status/{dist/index.js, main.py, plugin.json, package.json, LICENSE, README.md, py_modules/}
# py_modules/ is put together here: the Linux agent's files from ../linux, plus
# the packages in requirements-vendor.txt, since Decky doesn't install Python
# dependencies.
# Install it on a Deck from Decky's Settings > Developer > Install Plugin from ZIP.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
cd "$here"

AGENT_FILES=(gsa_linux.py gsa_server.py gsa_emulators.py gsa_epic.py)
# Decky Loader's embedded Python. psutil's abi3 wheel works on any CPython 3.6+,
# paho-mqtt is pure Python, and websockets falls back to pure Python if its
# compiled part doesn't load, so this only steers pip's wheel selection.
PYTHON_VERSION="3.11"

version="$(node -p 'require("./package.json").version')"
# pnpm pinned exactly, like the lockfile it installs from.
# package.json has the same version, for Dependabot: change them together.
npx -y pnpm@9.15.9 install --frozen-lockfile
npx -y pnpm@9.15.9 run typecheck
npx -y pnpm@9.15.9 run build

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
pkg="$stage/gaming-status"
mkdir -p "$pkg/dist"
cp dist/index.js "$pkg/dist/"
cp main.py plugin.json package.json LICENSE README.md "$pkg/"

# Exact versions and hashes (see that file): pip refuses any other download.
python3 -m pip install --quiet --target "$pkg/py_modules" --no-compile --no-deps \
  --require-hashes -r requirements-vendor.txt \
  --only-binary=:all: --platform manylinux2014_x86_64 \
  --implementation cp --python-version "$PYTHON_VERSION"
rm -rf "$pkg/py_modules"/bin "$pkg/py_modules"/*.dist-info/RECORD
for file in "${AGENT_FILES[@]}"; do
  cp "../linux/$file" "$pkg/py_modules/"
done
find "$pkg" \( -name '__pycache__' -o -name '.DS_Store' \) -exec rm -rf {} +

mkdir -p out
zip="$here/out/gaming-status-decky-$version.zip"
rm -f "$zip"
(cd "$stage" && zip -qr "$zip" gaming-status)
echo "$zip"
