#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
#
# Mutation tests for the GT-I9100 write guards.  Each mutation breaks one
# condition of a guard in the source (or in the build's .config), rebuilds a
# copy of the build directory incrementally, and runs verify_i9100.py, which
# must then fail on the expected check.  A mutation that is not caught, is
# caught by the wrong check, or does not build fails the whole run.  The
# source is restored and checked against its sha256 at the end; the restored
# tree must build to the same u-boot.bin and pass again.
#
# Usage: mutate.sh SRC BUILD REPORT_DIR VARIANT
#   VARIANT: android_ab or emmc (the configurations with a write path)
set -euo pipefail
SRC=$1 TB=$2 REP=$3 VAR=$4
HERE=$(cd "$(dirname "$0")" && pwd)
VERIFY=$HERE/verify_i9100.py
JOBS=${JOBS:-$(nproc)}
MB=$TB-mutation
UM() { make -C "$SRC" O="$MB" CROSS_COMPILE=arm-linux-gnueabihf- -j"$JOBS" "$@" </dev/null; }
case $VAR in android_ab|emmc) ;; *) echo "mutate.sh: no mutations for $VAR" >&2; exit 2 ;; esac

FILES=(drivers/mmc/theseus_misc_write.c boot/android_ab.c board/samsung/trats/trats.c
       boot/bootmeth_android.c cmd/theseus_emmc.c board/samsung/common/board.c)
BK=$(mktemp -d)
for f in "${FILES[@]}"; do mkdir -p "$BK/$(dirname "$f")"; cp -p "$SRC/$f" "$BK/$f"; done
(cd "$SRC" && sha256sum "${FILES[@]}") > "$BK/SHA256SUMS"
# Restore without keeping time stamps, so that make rebuilds what the last
# mutation changed instead of keeping its objects.
restore() {
	for f in "${FILES[@]}"; do cmp -s "$BK/$f" "$SRC/$f" || cp "$BK/$f" "$SRC/$f"; done
	[ ! -f "$BK/dot-config" ] || cmp -s "$BK/dot-config" "$MB/.config" || cp "$BK/dot-config" "$MB/.config"
}
trap restore EXIT
rm -rf "$MB"; cp -a "$TB" "$MB"
cp -p "$MB/.config" "$BK/dot-config"
python3 -I "$VERIFY" "$SRC" "$MB" "$REP/mutation-baseline.md" --variant "$VAR" >/dev/null \
	|| { echo "ERROR: the unmutated copy does not pass the verifier" >&2; exit 1; }

