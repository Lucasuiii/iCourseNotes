#!/bin/bash
# Build iCourseNotes.app into the project root (next to work/ and outputs/).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
APP="${1:-$ROOT/iCourseNotes.app}"
LICENSE_ROOT="${ICOURSE_LICENSE_ROOT:-$ROOT}"
if [[ ! -f "$LICENSE_ROOT/LICENSE" && -z "${ICOURSE_LICENSE_ROOT:-}" ]]; then
  LICENSE_ROOT="$(/usr/bin/plutil -extract path raw -o - "$ROOT/work/local-runtime/active-source.json")"
fi
BUILD="$HERE/.build"
RENDERER="$ROOT/frontend/js/render.js"
test -f "$RENDERER"

cd "$HERE"
swift build -c release --arch arm64
BIN="$(swift build -c release --arch arm64 --show-bin-path)/ICourseNotes"

ICONSET="$BUILD/AppIcon.iconset"
rm -rf "$ICONSET"
swiftc -O tools/make_icon.swift -o "$BUILD/make_icon"
"$BUILD/make_icon" "$ICONSET"
if ! iconutil -c icns "$ICONSET" -o "$BUILD/AppIcon.icns"; then
  cp "$ROOT/iCourseNotes.app/Contents/Resources/AppIcon.icns" "$BUILD/AppIcon.icns"
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/ICourseNotes"
swiftc -O -target arm64-apple-macosx14.0 tools/otp_prompt.swift -o "$APP/Contents/MacOS/ICourseOTP"
strip -S -x "$APP/Contents/MacOS/ICourseOTP"
codesign --force --sign - "$APP/Contents/MacOS/ICourseOTP"
# Drop debug symbols: they record the builder's source paths (including the user name).
strip -S -x "$APP/Contents/MacOS/ICourseNotes"
cp "$BUILD/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
cp "$LICENSE_ROOT/LICENSE" "$APP/Contents/Resources/LICENSE"
cp "$LICENSE_ROOT/docs/upstream-permission.md" "$APP/Contents/Resources/UPSTREAM.md"
cp -R "$HERE/web" "$APP/Contents/Resources/web"
cp "$RENDERER" "$APP/Contents/Resources/web/render.js"
cp "$ROOT/frontend/js/retrieval.js" "$ROOT/frontend/js/annotation-links.js" "$ROOT/frontend/js/annotations.js" "$ROOT/frontend/css/annotations.css" "$APP/Contents/Resources/web/"
sed -e 's|../../frontend/js/|./|g' -e 's|../../frontend/css/|./|g' \
    "$HERE/web/note.html" > "$APP/Contents/Resources/web/note.html"
mkdir -p "$APP/Contents/Resources/bridge/templates" "$APP/Contents/Resources/scripts/local_history"
cp "$HERE/bridge/"*.py "$APP/Contents/Resources/bridge/"
cp "$HERE/bridge/templates/"*.py "$APP/Contents/Resources/bridge/templates/"
cp "$ROOT/scripts/local_history/"{annotations,annotation_sync,title_sync}.py "$APP/Contents/Resources/scripts/local_history/"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>iCourseNotes</string>
  <key>CFBundleDisplayName</key><string>iCourseNotes</string>
  <key>CFBundleIdentifier</key><string>io.github.lucasuiii.icoursenotes</string>
  <key>CFBundleExecutable</key><string>ICourseNotes</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>2.0.0</string>
  <key>CFBundleVersion</key><string>22</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.education</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>iCourseNotes 本机识别与笔记</string>
</dict>
</plist>
PLIST
if [[ "${ICOURSE_SIGN_UPDATES:-0}" == 1 ]]; then
  /usr/bin/plutil -insert UpdatePublicKey -string "$(cat "$HERE/tools/update-public-key.txt")" "$APP/Contents/Info.plist"
fi
if [[ "${ICOURSE_THIN_BUILD:-0}" != 1 ]]; then
  python3 "$HERE/tools/bundle_engine.py" "$APP/Contents/Resources/engine"
fi
codesign --force --deep --sign - "$APP" >/dev/null
echo "Built: $APP"
