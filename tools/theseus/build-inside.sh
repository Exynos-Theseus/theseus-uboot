#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
#
# Runs inside the build container (started by tools/theseus/build.sh) on a
# clean copy of the source in $WORK/src.  For every configuration: defconfig,
# build, default environment, verifier, packaging, and optionally the mutation
# tests; then the unmodified board configurations as control builds that the
# verifiers must reject.  Results go to /out/<configuration>/.
#
# Usage: build-inside.sh [--mutations] [--control] CONFIG...
set -euo pipefail
WORK=${WORK:-/work}
SRC=$WORK/src
T=$SRC/tools/theseus
MUTATIONS=0 CONTROL=0 CONFIGS=()
for a in "$@"; do
	case $a in
	--mutations) MUTATIONS=1 ;;
	--control) CONTROL=1 ;;
	*) CONFIGS+=("$a") ;;
	esac
done
: "${SOURCE_DATE_EPOCH:?}"
export SOURCE_DATE_EPOCH TZ=UTC LC_ALL=C.UTF-8 LANG=C.UTF-8
JOBS=${JOBS:-$(nproc)}
export JOBS

um() { local b=$1; shift; make -C "$SRC" O="$b" CROSS_COMPILE=arm-linux-gnueabihf- -j"$JOBS" "$@" </dev/null; }

build() {	# build <defconfig> <build dir> <log>
	um "$2" "$1" >"$3" 2>&1 && um "$2" all >>"$3" 2>&1 && um "$2" u-boot-initial-env >>"$3" 2>&1
}

status=0
for c in "${CONFIGS[@]}"; do
	[ -f "$SRC/configs/${c}_defconfig" ] || { echo "ERROR: no configs/${c}_defconfig" >&2; exit 2; }
	B=$WORK/build/$c O=/out/$c
	rm -rf "$B" "$O"; mkdir -p "$B" "$O"
	echo "== $c"
	build "${c}_defconfig" "$B" "$O/build.log" || { tail -30 "$O/build.log" >&2; exit 1; }
	cp "$B/u-boot.bin" "$B/u-boot.dtb" "$B/u-boot-initial-env" "$O/"
	cp "$B/.config" "$O/u-boot.config"
	files=(u-boot.bin u-boot.dtb u-boot-initial-env u-boot.config)
	if grep -qx 'CONFIG_THESEUS_I9100=y' "$B/.config"; then
		variant=${c#theseus_i9100_}
		python3 -I "$T/verify_i9100.py" "$SRC" "$B" "$O/verify.md" --variant "$variant" || status=1
		pkg=theseus-uboot-i9100-${variant//_/-}-KERNEL.tar.md5
		python3 -I "$T/odin_pack.py" kernel "$O/u-boot.bin" "$O/$pkg"
		files+=("$pkg")
		if [ "$MUTATIONS" = 1 ] && [ "$variant" = android_ab -o "$variant" = emmc ]; then
			bash "$T/mutate.sh" "$SRC" "$B" "$O" "$variant" || status=1
		fi
	elif grep -qx 'CONFIG_THESEUS_T03G=y' "$B/.config"; then
		python3 -I "$T/verify_t03g.py" "$SRC" "$B" "$O/verify.md" || status=1
		python3 -I "$T/odin_pack.py" bootimg "$O/u-boot.bin" "$O/recovery.img"
		python3 -I "$T/odin_pack.py" recovery "$O/recovery.img" "$O/theseus-uboot-t03g-RECOVERY.tar.md5"
		files+=(recovery.img theseus-uboot-t03g-RECOVERY.tar.md5)
		if [ "$MUTATIONS" = 1 ]; then
			python3 -I "$T/verify_t03g.py" "$SRC" "$B" "$O/mutations.md" --mutations || status=1
		fi
	else
		echo "ERROR: $c is not an Exynos Theseus configuration" >&2; exit 2
	fi
	(cd "$O" && sha256sum "${files[@]}" > SHA256SUMS && cat SHA256SUMS)
done

if [ "$CONTROL" = 1 ]; then
	# The same tree with the Exynos Theseus options off must fail the verifiers.
	for pair in trats:verify_i9100.py trats2:verify_t03g.py; do
		board=${pair%%:*} v=${pair#*:}
		B=$WORK/build/control-$board O=/out/control-$board
		rm -rf "$B" "$O"; mkdir -p "$B" "$O"
		echo "== control: ${board}_defconfig"
		build "${board}_defconfig" "$B" "$O/build.log" || { tail -30 "$O/build.log" >&2; exit 1; }
		if python3 -I "$T/$v" "$SRC" "$B" "$O/verify.md" --expect-fail; then
			echo "control ${board}: rejected as expected"
		else
			echo "ERROR: control ${board} passed the verifier" >&2; status=1
		fi
	done
fi

{
	echo "SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH"
	arm-linux-gnueabihf-gcc --version | head -1
	arm-linux-gnueabihf-ld --version | head -1
	python3 --version
	dtc --version
	[ ! -f /etc/theseus-packages.txt ] || { echo; echo "# packages"; cat /etc/theseus-packages.txt; }
} > /out/build-info.txt
exit $status
