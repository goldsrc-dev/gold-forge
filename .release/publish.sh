#!/usr/bin/env bash
# Run in the directory containing the two archives downloaded from the build jobs.
set -euo pipefail

windows="gold-forge-$TAG-windows-x86_64.zip"
linux="gold-forge-$TAG-linux-x86_64.tar.gz"
sha256sum "$windows" "$linux" > SHA256SUMS

gh release create "$TAG" --repo "$GITHUB_REPOSITORY" --verify-tag --prerelease \
    --notes-file - "$windows" "$linux" SHA256SUMS <<< "${RELEASE_NOTES:?Missing PSR release notes}"
