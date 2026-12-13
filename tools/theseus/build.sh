#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
#
# Build Exynos Theseus U-Boot configurations reproducibly in the pinned
# container (tools/theseus/Dockerfile) and check them.
#
# Usage: tools/theseus/build.sh [-o DIR] [--mutations] [--control] [--worktree] CONFIG...
#   CONFIG       a configuration without "_defconfig", e.g. theseus_i9100_emmc,
#                or "all" for every configs/theseus_*_defconfig
#   -o DIR       output directory (default: out-theseus in the current directory)
#   --mutations  also run the mutation tests of the verifiers
#   --control    also build trats_defconfig and trats2_defconfig and check that
#                the verifiers reject them
#   --worktree   build the tracked files of the working tree instead of HEAD
#                (for development; release builds use HEAD)
# Environment:
#   SOURCE_DATE_EPOCH  build time stamp (default 1794572882, the value the
#                      released binaries were built with)
#   DOCKER             container tool (default docker)
#   JOBS               parallel jobs inside the container
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
OUT=$PWD/out-theseus
INSIDE_ARGS=() CONFIGS=() WORKTREE=0
while [ $# -gt 0 ]; do
	case $1 in
	-o) OUT=$2; shift ;;
	--mutations|--control) INSIDE_ARGS+=("$1") ;;
	--worktree) WORKTREE=1 ;;
	-h|--help) sed -n '6,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
	-*) echo "unknown option $1" >&2; exit 2 ;;
	all) for f in "$REPO"/configs/theseus_*_defconfig; do f=${f##*/}; CONFIGS+=("${f%_defconfig}"); done ;;
	*) CONFIGS+=("$1") ;;
	esac
	shift
done
[ ${#CONFIGS[@]} -gt 0 ] || { echo "usage: $0 [-o DIR] [--mutations] [--control] [--worktree] CONFIG..." >&2; exit 2; }
DOCKER=${DOCKER:-docker}
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1794572882}

sha256() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi; }
# The image is named after the Dockerfile's instructions; comments do not
# change the image and are left out.
TAG=theseus-uboot-build:$(grep -v '^[[:space:]]*#' "$REPO/tools/theseus/Dockerfile" | sha256 | cut -c1-12)
if ! "$DOCKER" image inspect "$TAG" >/dev/null 2>&1; then
	"$DOCKER" build --platform linux/arm64 -t "$TAG" -f "$REPO/tools/theseus/Dockerfile" "$REPO/tools/theseus"
fi

mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
if [ "$WORKTREE" = 1 ]; then
	src() { (cd "$REPO" && git ls-files -z | COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf -); }
	echo "building the working tree (not a release build)"
else
	src() { git -C "$REPO" archive --format=tar HEAD; }
	echo "building $(git -C "$REPO" rev-parse HEAD)"
fi
src | "$DOCKER" run --rm -i --platform linux/arm64 --network none \
	--user "$(id -u):$(id -g)" -e WORK=/tmp/work -e SOURCE_DATE_EPOCH ${JOBS:+-e JOBS="$JOBS"} \
	-v "$OUT":/out "$TAG" \
	bash -c 'mkdir -p "$WORK/src" && tar -xf - -C "$WORK/src" && exec bash "$WORK/src/tools/theseus/build-inside.sh" "$@"' \
	build-inside ${INSIDE_ARGS[@]+"${INSIDE_ARGS[@]}"} "${CONFIGS[@]}"