# id|file|old|new (\n and \t expanded by printf %b)|what it breaks|text the failed check must contain
# "@config" as the file mutates the build's .config (the boot command).
MUTATIONS=(
'offset0|drivers/mmc/theseus_misc_write.c|#define THESEUS_MISC_AB_SECTOR\t4\t|#define THESEUS_MISC_AB_SECTOR\t0\t|allowed sector moved to the start of misc (the BCB)|the offset is 4 sectors'
'offset5|drivers/mmc/theseus_misc_write.c|#define THESEUS_MISC_AB_SECTOR\t4\t|#define THESEUS_MISC_AB_SECTOR\t5\t|allowed sector moved to misc + 5|the offset is 4 sectors'
'len2|drivers/mmc/theseus_misc_write.c|if (blkcnt != 1)|if (blkcnt > 2)|2 blocks allowed|exactly 1 block'
'name|drivers/mmc/theseus_misc_write.c|#define THESEUS_MISC_NAME\t"misc"|#define THESEUS_MISC_NAME\t"boot"|partition name changed to boot|the partition name is'
'nostart|drivers/mmc/theseus_misc_write.c|\tif (start != misc.start + THESEUS_MISC_AB_SECTOR)\n\t\treturn -EPERM;\n||position check removed|the position is exactly the start of misc + 4'
'bypass|drivers/mmc/theseus_misc_write.c|if (theseus_misc_ab_allowed(desc, start, blkcnt, src)) {|if (theseus_misc_ab_allowed(desc, start, blkcnt, src) && 0) {|guard result ignored|the guard runs before any command'
'erase|drivers/mmc/theseus_misc_write.c|cmd.cmdidx = MMC_CMD_WRITE_SINGLE_BLOCK;|cmd.cmdidx = MMC_CMD_ERASE;|command changed to CMD38 (erase)|it sends only CMD24'
'multi|drivers/mmc/theseus_misc_write.c|data.blocks = 1;|data.blocks = blkcnt;|data length taken from the caller|the data is 1 block of 512 bytes'
'hwpart|drivers/mmc/theseus_misc_write.c|desc->hwpart != 0|desc->hwpart > 7|boot0, boot1 and RPMB allowed|user area only (hwpart 0: not boot0'
'nomagic|drivers/mmc/theseus_misc_write.c|\tif (w[1] != BOOT_CTRL_MAGIC)\n\t\treturn -EPERM;\n||magic check removed|A/B magic (BOOT_CTRL_MAGIC)'
'slotb|boot/android_ab.c|\t\tabc->slot_info[i].tries_remaining = 0;\n|\t\tabc->slot_info[i].tries_remaining = 7;\n|blank metadata makes slot b bootable too|only slot a bootable'
'charger|board/samsung/trats/trats.c|return !(theseus_rst_stat & THESEUS_RST_SWRESET) &&\n\t       theseus_inform[2] == 1;|return theseus_inform[2] == 1;|charger mode ignores SWRESET (reboots loop into charger mode)|charger condition'
)
if [ "$VAR" = emmc ]; then MUTATIONS+=(
'gpt_nostart|cmd/theseus_emmc.c|if (info.start != p->start |if (0 && info.start != p->start |eMMC check ignores the start|start and size are identical'
'gpt_size|cmd/theseus_emmc.c|{ "super",\t\t778240,\t\t8388608 },|{ "super",\t\t778240,\t\t8388609 },|super size differs from the PIT|the layout table is the 18-entry'
'gpt_drop|cmd/theseus_emmc.c|\t{ "misc",\t\t737280,\t\t2048 },\n||misc missing from the table|the layout table is the 18-entry'
'gpt_dtbo|cmd/theseus_emmc.c|\t{ "misc",\t\t737280,\t\t2048 },\n|\t{ "dtbo_a",\t\t737280,\t\t2048 },\n\t{ "misc",\t\t737280,\t\t2048 },\n|dtbo_a back in the table|the layout has no dtbo or vbmeta partition'
'gpt_noefi|cmd/theseus_emmc.c|\t\tif (desc->part_type != PART_TYPE_EFI)\n\t\t\treturn theseus_emmc_skip("not a GPT", NULL);\n||GPT check removed|the partition table is a GPT'
'gpt_hwpart|cmd/theseus_emmc.c|desc->hwpart != 0)|desc->hwpart > 2)|eMMC check accepts boot0 and boot1|user area only (hwpart 0, not boot0'
'chk_ignored|cmd/theseus_emmc.c|\treturn theseus_emmc_layout_ok();|\ttheseus_emmc_layout_ok();\n\treturn CMD_RET_SUCCESS;|command succeeds whatever the check says|returns the result of the check'
'skip_ok|cmd/theseus_emmc.c|\treturn CMD_RET_FAILURE;|\treturn CMD_RET_SUCCESS;|warning path returns success|warns, waits and always fails'
'gate_off|boot/bootmeth_android.c|if (CONFIG_IS_ENABLED(THESEUS_AB_REQUIRE_BOOT_MAGIC) &&\n\t    !theseus_any_boot_image(bflow->blk))|if (0)|no boot image no longer stops the misc write|before reading the BCB'
'gate_true|boot/bootmeth_android.c|found = is_android_boot_image_header(buf);|found = true;|every partition counts as a boot image|decides only by the Android boot image magic'
'gate_b_only|boot/bootmeth_android.c|BOOT_PART_NAME "_a", BOOT_PART_NAME "_b",|BOOT_PART_NAME "_a", BOOT_PART_NAME "",|looks at boot without a suffix|looks only at boot_a and boot_b'
'bc_addr|board/samsung/trats/trats.c|#define THESEUS_SBL_BOOTCODE_ADDR\t0x40000000|#define THESEUS_SBL_BOOTCODE_ADDR\t0x40000004|cleared address moved to 0x40000004|address 0x40000000; the two values'
'bc_value|board/samsung/trats/trats.c|\twritel(0, THESEUS_SBL_BOOTCODE_ADDR);|\twritel(0x66262561, THESEUS_SBL_BOOTCODE_ADDR);|written value is not 0|writes only 0, to the same address'
'bc_only62|board/samsung/trats/trats.c| &&\n\t    v != THESEUS_SBL_BOOTCODE_ERASE_ONLY)|)|only 0x66262562 is cleared, 0x66262563 is missed|only for one of the two values'
'bc_always|board/samsung/trats/trats.c|\tif (v != THESEUS_SBL_BOOTCODE_ERASE &&\n\t    v != THESEUS_SBL_BOOTCODE_ERASE_ONLY)\n\t\treturn;\n||0 written whatever the value|only for one of the two values'
'bc_noflush|board/samsung/trats/trats.c|\tflush_dcache_range(THESEUS_SBL_BOOTCODE_ADDR,\n\t\t\t   THESEUS_SBL_BOOTCODE_ADDR + ARCH_DMA_MINALIGN);\n||no cache flush after the write|the cache line is flushed'
'bc_noquiesce|board/samsung/trats/trats.c|void board_quiesce_devices(void)\n{\n\ttheseus_sbl_bootcode_clear();\n}|void board_quiesce_devices(void)\n{\n}|not cleared before the OS|`board_quiesce_devices()` (bootm_final'
'bc_noreset|board/samsung/common/board.c|\ttheseus_sbl_bootcode_clear();\n#endif\n\tnode|#endif\n\tnode|not cleared before U-Boot resets|`reset_misc()` (do_reset'
'cmd_nocheck|@config|if theseus_emmc_check; then setenv boot_targets mmc0; setenv bootmeths android; bootflow scan -b; setenv boot_targets mmc1; fi;|setenv boot_targets mmc0; setenv bootmeths android; bootflow scan -b; setenv boot_targets mmc1;|eMMC scanned without the check|exactly the expected eMMC boot command'
'vol_mmc0|@config|then setenv bootmeths extlinux; bootflow scan -b;|then setenv boot_targets mmc0; setenv bootmeths extlinux; bootflow scan -b;|Volume Down path scans the eMMC|Volume Down (`pxe_label_override`)'
'emmc_extlinux|@config|setenv bootmeths android; bootflow scan -b; setenv boot_targets mmc1|setenv bootmeths '\''android extlinux'\''; bootflow scan -b; setenv boot_targets mmc1|eMMC also scanned with extlinux (reads its file systems)|exactly the expected eMMC boot command'
'no_restore|@config|bootflow scan -b; setenv boot_targets mmc1; fi;|bootflow scan -b; fi;|boot_targets not set back to mmc1 after the eMMC scan|exactly the expected eMMC boot command'
'label_sd|@config|setenv bootmeths '\''android extlinux'\''; bootflow scan -b; fi|setenv bootmeths '\''android extlinux'\''; bootflow scan -b mmc1; fi|SD scan names a bootdev label (nothing is scanned)|names a bootdev label'
'label_vol|@config|then setenv bootmeths extlinux; bootflow scan -b;|then setenv bootmeths extlinux; bootflow scan -b mmc1;|Volume Down scan names a bootdev label|names a bootdev label'
); fi

