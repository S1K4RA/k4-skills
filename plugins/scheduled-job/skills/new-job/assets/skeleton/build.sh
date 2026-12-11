#!/usr/bin/env bash
# Tests, builds __APP__ for the server (__GOOS__/amd64) and assembles the
# server folder:
#
#   ./build.sh 1.0.0          -> publish/__APP__/  (copy it as-is to __INSTALL_DIR__)
#   ./build.sh                version "dev"
#
# publish/__APP__/ has exactly the server layout: everything under server/
# (scheduler registration, SETUP.txt, tools/) plus the binary, the example
# config, the README and the SQL scripts in db/.
set -euo pipefail
cd "$(dirname "$0")"

version="${1:-dev}"
if [[ "$version" != "dev" && ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "version must look like 1.2.3, got '$version'" >&2
  exit 2
fi

echo "== tests"
go vet ./...
go test ./...

out=publish/__APP__
echo "== assemble $out"
rm -rf "$out"
mkdir -p "$out/db"
cp -R server/. "$out/"
cp __APP__.example.json README.md "$out/"
cp db/*.sql "$out/db/" 2>/dev/null || true

echo "== build __APP____EXE__ $version (__GOOS__/amd64)"
GOOS=__GOOS__ GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-X main.version=$version" -o "$out/__APP____EXE__" ./cmd/__APP__

echo
echo "version : $version"
sum() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi; }
echo "sha256  : $(sum "$out/__APP____EXE__" | cut -d' ' -f1)"
echo "folder  : $(pwd)/$out   (copy to the server: __INSTALL_DIR__)"
(cd publish && find __APP__ -type f | sort | sed 's/^/  /')
