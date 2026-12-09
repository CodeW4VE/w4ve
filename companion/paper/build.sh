#!/bin/sh
# Builds w4ve-companion-paper.jar against the libraries a Paper server already has.
#   companion/paper/build.sh /path/to/server/libraries [out-dir]
# Any Paper 1.20+ server unpacks paper-api and what it needs (adventure, bungee chat) there.
# Java 17 bytecode, so it loads on every server that runs 1.20 or newer.
set -eu
LIBS="$1"
CP="$(find "$LIBS" -name '*.jar' | tr '\n' ':')"
OUT="${2:-$(dirname "$0")/build}"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/classes" "$OUT"
javac --release 17 -nowarn -cp "$CP" -d "$WORK/classes" $(find "$HERE/src" -name '*.java')
cp "$HERE/resources/plugin.yml" "$WORK/classes/"
(cd "$WORK/classes" && jar --create --file "$OUT/w4ve-companion-paper.jar" .)
echo "$OUT/w4ve-companion-paper.jar"