fail=0
{
	echo "# Mutation tests: $VAR"
	echo
	echo "| Mutation | Breaks | Build | Verifier | First matching failure |"
	echo "|---|---|---|---|---|"
} > "$REP/mutations.md"
for m in "${MUTATIONS[@]}"; do
	IFS='|' read -r id file old new why expect <<<"$m"
	restore
	target=$SRC/$file; [ "$file" != "@config" ] || target=$MB/.config
	python3 -I - "$target" "$(printf '%b' "$old")" "$(printf '%b' "$new")" <<'PY' || { echo "| $id | $why | anchor not found | - | - |" >> "$REP/mutations.md"; fail=1; continue; }
import sys
p, old, new = sys.argv[1:4]
s = open(p).read()
assert s.count(old) == 1, f"mutation anchor not unique: {old!r}"
open(p, "w").write(s.replace(old, new))
PY
	# u-boot-initial-env is printed by the host tool tools/printinitialenv,
	# which is not rebuilt when only CONFIG_BOOTCOMMAND changes
	rm -f "$MB/u-boot-initial-env" "$MB/tools/printinitialenv"
	if ! { UM all && UM u-boot-initial-env; } >"$MB.$id.log" 2>&1; then
		echo "| $id | $why | failed | - | see the build log |" >> "$REP/mutations.md"; fail=1; continue
	fi
	if python3 -I "$VERIFY" "$SRC" "$MB" "$REP/mutation-$id.md" --variant "$VAR" --expect-fail >/dev/null; then
		errs=$(sed -n '/^## Failed checks/,/^## 0\./p' "$REP/mutation-$id.md" | grep '^- ' | sed 's/^- //; s/|/\//g')
		hit=$(printf '%s\n' "$errs" | grep -F -m1 -- "$expect" || true)
		if [ -n "$hit" ]; then
			echo "| $id | $why | ok | caught ($(printf '%s\n' "$errs" | wc -l | tr -d ' ') failures) | $hit |" >> "$REP/mutations.md"
		else
			echo "| $id | $why | ok | **caught by the wrong check** | $(printf '%s\n' "$errs" | head -1) |" >> "$REP/mutations.md"; fail=1
		fi
	else
		echo "| $id | $why | ok | **MISSED** | - |" >> "$REP/mutations.md"; fail=1
	fi
done
restore
(cd "$SRC" && sha256sum -c --quiet "$BK/SHA256SUMS") || { echo "ERROR: the source was not restored" >&2; exit 1; }
rm -f "$MB/u-boot-initial-env" "$MB/tools/printinitialenv"
{ UM all && UM u-boot-initial-env; } >"$MB.final.log" 2>&1 || { echo "ERROR: the restored tree does not build" >&2; exit 1; }
python3 -I "$VERIFY" "$SRC" "$MB" "$REP/mutation-restored.md" --variant "$VAR" >/dev/null \
	|| { echo "ERROR: the restored tree does not pass the verifier" >&2; exit 1; }
cmp -s "$MB/u-boot.bin" "$TB/u-boot.bin" || { echo "ERROR: the restored u-boot.bin differs from the build" >&2; exit 1; }
trap - EXIT
rm -rf "$MB" "$MB".*.log "$BK"
n=${#MUTATIONS[@]}
[ "$fail" -eq 0 ] || { echo "ERROR: some mutations were not caught or did not build ($REP/mutations.md)" >&2; exit 1; }
echo "mutations ($VAR): $n/$n caught"
printf '\nResult: %d/%d caught.\n' "$n" "$n" >> "$REP/mutations.md"
