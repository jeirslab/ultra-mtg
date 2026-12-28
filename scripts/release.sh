#!/usr/bin/env bash
# release.sh [rev]: a GitHub release for what was just deployed, its notes the commit subjects since the last release (LAB-59).
# Run it after a deploy. Rerunnable: a rev that already has a release tag is left alone. DRY=1 prints the notes only.
set -euo pipefail
rev=$(git rev-parse "${1:-origin/main}")
git fetch -q --tags origin
if tag=$(git describe --tags --exact-match --match 'v20*' "$rev" 2>/dev/null); then echo "$rev is already $tag"; exit 0; fi
prev=$(git describe --tags --abbrev=0 --match 'v20*' "$rev" 2>/dev/null || true)
tag=v$(TZ=America/Los_Angeles date +%Y.%m.%d); n=1
while git rev-parse -q --verify "refs/tags/$tag" >/dev/null; do n=$((n + 1)); tag=v$(TZ=America/Los_Angeles date +%Y.%m.%d).$n; done
notes=$(git log --no-merges --format='- %s' -n 100 ${prev:+"$prev.."}"$rev")
[ -n "${DRY:-}" ] && { printf '%s (since %s)\n%s\n' "$tag" "${prev:-the start}" "$notes"; exit 0; }
git tag "$tag" "$rev" && git push -q origin "refs/tags/$tag"
gh release create "$tag" --verify-tag --title "$tag" --notes "Changes since ${prev:-the start}:

$notes"
