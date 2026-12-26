#!/bin/bash
# Run on the maintainer's Mac after verifying the CI artifact and its commit.
set -euo pipefail
[[ $# == 2 ]] || { echo "usage: $0 installer.exe new-output-directory" >&2; exit 2; }
root=$(cd "$(dirname "$0")/../.." && pwd)
version=$(node -e '
  const fs = require("node:fs");
  const dir = process.argv[1];
  const {version} = require(dir + "/package.json");
  const cargo = fs.readFileSync(dir + "/src-tauri/Cargo.toml","utf8");
  if (!/^\d+\.\d+\.\d+$/.test(version) ||
      require(dir + "/src-tauri/tauri.conf.json").version !== version ||
      cargo.match(/^version = "([^"]+)"/m)?.[1] !== version) throw Error("Version mismatch");
  console.log(version);
' "$root/windows-tauri")
name="iCourseNotes-Windows-$version-x64-setup.exe"
case "$(basename "$1")" in
  "iCourseNotes Desktop_${version}_x64-setup.exe"|"iCourseNotes_${version}_x64-setup.exe"|"$name") ;;
  *) echo "Expected the x64 installer for $version" >&2; exit 1 ;;
esac
[[ -f "$1" && ! -L "$1" && ! -e "$2" && ! -L "$2" ]] || exit 1
[[ $(head -c 2 "$1") == MZ ]] || { echo "Invalid Windows installer" >&2; exit 1; }
stage=$(mktemp -d "$2.tmp.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cp "$1" "$stage/$name"
(cd "$stage" && shasum -a 256 "$name" > SHA256SUMS.txt)
tools="$root/macos-app/tools"
swift "$tools/sign_updates.swift" sign "$(cat "$tools/update-public-key.txt")" "$stage"
mv "$stage" "$2"
trap - EXIT
