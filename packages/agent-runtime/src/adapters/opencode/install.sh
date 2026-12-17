#!/bin/sh
set -eu
arch=$1
destination=$2
root=$(CDPATH="" cd -- "$(dirname -- "$0")" && pwd)
release=$(awk -v arch="$arch" '$1 == arch {print $2, $3, $4}' "$root/sources.lock")
if [ -z "$release" ]; then
    echo "Unsupported OpenCode architecture: $arch" >&2
    exit 1
fi
read -r version sha url <<MANIFEST
$release
MANIFEST
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
download_helper=${GITHUB_DOWNLOAD_SCRIPT:-"$root/../../../../../scripts/github-download.sh"}
sh "$download_helper" "$url" "$sha" "$archive"
mkdir -p "$destination/bin"
tar -xzf "$archive" -C "$destination/bin" opencode
chmod 755 "$destination/bin/opencode"
"$destination/bin/opencode" --version | grep -Fx "opencode v$version"
