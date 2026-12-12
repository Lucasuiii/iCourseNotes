#!/bin/bash
# Usage: bash tools/package.sh path/to/iCourseNotes.app output-directory
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="$1"
out="$2"
test "$(basename "$app")" = iCourseNotes.app
test -x "$app/Contents/Resources/engine/python/bin/python3"
codesign --verify --deep --strict "$app"
version=$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")
base="iCourseNotes-macOS-$version-arm64"
mkdir -p "$out"
test ! -e "$out/SHA256SUMS.txt"
test ! -e "$out/SHA256SUMS.sig"
test ! -e "$out/$base.zip"
test ! -e "$out/$base.dmg"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
ditto "$app" "$stage/iCourseNotes.app"
ln -s /Applications "$stage/Applications"
cp "$here/INSTALL.txt" "$stage/安装说明.txt"
pub="$(plutil -extract UpdatePublicKey raw "$app/Contents/Info.plist" 2>/dev/null)" || pub=""
ditto -c -k --sequesterRsrc --keepParent "$app" "$out/$base.zip"
hdiutil create -quiet -volname "iCourseNotes $version" -srcfolder "$stage" -format UDZO "$out/$base.dmg"
hdiutil verify -quiet "$out/$base.dmg"
cd "$out"
shasum -a 256 "$base.zip" "$base.dmg" > SHA256SUMS.txt
if [[ -n "$pub" ]]; then
  swift "$here/sign_updates.swift" sign "$pub" "$PWD"
fi
