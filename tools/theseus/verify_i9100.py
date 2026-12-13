#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
"""Check that an Exynos Theseus GT-I9100 U-Boot build cannot write the eMMC.

Usage:
  verify_i9100.py SRC BUILD REPORT.md [--variant VARIANT] [--pit-conf FILE]
                  [--expect-fail]

SRC is the U-Boot source tree, BUILD the build directory (O=) after "make"
and "make u-boot-initial-env".  VARIANT is the configuration the build is
meant to be: sd, android, android_ab or emmc (theseus_i9100_<VARIANT>_defconfig).
Without it the variant is taken from .config; with it, .config must match.
--pit-conf also compares the eMMC layout table with a PIT layout file
("entry name=... id=... start=... count=..." lines).
--expect-fail inverts the result (for control builds that must fail).

The checks look at the configuration, the default environment, the symbol
table, the strings and the disassembly of the built ELF, the device tree and
the source of every Exynos Theseus change:

  1. configuration: every option that writes to storage is off
  2. default environment: no write command; mmc0 only in the eMMC scan
  3. symbols: no write, erase, repartition or environment-save function
  4. strings of u-boot.bin
  5. MMC block writes exist only with MMC_WRITE (or THESEUS_MISC_AB_ONLY)
  6. file system writes and the mmc subcommand table
  7. THESEUS_READONLY_CMDS: keyed autoboot; memory, I2C and PMIC writes gone
  8. THESEUS_READONLY_CMDS: "gpio" is read-only
  9. console on the SBL frame buffer; the panel supplies stay on
 10. THESEUS_AUTOBOOT_POLL: Volume Down only reads GPX2DAT
 11. THESEUS_SBL_PARAMS (android, android_ab, emmc)
 12. THESEUS_MISC_AB_ONLY, THESEUS_ANDROID_BOOT_MODES, THESEUS_AB_DEFAULT_A_ONLY
     (android_ab, emmc): the only write is the A/B sector of misc
 13. THESEUS_EMMC_LAYOUT_CHECK, THESEUS_AB_REQUIRE_BOOT_MAGIC (emmc)
 14. THESEUS_SBL_BOOTCODE_CLEAR (emmc)
 15. device tree
"""
import re
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
if len(args) < 3:
    sys.exit(__doc__)
SRC, BUILD, REPORT = Path(args[0]), Path(args[1]), Path(args[2])
EXPECT_FAIL = "--expect-fail" in args


def opt(name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


VARIANT_ARG = opt("--variant")
PIT_CONF = Path(opt("--pit-conf")) if opt("--pit-conf") else None

VARIANT_SETS = {
    "sd": set(),
    "android": {"android"},
    "android_ab": {"android", "ab"},
    "emmc": {"android", "ab", "emmc"},
}

# Volume Down (pxe_label_override) boots only mmc1's extlinux.  mmc0 is named
# in one place: after theseus_emmc_check succeeds, with only the android boot
# method.  No "bootflow scan" names a bootdev label: bootflow_scan_first()
# turns a label into BOOTFLOWIF_SKIP_GLOBAL, and bootmeth_setup_iter_order()
# then refuses an order set through "bootmeths" with -EPERM, so the scan
# finds nothing.  The bootdev is chosen through boot_targets instead.
EMMC_SCAN = ("if theseus_emmc_check; then setenv boot_targets mmc0; setenv bootmeths android; bootflow scan -b; "
             "setenv boot_targets mmc1; fi")
EMMC_BOOTCMD = ("setenv vendor_boot_comp_addr_r 0x52000000; "
                'if test -n "${pxe_label_override}"; then setenv bootmeths extlinux; bootflow scan -b; '
                "else " + EMMC_SCAN + "; setenv bootmeths 'android extlinux'; bootflow scan -b; fi")

# The GPT that the 18-entry Exynos Theseus PIT for the 16 GB GT-I9100
# creates after MODEM (512-byte sectors).
EXPECTED_LAYOUT = [
    ("boot_a", 344064, 65536), ("boot_b", 409600, 65536),
    ("vendor_boot_a", 475136, 131072), ("vendor_boot_b", 606208, 131072),
    ("misc", 737280, 2048), ("metadata", 745472, 32768),
    ("super", 778240, 8388608), ("userdata", 9166848, 21602304),
]

errors, out = [], []


def check(ok, desc, detail=""):
    if not ok:
        errors.append(desc + (f": {detail}" if detail else ""))
    out.append(f"- {'PASS' if ok else 'FAIL'} {desc}" + (f" ({detail})" if detail else ""))


def run(*cmd, check_rc=True):
    return subprocess.run(list(cmd), check=check_rc, capture_output=True, text=True).stdout


def errors_with(src, opt):
    """True if a preprocessor condition naming CONFIG_<opt> (directly or as
    CONFIG_IS_ENABLED(<opt>)) is followed by #error.  Continuation lines are
    joined first."""
    s = re.sub(r"\\\n\s*", " ", src)
    name = r"(?:\bCONFIG_" + opt + r"\b|CONFIG_IS_ENABLED\(" + opt + r"\))"
    return re.search(r"^#if[^\n]*" + name + r"[^\n]*\n#error", s, re.M) is not None


def strip_c_comments(t):
    return re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", t), flags=re.S)


def strip_c_strings(t):
    return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', strip_c_comments(t))


def c_func(text, name):
    m = re.search(r"\n(?:static )?(?:ulong|int|bool|void) " + name + r"\((.*?)\)\n\{(.*?)\n\}\n", text, re.S)
    return m.group(2) if m else None


def readonly_guarded(text, needle):
    """needle appears only between "#if !IS_ENABLED(CONFIG_THESEUS_READONLY_CMDS)" and its #endif"""
    blocks = re.findall(r"#if !IS_ENABLED\(CONFIG_THESEUS_READONLY_CMDS\)\n(.*?)#endif", text, re.S)
    inside = sum(b.count(needle) for b in blocks)
    return inside >= 1 and inside == text.count(needle)


def disasm(fn, *extra):
    return run("arm-linux-gnueabihf-objdump", "-d", *extra, "--disassemble=" + fn, str(BUILD / "u-boot"), check_rc=False)


def insns(d):
    return [l.split("\t", 2)[-1].strip() for l in d.splitlines() if re.match(r"\s*[0-9a-f]+:\t", l)]


def load_config(path):
    vals = {}
    for line in path.read_text().splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            k, v = line.split("=", 1)
            vals[k[7:]] = v
    return vals


cfg = load_config(BUILD / ".config")
on = lambda k: cfg.get(k) == "y"
off = lambda k: cfg.get(k) in (None, "n")

VARIANTS = set()
if on("BOOTMETH_ANDROID"):
    VARIANTS.add("android")
if on("ANDROID_AB"):
    VARIANTS.add("ab")
if on("THESEUS_EMMC_LAYOUT_CHECK"):
    VARIANTS.add("emmc")

# ---------------------------------------------------------------- 0. device
out += ["## 0. Device and variant", ""]
check(on("THESEUS_I9100") and on("TARGET_TRATS"), "`CONFIG_THESEUS_I9100=y` on the trats board")
check(on("THESEUS_MMC_READONLY"), "`CONFIG_THESEUS_MMC_READONLY=y` (the build fails if any MMC write path is enabled)")
check(on("THESEUS_READONLY_CMDS"), "`CONFIG_THESEUS_READONLY_CMDS=y`")
if VARIANT_ARG is not None:
    want = VARIANT_SETS.get(VARIANT_ARG)
    check(want is not None and want == VARIANTS, f"the configuration is the `{VARIANT_ARG}` variant",
          "found " + ("+".join(sorted(VARIANTS)) or "sd"))
out += ["", "Variant features from .config: " + ("+".join(sorted(VARIANTS)) or "none (sd)"), ""]

# ---------------------------------------------------------------- 1. config
out += ["## 1. Configuration", ""]
MUST_BE_OFF = {
    **{k: "environment stored on a device" for k in cfg if k.startswith("ENV_IS_IN_")},
    "CMD_SAVEENV": "saveenv / env save", "CMD_ERASEENV": "env erase",
    "MMC_WRITE": "MMC block writes and erase (mmc write/erase/swrite)",
    "MMC_HW_PARTITIONING": "mmc hwpartition (permanent hardware partitioning)",
    "SUPPORT_EMMC_BOOT": "mmc partconf/bootbus/bootpart-resize/rst-function (EXT_CSD boot settings)",
    "CMD_MMC_SWRITE": "mmc swrite", "CMD_MMC_RPMB": "mmc rpmb write", "SUPPORT_EMMC_RPMB": "RPMB",
    "CMD_GPT": "gpt write/restore", "CMD_MBR": "mbr write",
    "CMD_EXT4_WRITE": "ext4write", "EXT4_WRITE": "ext4 writes", "FAT_WRITE": "fatwrite / save",
    "CMD_UNZIP": "gzwrite (decompress to a block device)", "CMD_MTD": "mtd writes",
    "DFU": "DFU", "CMD_DFU": "dfu command", "DFU_MMC": "DFU MMC backend",
    "CMD_THOR_DOWNLOAD": "Samsung thor download", "USB_FUNCTION_MASS_STORAGE": "UMS (exports the eMMC over USB)",
    "CMD_USB_MASS_STORAGE": "ums command", "FASTBOOT": "fastboot", "CMD_FASTBOOT": "fastboot command",
    "USB_GADGET": "USB gadget",
    "EFI_LOADER": "EFI loader (ubootefi.var)", "CMD_BOOTEFI": "bootefi", "BOOTMETH_EFI_BOOTMGR": "EFI bootmgr",
    "EFI_VARIABLE_FILE_STORE": "EFI variable file", "BOOTMETH_VBE": "VBE",
}
if "android" in VARIANTS:
    # BOOTMETH_ANDROID implies FASTBOOT, a promptless symbol.  It is inert:
    # no command, no transport, no flash backend (checked below), and
    # do_fastboot is not linked (section 3).
    del MUST_BE_OFF["FASTBOOT"]
for k, why in sorted(MUST_BE_OFF.items()):
    check(off(k), f"`CONFIG_{k}` is off: {why}", "" if off(k) else f"set to {cfg.get(k)}")
if "android" in VARIANTS:
    out += ["", "### FASTBOOT=y (implied by BOOTMETH_ANDROID) is inert", ""]
    check(on("FASTBOOT"), "`CONFIG_FASTBOOT=y` (implied, cannot be switched off; everything it could use is off)")
    for k, why in (("USB_FUNCTION_FASTBOOT", "fastboot over the USB gadget"), ("UDP_FUNCTION_FASTBOOT", "fastboot over UDP"),
                   ("TCP_FUNCTION_FASTBOOT", "fastboot over TCP"), ("FASTBOOT_FLASH", "fastboot flash backend"),
                   ("FASTBOOT_FLASH_MMC", "fastboot flash MMC backend")):
        check(off(k), f"`CONFIG_{k}` is off: {why}", "" if off(k) else f"set to {cfg.get(k)}")
check(on("ENV_IS_NOWHERE"), "`CONFIG_ENV_IS_NOWHERE=y` (the environment lives only in RAM)")
bc_cfg = cfg.get("BOOTCOMMAND", "").strip('"')
if "emmc" in VARIANTS:
    check(bc_cfg.replace('\\"', '"') == EMMC_BOOTCMD, "`CONFIG_BOOTCOMMAND` is the eMMC boot command", bc_cfg)
elif "android" in VARIANTS:
    check("bootflow scan" in bc_cfg and "android extlinux" in bc_cfg and "mmc 0" not in bc_cfg and "mmc0" not in bc_cfg,
          "`CONFIG_BOOTCOMMAND` is the android bootflow (android, then extlinux; no mmc0)", bc_cfg)
else:
    check(bc_cfg == "run bootcmd_mmc1", "`CONFIG_BOOTCOMMAND` boots only the SD card (mmc1)", bc_cfg)
for k in ("MMC", "CMD_MMC", "MMC_SDHCI_S5P", "FS_EXT4", "CMD_EXT4", "CMD_FAT", "FS_FAT", "CMD_SYSBOOT",
          "BOOTMETH_EXTLINUX", "CMD_BOOTZ", "PARTITIONS", "EFI_PARTITION"):
    check(on(k), f"`CONFIG_{k}=y` (needed to boot from the SD card)")
cmds = sorted(k for k, v in cfg.items() if k.startswith("CMD_") and v == "y")
out += ["", f"Enabled commands ({len(cmds)}, for review): " + ", ".join(f"`{c}`" for c in cmds), ""]

# ---------------------------------------------------------------- 2. environment
out += ["## 2. Default environment (`u-boot-initial-env`)", ""]
env = {}
for line in (BUILD / "u-boot-initial-env").read_text(errors="replace").splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        env[k] = v
FORBIDDEN_ENV = [
    (r"\bmmc\s+(write|erase|swrite|hwpartition|partconf|bootbus|bootpart-resize|rst-function|rpmb|wp)\b", "an mmc write or setting subcommand"),
    (r"\bgpt\s", "the gpt command"), (r"\bmbr\s", "the mbr command"),
    (r"\b(ext4write|fatwrite|ext2write|gzwrite)\b", "a file system or block write command"),
    (r"\bsave\s", "the save command"), (r"\b(saveenv|env\s+save|env\s+erase|eraseenv)\b", "an environment save or erase"),
    (r"\b(dfu|ums|thordown|fastboot)\b", "a download or export protocol"),
    (r"\bspl\s+export\b", "spl export"), (r"\bbootefi\b", "EFI"),
    (r"\bblkmap\b", "blkmap"), (r"\bupdatebackup\b|\bupdatebootb\b", "the Trats boot partition update"),
    (r"\bmmc\s+(dev\s+)?0\b|\bmmc0\b|mmc 0:", "the internal eMMC (mmc 0)"),
]
# emmc: the one allowed mention of mmc0 is EMMC_SCAN inside the exact boot
# command (section 13); only that exact text is taken out before the scan.
env_scan = dict(env)
if "emmc" in VARIANTS and env.get("bootcmd") == EMMC_BOOTCMD:
    env_scan["bootcmd"] = EMMC_BOOTCMD.replace(EMMC_SCAN, "")
for pat, why in FORBIDDEN_ENV:
    hits = sorted(k for k, v in env_scan.items() if re.search(pat, v) or re.search(pat, k))
    check(not hits, f"the environment has no {why}", "in: " + ", ".join(hits) if hits else "")
check(env.get("boot_targets", "").split() == ["mmc1"], "`boot_targets` is only `mmc1`", env.get("boot_targets", "unset"))
if "android" in VARIANTS:
    bc = env.get("bootcmd", "")
    check("bootflow scan" in bc and "mmc 0" not in bc, "`bootcmd` is an android bootflow", bc[:80])
    scans = re.findall(r"bootflow scan[^;]*", bc)
    bad = [x for x in scans if not re.fullmatch(r"bootflow scan -b\s*", x)]
    check(bool(scans) and not bad,
          "no `bootflow scan` in `bootcmd` names a bootdev label (with `bootmeths` set, a label makes "
          "`bootmeth_setup_iter_order()` fail with -EPERM and nothing is scanned)", ", ".join(bad))
    bm_src = (SRC / "boot/bootmeth-uclass.c").read_text()
    bf_src = (SRC / "boot/bootflow.c").read_text()
    check('if (!include_global) {\n\t\t\tret = log_msg_ret("glob", -EPERM);' in bm_src
          and "if (dev || label)\n\t\tflags |= BOOTFLOWIF_SKIP_GLOBAL;" in bf_src,
          "the upstream rule behind that check is unchanged (label -> skip global bootmeths -> -EPERM with an order)")
else:
    check(env.get("bootcmd") == "run bootcmd_mmc1", "`bootcmd` is `run bootcmd_mmc1`", env.get("bootcmd", "unset"))
out += ["", f"{len(env)} variables: " + ", ".join(f"`{k}`" for k in sorted(env)), ""]

# ---------------------------------------------------------------- 3. symbols
out += ["## 3. Symbols of the u-boot ELF", ""]
nm = run("arm-linux-gnueabihf-nm", "--defined-only", str(BUILD / "u-boot"))
syms = {l.split()[-1] for l in nm.splitlines() if l.strip()}
FORBIDDEN_SYMS = {
    "mmc_bwrite": "MMC block write", "mmc_berase": "MMC block erase", "mmc_write_blocks": "MMC write",
    "mmc_erase_t": "MMC erase", "mmc_hwpart_config": "mmc hwpartition", "mmc_set_part_conf": "mmc partconf",
    "mmc_set_boot_bus_width": "mmc bootbus", "mmc_set_rst_n_function": "mmc rst-function",
    "mmc_boot_partition_size_change": "mmc bootpart-resize",
    "env_mmc_save": "environment written to the eMMC", "do_env_save": "saveenv", "env_save": "environment save",
    "do_gpt": "gpt command", "gpt_restore": "GPT rewrite", "write_mbr_and_gpt_partitions": "MBR/GPT write",
    "do_dfu": "dfu command", "dfu_write": "DFU write",
    "file_fat_write": "FAT write", "ext4fs_write": "ext4 write", "ext4_write_file": "ext4 write (fs layer)",
    "do_ext4_write": "ext4write", "exfat_fs_write": "exFAT write", "fs_write_sandbox": "sandbox write",
    "smh_fs_write": "semihosting write",
    "do_mmc_write": "mmc write", "do_mmc_erase": "mmc erase", "do_mmc_sparse_write": "mmc swrite",
    "do_mmc_hwpartition": "mmc hwpartition", "do_mmc_bootbus": "mmc bootbus", "do_mmc_boot_resize": "mmc bootpart-resize",
    "do_mmc_partconf": "mmc partconf", "do_mmc_rst_func": "mmc rst-function", "do_mmcrpmb": "mmc rpmb",
    "do_mmc_boot_wp": "mmc wp", "mmc_boot_wp": "BOOT_WP write", "mmc_boot_wp_single_partition": "BOOT_WP write",
    "do_bootefi": "bootefi", "efi_set_variable": "EFI variables", "efi_var_to_file": "EFI variable file",
    "do_gzwrite": "gzwrite", "do_fastboot": "fastboot", "do_usb_mass_storage": "ums",
}
for s, why in sorted(FORBIDDEN_SYMS.items()):
    check(s not in syms, f"`{s}` is not in the u-boot ELF: {why}")
info_syms = [s for s in ("do_save", "do_load", "mmc_switch", "do_mmc_setdsr") if s in syms]
out += ["", "Present and explained: " + ", ".join(f"`{s}`" for s in info_syms) +
        ". `do_save` exists, but every linked file system's write is `fs_write_unsupported` (section 6); "
        "`mmc_switch` sets bus width, speed mode and the accessed hardware partition during initialisation "
        "(volatile EXT_CSD settings, no data); `setdsr` only sets the DSR used at the next initialisation.", ""]
present_mmc = sorted(s for s in syms if s.startswith("mmc_") and re.search(r"switch|part|write|erase", s))
out += ["`mmc_*` symbols with switch/part/write/erase in their names (for review): " +
        (", ".join(f"`{s}`" for s in present_mmc) or "none"), ""]

# ---------------------------------------------------------------- 4. strings
out += ["## 4. Strings in u-boot.bin", ""]
binstr = (BUILD / "u-boot.bin").read_bytes()
for s in [b"gpt write", b"updatebackup", b"ext4write", b"fatwrite", b"saveenv", b"spl export", b"dfu_alt_info",
          b"hwpartition", b"mmc wp", b"partconf", b"power on write protect boot partitions"]:
    check(s not in binstr, f"u-boot.bin has no string `{s.decode()}`")
out += ["", "The help text of `mmc write`/`mmc erase` in cmd/mmc.c is not guarded by MMC_WRITE; the "
        "subcommands themselves are, and are not linked (section 3).", ""]

# ---------------------------------------------------------------- 5. MMC writes
out += ["## 5. Source: MMC block writes exist only with MMC_WRITE", ""]
mk = (SRC / "drivers/mmc/Makefile").read_text()
check(re.search(r"obj-\$\(CONFIG_\$\(PHASE_\)MMC_WRITE\)\s*\+=\s*mmc_write\.o", mk) is not None,
      "drivers/mmc/Makefile: `mmc_write.o` (mmc_bwrite, mmc_berase) is built only with `MMC_WRITE`")
uc = (SRC / "drivers/mmc/mmc-uclass.c").read_text()
m = re.search(r"static const struct blk_ops mmc_blk_ops = \{(.*?)\};", uc, re.S)
body = m.group(1) if m else ""
guarded = re.search(r"#if CONFIG_IS_ENABLED\(MMC_WRITE\)\s*\n\s*\.write\s*=\s*mmc_bwrite,\s*\n\s*\.erase\s*=\s*mmc_berase,\s*\n"
                    r"(#elif CONFIG_IS_ENABLED\(THESEUS_MISC_AB_ONLY\)\s*\n\s*/\*[^*]*\*/\s*\n\s*\.write\s*=\s*theseus_mmc_misc_bwrite,\s*\n)?#endif",
                    body) is not None
check(guarded, "drivers/mmc/mmc-uclass.c: `.write`/`.erase` of `mmc_blk_ops` exist only with `MMC_WRITE`; "
      "`THESEUS_MISC_AB_ONLY` adds only `.write = theseus_mmc_misc_bwrite` (no `.erase`); otherwise both are NULL")
_b = strip_c_comments(body)
check(_b.count(".erase") == 1 and _b.count(".write") <= 2, "`mmc_blk_ops` has only the `MMC_WRITE` `.erase`",
      f".erase x{_b.count('.erase')}, .write x{_b.count('.write')}")
blk = (SRC / "drivers/block/blk-uclass.c").read_text()
check(re.search(r"if \(!ops->write\)\s*return -ENOSYS;", blk) is not None,
      "drivers/block/blk-uclass.c: a block write returns `-ENOSYS` when `.write` is NULL")
ro = strip_c_comments((SRC / "drivers/mmc/theseus_mmc_readonly.c").read_text()) \
    if (SRC / "drivers/mmc/theseus_mmc_readonly.c").exists() else ""
for k in ("MMC_WRITE", "MMC_HW_PARTITIONING", "SUPPORT_EMMC_RPMB", "ENV_IS_IN_MMC", "ENV_IS_IN_FAT", "ENV_IS_IN_EXT4",
          "CMD_SAVEENV", "CMD_ERASEENV", "CMD_GPT", "EXT4_WRITE", "FAT_WRITE", "DFU_MMC", "EFI_LOADER", "BOOTMETH_VBE",
          "USB_FUNCTION_MASS_STORAGE", "FASTBOOT_FLASH"):
    check(errors_with(ro, k), f"drivers/mmc/theseus_mmc_readonly.c: the build fails with `CONFIG_{k}`")
check(re.search(r"obj-\$\(CONFIG_THESEUS_MMC_READONLY\)\s*\+=\s*theseus_mmc_readonly\.o", mk) is not None,
      "drivers/mmc/Makefile: `theseus_mmc_readonly.o` is built with `THESEUS_MMC_READONLY`")
out.append("")

# ---------------------------------------------------------------- 6. file systems
out += ["## 6. Source: `save`, file system writes and the `mmc` subcommands", ""]
fs = (SRC / "fs/fs.c").read_text()
check(re.search(r"#if CONFIG_IS_ENABLED\(FAT_WRITE\)\s*\n\s*\.write = file_fat_write,", fs) is not None and off("FAT_WRITE"),
      "fs/fs.c: FAT `.write` is `file_fat_write` only with `FAT_WRITE`, which is off")
check(re.search(r"#ifdef CONFIG_EXT4_WRITE\s*\n\s*\.write = ext4_write_file,", fs) is not None and off("EXT4_WRITE"),
      "fs/fs.c: ext4 `.write` is `ext4_write_file` only with `EXT4_WRITE`, which is off")
for o in ("FS_EXFAT", "SANDBOX", "SEMIHOSTING", "FS_BTRFS", "FS_SQUASHFS", "FS_EROFS", "CMD_UBIFS", "FS_JFFS2"):
    check(off(o), f"`CONFIG_{o}` is off (no other file system entry of fs/fs.c is built)")
mmcc = (SRC / "cmd/mmc.c").read_text()
tbl = re.search(r"static struct cmd_tbl cmd_mmc\[\] = \{(.*?)\n\};", mmcc, re.S)
check(tbl is not None and readonly_guarded(tbl.group(1), "U_BOOT_CMD_MKENT(wp,"),
      "cmd/mmc.c: `mmc wp` (writes EXT_CSD BOOT_WP) is in the table only without `THESEUS_READONLY_CMDS`")
out.append("")

# ---------------------------------------------------------------- 7. shell
out += ["## 7. Shell: keyed autoboot; memory, I2C and PMIC writes removed", ""]
check(on("AUTOBOOT_KEYED"), "`CONFIG_AUTOBOOT_KEYED=y` (only a fixed string stops autoboot)")
stop = cfg.get("AUTOBOOT_STOP_STR", "")
check(stop not in ("", '""'), "`CONFIG_AUTOBOOT_STOP_STR` is set", stop)
check(off("AUTOBOOT_KEYED_CTRLC"), "`CONFIG_AUTOBOOT_KEYED_CTRLC` is off (Ctrl-C does not stop autoboot)")
check(off("AUTOBOOT_ENCRYPTION"), "`CONFIG_AUTOBOOT_ENCRYPTION` is off (plain stop string)")
for k in ("bootstopkey", "bootdelaykey", "bootstopkeysha256"):
    check(k not in env, f"the environment has no `{k}` (the built-in stop string is not overridden)")
for k in ("CMD_LOADB", "CMD_LOADS", "CMD_RANDOM", "CMD_CRC32", "CMD_MX_CYCLIC", "LOOPW", "CMD_MEMTEST", "CMD_MEM_SEARCH"):
    check(off(k), f"`CONFIG_{k}` is off (writes data to arbitrary memory)")
GONE = ["mm", "nm", "mw", "cp", "loadb", "loadx", "loady", "loads", "random", "crc32", "mwc", "loopw", "mtest"]
KEPT = ["md", "cmp", "base", "mmc", "printenv", "ls", "load", "i2c", "pmic", "bootz", "sysboot", "help", "part", "fdt"]
for c in GONE:
    check(f"_u_boot_list_2_cmd_2_{c}" not in syms, f"command `{c}` is not linked")
for c in KEPT:
    check(f"_u_boot_list_2_cmd_2_{c}" in syms, f"read-only or boot command `{c}` is still there")
for s_ in ("do_mem_mm", "do_mem_nm", "do_mem_mw", "do_mem_cp", "do_i2c_mm", "do_i2c_mw", "do_i2c_nm", "do_i2c_write",
           "do_i2c_read", "do_random", "do_load_serial_bin", "do_load_serial", "do_write"):
    check(s_ not in syms, f"`{s_}` is not in the u-boot ELF")
memc = (SRC / "cmd/mem.c").read_text()
for c in ("mm", "nm", "mw", "cp"):
    check(readonly_guarded(memc, f"U_BOOT_CMD(\n\t{c},"), f"cmd/mem.c: `{c}` is defined only without `THESEUS_READONLY_CMDS`")
i2cc = (SRC / "cmd/i2c.c").read_text()
t = re.search(r"static struct cmd_tbl cmd_i2c_sub\[\] = \{(.*?)\n\};", i2cc, re.S)
for sub in ("mm", "mw", "nm", "read", "write"):
    check(t is not None and readonly_guarded(t.group(1), f"U_BOOT_CMD_MKENT({sub},"),
          f"cmd/i2c.c: `i2c {sub}` is in the table only without `THESEUS_READONLY_CMDS`")
for sub in ("md", "probe"):
    check(t is not None and f"U_BOOT_CMD_MKENT({sub}," in t.group(1) and not readonly_guarded(t.group(1), f"U_BOOT_CMD_MKENT({sub},"),
          f"cmd/i2c.c: read-only `i2c {sub}` is kept")
pm = (SRC / "cmd/pmic.c").read_text()
t2 = re.search(r"static struct cmd_tbl subcmd\[\] = \{(.*?)\n\};", pm, re.S)
check(t2 is not None and readonly_guarded(t2.group(1), "U_BOOT_CMD_MKENT(write,"),
      "cmd/pmic.c: `pmic write` is in the table only without `THESEUS_READONLY_CMDS`")
check(t2 is not None and "U_BOOT_CMD_MKENT(read," in t2.group(1), "cmd/pmic.c: read-only `pmic read` is kept")
for b in (b"write to I2C device", b"write 'byte' byte to 'reg' register", b"memory write (fill)", b"memory modify"):
    check(b not in binstr, f"u-boot.bin has no help text `{b.decode()}`")
tro = strip_c_comments((SRC / "cmd/theseus_readonly.c").read_text()) if (SRC / "cmd/theseus_readonly.c").exists() else ""
for k in ("CMD_LOADB", "CMD_LOADS", "CMD_RANDOM", "CMD_CRC32"):
    check(errors_with(tro, k), f"cmd/theseus_readonly.c: the build fails with `CONFIG_{k}`")
out.append("")

# ---------------------------------------------------------------- 8. gpio
out += ["## 8. `gpio` is read-only", ""]
check(off("CMD_GPIO_READ"), "`CONFIG_CMD_GPIO_READ` is off (`gpio read` switches the pin to input)")
check("_u_boot_list_2_cmd_2_gpio" in syms, "`gpio` is still there (only `gpio status`)")
check("do_gpio_control" not in syms, "the pin-changing handler `do_gpio_control` is not in the u-boot ELF")
gp = (SRC / "cmd/gpio.c").read_text()
regs = re.findall(r"U_BOOT_CMD\(gpio,\s*\d+,\s*\d+,\s*(\w+),", gp)
check("do_gpio" in regs and re.search(r"#if IS_ENABLED\(CONFIG_THESEUS_READONLY_CMDS\)\n.*?\nU_BOOT_CMD\(gpio,\s*\d+,\s*\d+,\s*do_gpio,"
                                     r"[^;]*;\n#else\nU_BOOT_CMD\(gpio,\s*\d+,\s*\d+,\s*do_gpio_control,", gp, re.S) is not None,
      "cmd/gpio.c: with `THESEUS_READONLY_CMDS` the command handler is the read-only `do_gpio`", ", ".join(regs))
fb = re.search(r"\nstatic int do_gpio\(struct cmd_tbl \*cmdtp,.*?\n\}\n", gp, re.S)
body = fb.group(0) if fb else ""
check(fb is not None and "do_gpio_status(" in body, "cmd/gpio.c: `do_gpio` only calls `do_gpio_status`")
for f in ("gpio_direction_output", "gpio_direction_input", "gpio_set_value", "gpio_request", "dm_gpio_set", "env_set"):
    check(fb is not None and f not in body, f"cmd/gpio.c: `do_gpio` does not call `{f}`")
dis = disasm("do_gpio")
calls = sorted(set(re.findall(r"<([A-Za-z_][\w.]*)>", dis)) - {"do_gpio"})
check("do_gpio>:" in dis, "`do_gpio` is found in the disassembly")
for f in ("gpio_direction_output", "gpio_direction_input", "dm_gpio_set_value", "gpio_set_value",
          "dm_gpio_set_dir", "dm_gpio_set_dir_flags", "gpio_request", "dm_gpio_request", "env_set_ulong"):
    check(f not in calls, f"disassembly: `do_gpio` does not call or jump to `{f}`")
out += ["", "Targets referenced by `do_gpio` (for review): " + (", ".join(f"`{c}`" for c in calls) or "none"), ""]
for b in (b"input/set/clear/toggle the specified pin", b"query and control gpio pins"):
    check(b not in binstr, f"u-boot.bin has no help text `{b.decode()}`")
check(b"show gpio pins (read-only)" in binstr, "u-boot.bin has the help text `show gpio pins (read-only)`")
out.append("")

# ---------------------------------------------------------------- 9. console
out += ["## 9. Console on the SBL frame buffer; display hardware untouched", ""]
check(on("VIDEO") and on("VIDEO_SIMPLE"), "`CONFIG_VIDEO` and `CONFIG_VIDEO_SIMPLE` are on")
for o in ("VIDEO_EXYNOS", "EXYNOS_FB", "EXYNOS_MIPI_DSIM", "VIDEO_DT_SIMPLEFB", "PANEL", "BACKLIGHT", "SPLASH_SCREEN", "CMD_VIDCONSOLE"):
    check(off(o), f"`CONFIG_{o}` is off (FIMD, panel and backlight are not reprogrammed, Linux's DT is not changed)")
dtb = str(BUILD / "u-boot.dtb")


def fdtget(path, prop, typ=None):
    r = subprocess.run(["fdtget"] + (["-t", typ] if typ else []) + [dtb, path, prop], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


FB = "/framebuffer@5ec00000"
check(fdtget(FB, "compatible") == "simple-framebuffer", "u-boot.dtb: `framebuffer@5ec00000` is `simple-framebuffer`")
check(fdtget(FB, "reg", "x") == "5ec00000 177000", "u-boot.dtb: `reg = <0x5ec00000 0x177000>` (480x800x4 bytes)", fdtget(FB, "reg", "x") or "")
check((fdtget(FB, "width"), fdtget(FB, "height"), fdtget(FB, "stride")) == ("480", "800", "1920"), "u-boot.dtb: 480x800, stride 1920")
check(fdtget("/fimd@11c00000", "compatible") in (None, "samsung,exynos-fimd") and off("EXYNOS_FB"),
      "no driver uses the Trats `fimd@11c00000` node (`EXYNOS_FB` is off)")
check(env.get("stdout") == "serial,vidconsole" and env.get("stderr") == "serial,vidconsole", "stdout and stderr go to serial and the screen")
check(env.get("stdin") == "serial", "stdin is only serial")
fb_lo, fb_hi = 0x5ec00000, 0x5ec00000 + 0x177000
for k in ("kernel_addr_r", "fdt_addr_r", "scriptaddr", "pxefile_addr_r", "ramdisk_addr_r", "loadaddr", "initrd_high"):
    v = int(env.get(k, "0"), 16)
    check(not (fb_lo <= v < fb_hi), f"`{k}` ({env.get(k)}) is not inside the frame buffer")
check("_u_boot_list_2_driver_2_simple_video" in syms, "the `simple_video` driver is linked")
check(not any(s_.startswith("exynos_fimd") or s_.startswith("exynos_mipi") for s_ in syms), "no Exynos FIMD/MIPI driver symbols")
tc = (SRC / "board/samsung/trats/trats.c").read_text()
pmi = re.search(r"static int pmic_init_max8997\(void\)\n\{(.*?)\n\}\n", tc, re.S)
pbody = pmi.group(1) if pmi else ""
for ldo in ("LDO4CTRL", "LDO13CTRL"):
    g = re.findall(r"\tif \(!IS_ENABLED\(CONFIG_THESEUS_I9100\)\) \{\n\t\tval = [^\n]*\n\t\tret \|= pmic_reg_write\(dev, MAX8997_REG_" + ldo + r", val\);\n\t\}", pbody)
    check(len(g) == 1 and pbody.count("MAX8997_REG_" + ldo) == 1,
          f"trats.c: `pmic_init_max8997()` writes `MAX8997_REG_{ldo}` only without `THESEUS_I9100` (panel supply stays as the SBL left it)")
check(pmi is not None and pbody.count("pmic_reg_write") >= 22, "`pmic_init_max8997()` keeps the other PMIC settings",
      f"{pbody.count('pmic_reg_write')} writes")
out.append("")

# ---------------------------------------------------------------- 10. volume down
out += ["## 10. THESEUS_AUTOBOOT_POLL: Volume Down boots the fallback extlinux label", ""]
check(on("THESEUS_AUTOBOOT_POLL"), "`CONFIG_THESEUS_AUTOBOOT_POLL=y`")
for k in ("BUTTON", "BUTTON_GPIO", "CMD_BUTTON"):
    check(off(k), f"`CONFIG_{k}` is off (no button or GPIO driver reads the key)")
check(fdtget("/gpio-keys", "compatible") is None, "u-boot.dtb: no `gpio-keys` node (no driver configures the key pins)")
check(env.get("theseus_fallback_label") == "postmarketOS", "`theseus_fallback_label=postmarketOS`", env.get("theseus_fallback_label", "unset"))
check("Hold Volume Down now to boot postmarketOS" in cfg.get("AUTOBOOT_PROMPT", ""), "the countdown prompt names Volume Down",
      cfg.get("AUTOBOOT_PROMPT", "unset"))
ab = (SRC / "common/autoboot.c").read_text()
pk = re.search(r"\nstatic int passwd_abort_key\(uint64_t etime\)\n\{(.*?)\n\}\n", ab, re.S)
pkb = pk.group(1) if pk else ""
loop = re.search(r"\tdo \{(.*?)\} while \(!abort && get_ticks\(\) <= etime\);", pkb, re.S)
check(loop is not None and "\t\tif (IS_ENABLED(CONFIG_THESEUS_AUTOBOOT_POLL) && !abort &&\n\t\t    theseus_autoboot_poll())\n\t\t\tbreak;\n\t\tudelay(10000);" in loop.group(1),
      "common/autoboot.c: the countdown loop of `passwd_abort_key()` calls `theseus_autoboot_poll()` every 10 ms and "
      "ends the countdown (with `abort` still 0: it boots, no shell) when it returns non-zero")
check(re.search(r"__weak int theseus_autoboot_poll\(void\)\n\{\n\treturn 0;\n\}", ab) is not None, "common/autoboot.c: the weak default hook does nothing")
hp = re.search(r"\nint theseus_autoboot_poll\(void\)\n\{(.*?)\n\}\n", tc, re.S)
hb = hp.group(1) if hp else ""
check(hp is not None, "trats.c provides `theseus_autoboot_poll()`")
check(re.search(r"#define THESEUS_GPX2_DAT\t0x11000c44", tc) is not None and "readl(THESEUS_GPX2_DAT) & THESEUS_VOLDOWN_BIT" in hb
      and re.search(r"#define THESEUS_VOLDOWN_BIT\tBIT\(1\)", tc) is not None,
      "the hook reads bit 1 of GPX2DAT (0x11000c44): GPX2_1, active low")
WR = r"\b(writel|writeb|writew|__raw_write\w*|out_\w+|setbits_\w+|clrbits_\w+|clrsetbits_\w+|gpio_\w+|dm_gpio_\w+|s5p_gpio_\w+|exynos_pinmux\w*|pinctrl_\w+)\s*\("
check(re.search(r"\{\n\t\treleased = 1;\n\t\theld = 0;\n\t\treturn 0;\n\t\}\n\tif \(!released\)\n\t\treturn 0;\n\tif \(\+\+held < 5\)", hb) is not None,
      "the hook fires only after seeing the key released and then held for 5 polls (a pin read as pressed from the start never fires)")
check(hp is not None and not re.search(WR, hb), "the hook has no register write and no GPIO/pinmux call (only `readl`)",
      ", ".join(sorted(set(m.group(1) for m in re.finditer(WR, hb)))))
check(hp is not None and set(re.findall(r"\b(\w+)\s*\(", hb)) <= {"readl", "printf", "env_get", "env_set", "if"},
      "the hook calls only `readl`, `printf`, `env_get` and `env_set`", ", ".join(sorted(set(re.findall(r"\b(\w+)\s*\(", hb)))))
check('env_set("pxe_label_override", label)' in hb and hb.count("env_set(") == 1, "the hook sets only `pxe_label_override` (in RAM)")
nm2 = run("arm-linux-gnueabihf-nm", str(BUILD / "u-boot"))
hooks = [l.split() for l in nm2.splitlines() if l.endswith(" theseus_autoboot_poll")]
check(len(hooks) == 1 and hooks[0][1] == "T", "u-boot ELF: one strong `theseus_autoboot_poll` (the board's replaces the weak one)",
      " ".join(" ".join(h) for h in hooks))
dis2 = disasm("theseus_autoboot_poll")
calls2 = sorted(set(re.findall(r"<([A-Za-z_][\w.]*)>", dis2)) - {"theseus_autoboot_poll"})
check("theseus_autoboot_poll>:" in dis2 and set(calls2) <= {"printf", "env_get", "env_set"},
      "disassembly: the hook calls only `printf`, `env_get` and `env_set` (`readl` is an inline ldr)", ", ".join(calls2))
ins = insns(dis2)
mmio_base = [i for i in ins if re.search(r"#285212672\b", i)]
mmio_acc = [i for i in ins if re.search(r"\[r\d+, #31(36|40|44)\]", i)]
stores = [i for i in ins if re.match(r"str[bh]?(\.w)?\s", i)]
words = [int(w, 16) for w in re.findall(r"\.word\s+0x([0-9a-f]+)", dis2)]
check(mmio_base and all(i.startswith("mov") for i in mmio_base) and len(mmio_acc) >= 4 and all(i.startswith("ldr") for i in mmio_acc),
      "disassembly: GPX2 CON/DAT/PUD (0x11000000 + 0xc40/0xc44/0xc48) are only read with `ldr`", f"{len(mmio_acc)} accesses")
check(all(re.search(r"\[r\d+, #0\]", i) for i in stores) and not any(re.search(r"#3[01]\d\d\]", i) for i in stores),
      "disassembly: the hook's stores only write its own static variables, none writes a GPIO register", "; ".join(stores))
check(words and all(0x40000000 <= w < 0x80000000 for w in words),
      "disassembly: the literal pool holds only RAM addresses (variables and strings), no MMIO address",
      " ".join(f"{w:#x}" for w in words))
dis3 = disasm("passwd_abort_key") + disasm("autoboot_command")
check("<theseus_autoboot_poll>" in dis3, "disassembly: the countdown (`passwd_abort_key`, maybe inlined into `autoboot_command`) calls the hook")
check(b"Hold Volume Down now to boot postmarketOS" in binstr, "u-boot.bin has the prompt string")
check(re.search(r"U-Boot 2026\.07-rc4 \(", binstr.decode("latin-1")) is not None and b"2026.07-rc4-" not in binstr
      and b"-dirty" not in binstr, "the version string is plain `2026.07-rc4` (no local version from the source tree)")
out.append("")

# ---------------------------------------------------------------- 11. SBL parameters
out += ["## 11. THESEUS_SBL_PARAMS (android, android_ab, emmc)", ""]
sbp = [l.split() for l in nm2.splitlines() if l.endswith(" save_boot_params")]
sbl_path = SRC / "board/samsung/common/theseus_sbl.S"
if "android" in VARIANTS:
    check(on("THESEUS_SBL_PARAMS"), "`CONFIG_THESEUS_SBL_PARAMS=y`")
    check(on("OF_BOARD_SETUP"), "`CONFIG_OF_BOARD_SETUP=y` (ft_board_setup puts the values into /chosen)")
    check(int(cfg.get("SYS_BOOTM_LEN", "0"), 16) >= 0x2000000, "`CONFIG_SYS_BOOTM_LEN` >= 32 MiB", cfg.get("SYS_BOOTM_LEN", "unset"))
    bc = env.get("bootcmd", "")
    m = re.search(r"setenv vendor_boot_comp_addr_r (0x[0-9a-fA-F]+)", bc)
    vb = int(m.group(1), 16) if m else 0
    lo, hi = 0x5e000000, 0x5ec00000 + 0x177000
    bootimg_end = int(env.get("loadaddr", "0"), 16) + 32 * 1024 * 1024
    check(m is not None and bootimg_end <= vb and vb + 64 * 1024 * 1024 <= lo,
          "bootcmd sets `vendor_boot_comp_addr_r`; its 64 MiB do not overlap boot.img (32 MiB from loadaddr), ramoops or the frame buffer",
          m.group(1) if m else "not set")
    check('test -n "${pxe_label_override}"' in bc and "setenv bootmeths extlinux" in bc,
          "bootcmd: with Volume Down held (pxe_label_override) only extlinux runs")
    check(len(sbp) == 1 and sbp[0][1] == "T", "u-boot ELF: one strong `save_boot_params` (theseus_sbl.S replaces the weak one of start.S)",
          " ".join(" ".join(x) for x in sbp))
    check("theseus_sbl_regs" in syms, "u-boot ELF: `theseus_sbl_regs` is there")
    dsb = disasm("save_boot_params", "-M", "reg-names-raw")
    ins = [i for i in insns(dsb) if not i.startswith(".word")]
    mn = [i.split()[0] for i in ins]
    check(mn == ["ldr", "stm", "str", "mcr", "dsb", "b"],
          "disassembly: `save_boot_params` is exactly ldr, stm, str, mcr (DCCMVAC), dsb, b", "; ".join(ins))
    st = [i for i in ins if i.split()[0] in ("stm", "str")]
    check(st and all(re.search(r"\br12\b", i.split(",", 1)[0] if i.startswith("stm") else i.split("[", 1)[-1]) for i in st),
          "disassembly: every store of `save_boot_params` is based on r12 (theseus_sbl_regs)", "; ".join(st))
    check(any(re.search(r"mcr\s+15, 0, r12, cr7, cr10, \{1\}", i) for i in ins), "disassembly: the only cp15 operation is DCCMVAC (clean a D-cache line)")
    check(any("<save_boot_params_ret>" in i for i in ins if i.startswith("b")), "disassembly: it returns to `save_boot_params_ret`")
    sym_addr = {l.split()[-1]: int(l.split()[0], 16) for l in nm2.splitlines() if len(l.split()) == 3}
    words = [int(w, 16) for w in re.findall(r"\.word\s+0x([0-9a-f]+)", dsb)]
    check(words == [sym_addr.get("theseus_sbl_regs", -1)], "disassembly: the literal pool holds only the address of `theseus_sbl_regs`",
          " ".join(f"{w:#x}" for w in words))
    for fn, allowed_calls in (("theseus_sbl_capture", {"readl", "samsung_get_base_power", "memcpy", "if", "while"}),
                              ("ft_board_setup", {"fdt_find_or_add_subnode", "fdt_setprop", "fdt_setprop_u32", "cpu_to_fdt32", "if", "for", "sizeof"})):
        mm = re.search(r"\n(?:static )?(?:void|int) " + fn + r"\((.*?)\)\n\{(.*?)\n\}\n", tc, re.S)
        fbody = mm.group(2) if mm else ""
        fcalls = set(re.findall(r"\b(\w+)\s*\(", fbody))
        check(mm is not None and not re.search(WR, fbody), f"trats.c: `{fn}` has no register write and no GPIO/pinmux call",
              ", ".join(sorted(set(x.group(1) for x in re.finditer(WR, fbody)))))
        check(mm is not None and fcalls <= allowed_calls, f"trats.c: `{fn}` calls only " +
              ", ".join(sorted(allowed_calls - {"if", "while", "for", "sizeof"})), ", ".join(sorted(fcalls - allowed_calls)))
        if fn == "ft_board_setup":
            rets = re.findall(r"\breturn\b([^;]*);", fbody)
            check(mm is not None and rets and all(r.strip() == "0" for r in rets), "`ft_board_setup` always returns 0 (never fails the boot)",
                  ", ".join(r.strip() for r in rets))
    sbl = sbl_path.read_text() if sbl_path.exists() else ""
    check(".arm" in sbl and "ENTRY(save_boot_params)" in sbl, "board/samsung/common/theseus_sbl.S is assembled in ARM mode "
          "(start.S reaches it with a plain `b`)")
    check(re.search(r"obj-\$\(CONFIG_THESEUS_SBL_PARAMS\)\s*\+=\s*\.\./common/theseus_sbl\.o",
                    (SRC / "board/samsung/trats/Makefile").read_text()) is not None,
          "board/samsung/trats/Makefile: theseus_sbl.o is built only with `THESEUS_SBL_PARAMS`")
else:
    check(off("THESEUS_SBL_PARAMS"), "`CONFIG_THESEUS_SBL_PARAMS` is off")
    check("theseus_sbl_regs" not in syms and "ft_board_setup" not in syms, "none of the SBL parameter code is linked")
    check(len(sbp) == 1 and sbp[0][1] == "W", "`save_boot_params` is still the weak one of start.S", " ".join(" ".join(x) for x in sbp))
out.append("")

# ---------------------------------------------------------------- 12. A/B
out += ["## 12. A/B (android_ab, emmc): the only write is the A/B sector of misc", ""]
nmS = run("arm-linux-gnueabihf-nm", "-S", "--defined-only", str(BUILD / "u-boot"))
symtab = {}
for l in nmS.splitlines():
    f = l.split()
    if len(f) == 4:
        symtab.setdefault(f[3], (int(f[0], 16), int(f[1], 16), f[2]))
    elif len(f) == 3:
        symtab.setdefault(f[2], (int(f[0], 16), 0, f[1]))


def read_mem(addr, size):
    """bytes of the ELF image at [addr, addr+size)"""
    d = run("arm-linux-gnueabihf-objdump", "-s", f"--start-address={addr:#x}", f"--stop-address={addr + size:#x}",
            str(BUILD / "u-boot"), check_rc=False)
    buf = {}
    for l in d.splitlines():
        m = re.match(r"\s([0-9a-f]{4,})\s((?:[0-9a-f]{2,8}\s){1,4})", l)
        if not m:
            continue
        a = int(m.group(1), 16)
        hexs = "".join(m.group(2).split())
        for i in range(0, len(hexs), 2):
            buf[a + i // 2] = int(hexs[i:i + 2], 16)
    return bytes(buf.get(addr + i, 0) for i in range(size))


mw_path = SRC / "drivers/mmc/theseus_misc_write.c"
if "ab" in VARIANTS:
    check(on("ANDROID_AB"), "`CONFIG_ANDROID_AB=y`")
    check(cfg.get("ANDROID_AB_BACKUP_OFFSET") in ("0x0", "0"), "`CONFIG_ANDROID_AB_BACKUP_OFFSET=0x0` (no second write location)",
          cfg.get("ANDROID_AB_BACKUP_OFFSET", "unset"))
    check(on("THESEUS_MISC_AB_ONLY"), "`CONFIG_THESEUS_MISC_AB_ONLY=y`")
    check(on("THESEUS_ANDROID_BOOT_MODES"), "`CONFIG_THESEUS_ANDROID_BOOT_MODES=y`")
    check(on("THESEUS_AB_DEFAULT_A_ONLY"), "`CONFIG_THESEUS_AB_DEFAULT_A_ONLY=y`")
    check(off("MMC_WRITE"), "`CONFIG_MMC_WRITE` is still off")
    check(off("USE_BOOTARGS") and "bootargs" not in env, "`CONFIG_USE_BOOTARGS` is off and there is no default `bootargs`",
          env.get("bootargs", ""))
    kc = (SRC / "drivers/mmc/Kconfig").read_text()
    km = re.search(r"config THESEUS_MISC_AB_ONLY\n(.*?)\n\n", kc, re.S)
    check(km is not None and re.search(r"depends on [^\n]*!MMC_WRITE", km.group(1)) is not None,
          "drivers/mmc/Kconfig: `THESEUS_MISC_AB_ONLY` depends on `!MMC_WRITE`")
    mk2 = (SRC / "drivers/mmc/Makefile").read_text()
    check(re.search(r"obj-\$\(CONFIG_\$\(PHASE_\)THESEUS_MISC_AB_ONLY\)\s*\+=\s*theseus_misc_write\.o", mk2) is not None,
          "drivers/mmc/Makefile: `theseus_misc_write.o` is built only with `THESEUS_MISC_AB_ONLY`")

    mw = mw_path.read_text() if mw_path.exists() else ""
    code = strip_c_comments(mw)
    check(re.search(r'#define THESEUS_MISC_NAME\t"misc"\n', mw) is not None, 'guard: the partition name is `"misc"` (exact match)')
    check(re.search(r"#define THESEUS_MISC_AB_SECTOR\t4\t", mw) is not None,
          "guard: the offset is 4 sectors (2048 bytes = offsetof(struct bootloader_message_ab, slot_suffix))")
    check(re.search(r"#define THESEUS_MISC_BLKSZ\t512\n", mw) is not None, "guard: the sector size is 512")
    al = c_func(code, "theseus_misc_ab_allowed") or ""
    conds = [
        (r"\tif \(blkcnt != 1\)\n\t\treturn -EPERM;", "exactly 1 block"),
        (r"\tif \(desc->blksz != THESEUS_MISC_BLKSZ \|\| desc->hwpart != 0\)\n\t\treturn -EPERM;",
         "512-byte blocks, user area only (hwpart 0: not boot0, boot1 or RPMB)"),
        (r"\tif \(part_get_info_by_name\(desc, THESEUS_MISC_NAME, &misc\) < 0\)\n\t\treturn -EPERM;", "a partition named misc exists"),
        (r"\tif \(desc->part_type != PART_TYPE_EFI\)\t/\*[^\n]*\n\t\treturn -EPERM;|\tif \(desc->part_type != PART_TYPE_EFI\)\n\t\treturn -EPERM;",
         "the partition table is a GPT"),
        (r"\tif \(misc\.blksz != THESEUS_MISC_BLKSZ \|\|\n\t    misc\.size < THESEUS_MISC_AB_SECTOR \+ 1\)\n\t\treturn -EPERM;", "misc has at least 5 sectors"),
        (r"\tif \(start != misc\.start \+ THESEUS_MISC_AB_SECTOR\)\n\t\treturn -EPERM;", "the position is exactly the start of misc + 4"),
        (r"\tif \(w\[1\] != BOOT_CTRL_MAGIC\)\n\t\treturn -EPERM;", "bytes 4-7 of the data are the A/B magic (BOOT_CTRL_MAGIC)"),
    ]
    for pat, why in conds:
        check(re.search(pat, mw) is not None, f"guard `theseus_misc_ab_allowed()`: {why}")
    rets = re.findall(r"\breturn\b([^;]*);", al)
    check(rets and all(r.strip() == "-EPERM" for r in rets[:-1]) and rets[-1].strip() == "0" and len(rets) == len(conds) + 1,
          "guard: every failed condition returns `-EPERM`; only passing all of them returns 0", ", ".join(r.strip() for r in rets))
    bw = c_func(code, "theseus_mmc_misc_bwrite") or ""
    check(re.search(r"\tif \(theseus_misc_ab_allowed\(desc, start, blkcnt, src\)\) \{\n.*?\n\t\treturn 0;\n\t\}", bw, re.S) is not None
          and bw.find("theseus_misc_ab_allowed(") < bw.find("mmc_send_cmd("),
          "`theseus_mmc_misc_bwrite()`: the guard runs before any command; a refused write returns 0 (0 blocks written)")
    check(re.findall(r"cmd\.cmdidx = (\w+);", bw) == ["MMC_CMD_WRITE_SINGLE_BLOCK"], "it sends only CMD24 (single block write)",
          ", ".join(re.findall(r"cmd\.cmdidx = (\w+);", bw)))
    check("data.blocks = 1;" in bw and "data.blocksize = THESEUS_MISC_BLKSZ;" in bw and bw.count("mmc_send_cmd(") == 1,
          "the data is 1 block of 512 bytes, sent with one command")
    check(not re.search(r"erase|ERASE|trim|TRIM|discard|DISCARD|sanitize|SANITIZE|SECURE", code),
          "theseus_misc_write.c (without comments) has no erase, trim, discard, sanitize or secure")
    allowed_calls = {"theseus_misc_ab_allowed", "printf", "dev_get_uclass_plat", "find_mmc_device", "blk_select_hwpart_devnum",
                     "mmc_set_blocklen", "mmc_send_cmd", "mmc_poll_for_busy", "if"}
    bcalls = set(re.findall(r"\b(\w+)\s*\(", strip_c_strings(bw)))
    check(bcalls <= allowed_calls, "`theseus_mmc_misc_bwrite()` calls only " + ", ".join(sorted(allowed_calls - {"if"})),
          ", ".join(sorted(bcalls - allowed_calls)))

    check(symtab.get("theseus_mmc_misc_bwrite", (0, 0, ""))[2] == "T", "u-boot ELF: `theseus_mmc_misc_bwrite` is a global function")
    ops = symtab.get("mmc_blk_ops")
    if ops and ops[1]:
        raw = read_mem(ops[0], ops[1])
        words = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw) - 3, 4)]
        names = {v[0]: k for k, v in symtab.items() if v[2] in ("T", "t")}
        named = [names.get(w & ~1, f"{w:#x}" if w else "NULL") for w in words]
        check(len(words) >= 4 and named[0] == "mmc_bread" and named[1] == "theseus_mmc_misc_bwrite" and named[2] == "NULL",
              "u-boot ELF: `mmc_blk_ops` = {read: `mmc_bread`, write: `theseus_mmc_misc_bwrite`, erase: NULL, ...}", ", ".join(named))
        check(not any(n in ("mmc_bwrite", "mmc_berase") for n in named), "u-boot ELF: `mmc_blk_ops` has no `mmc_bwrite`/`mmc_berase`")
    else:
        check(False, "u-boot ELF: `mmc_blk_ops` and its size are found")

    d = disasm("theseus_mmc_misc_bwrite")
    ins = insns(d)
    dcalls = sorted(set(re.findall(r"<([A-Za-z_][\w.]*)>", " ".join(i for i in ins if re.match(r"b(l|lx|eq|ne|cs|cc|hi|ls|ge|lt|gt|le)?(\.w)?\s", i))))
                    - {"theseus_mmc_misc_bwrite"})
    dcalls = [c for c in dcalls if not c.startswith("theseus_mmc_misc_bwrite+")]
    allowed_d = {"part_get_info_by_name", "printf", "find_mmc_device", "dev_get_uclass_plat", "blk_select_hwpart_devnum", "mmc_set_blocklen",
                 "mmc_send_cmd", "mmc_poll_for_busy", "theseus_misc_ab_allowed"}
    check("theseus_mmc_misc_bwrite>:" in d and set(dcalls) <= allowed_d, "disassembly: it calls only " + ", ".join(sorted(allowed_d)),
          ", ".join(dcalls))
    if "theseus_misc_ab_allowed" in dcalls:
        d += disasm("theseus_misc_ab_allowed")
        ins = insns(d)
    imm = lambda v: any(re.search(r"#%d\b" % v, i) and re.match(r"(cmp|cmn|mov|movs|movw|add|adds)(\.w)?\s", i) for i in ins)
    check(any(re.match(r"cmp(\.w)?\s+r\d+, #1\b", i) for i in ins), "disassembly: `cmp rX, #1` (length must be 1)")
    check(any(re.match(r"adds?(\.w)?\s+r\d+, r\d+, #4\b", i) or re.match(r"adds?(\.w)?\s+r\d+, #4\b", i) for i in ins),
          "disassembly: `add ..., #4` (start of misc + 4)")
    check(imm(24) and not any(imm(v) for v in (25, 32, 33, 35, 36, 38)),
          "disassembly: the only command number is 24 (WRITE_SINGLE_BLOCK): no 25 (multiple blocks), 32/33/35/36/38 (erase)")
    words = [int(w, 16) for w in re.findall(r"\.word\s+0x([0-9a-f]+)", d)]
    check(0x42414342 in words, "disassembly: the literal pool has `BOOT_CTRL_MAGIC` (0x42414342)")
    check(any(read_mem(w, 5) == b"misc\0" for w in words), "disassembly: the literal pool points to the string `misc`")
    check(sum(1 for i in ins if re.match(r"cmp(\.w)?\s+r\d+, #512\b", i)) >= 2, "disassembly: block sizes are compared (`cmp ..., #512`: device and misc)")
    check(any(re.match(r"cmp(\.w)?\s+r\d+, #5\b", i) for i in ins), "disassembly: the partition table type is compared (`cmp ..., #5` = PART_TYPE_EFI)")

    full = run("arm-linux-gnueabihf-objdump", "-d", str(BUILD / "u-boot"))
    callers, cur = {}, None
    for l in full.splitlines():
        m = re.match(r"[0-9a-f]+ <([^>]+)>:", l)
        if m:
            cur = m.group(1)
            continue
        m = re.search(r"\tb(?:l|lx)?(?:\.w)?\s+[0-9a-f]+ <(blk_dwrite|blk_write|blk_write_devnum|blk_derase|blk_erase|blk_erase_devnum)>", l)
        if m and cur != m.group(1):
            callers.setdefault(m.group(1), set()).add(cur)
    wcallers = sorted(set().union(*[callers.get(k, set()) for k in ("blk_dwrite", "blk_write", "blk_write_devnum")])
                      - {"blk_dwrite", "blk_write", "blk_write_devnum"})
    ecallers = sorted(set().union(*[callers.get(k, set()) for k in ("blk_derase", "blk_erase", "blk_erase_devnum")])
                      - {"blk_derase", "blk_erase", "blk_erase_devnum"})
    # every block write ends in the device's .write: for MMC the guarded
    # theseus_mmc_misc_bwrite; blk_partition (disk_blk_write) and blkmap
    # (blkmap_linear_write) only translate the position for the device below
    OK_W = {"ab_select_slot", "ab_control_store", "__bcb_store", "bcb_store", "blk_common_cmd", "blkmap_linear_write", "disk_blk_write"}
    check(set(wcallers) <= OK_W, "disassembly: block writes are called only by the A/B metadata (`ab_select_slot`), `bcb store` "
          "(refused by the guard), `blk_common_cmd` (blkmap) and `disk_blk_write`/`blkmap_linear_write` (pass-through)", ", ".join(wcallers))
    blkdrv = sorted(k[len("_u_boot_list_2_driver_2_"):] for k in syms if k.startswith("_u_boot_list_2_driver_2_"))
    STORAGE_OK = {"mmc_blk", "blk_partition", "blkmap_blk", "blkmap_root", "mmc_bootdev", "exynos_dwmmc_drv", "s5p_sdhci_drv"}
    storage = [x for x in blkdrv if re.search(r"(^|_)(blk|usb_storage|storage|scsi|sata|ahci|nvme|ide|virtio|mtd|ubi|spi_flash|sf|nand|dwmmc)(_|$)", x)
               or x.endswith("mmc_drv")]
    check(set(storage) <= STORAGE_OK, "u-boot ELF: the only block/storage drivers are `mmc_blk`, `blk_partition` and `blkmap`",
          ", ".join(storage))
    out.append("Callers of block writes (for review): " + (", ".join(f"`{c}`" for c in wcallers) or "none") +
               "; callers of block erase: " + (", ".join(f"`{c}`" for c in ecallers) or "none") + " (`.erase` is NULL: always -ENOSYS)")
    out.append("")

    bm = (SRC / "boot/bootmeth_android.c").read_text()
    check(re.search(r'CONFIG_IS_ENABLED\(THESEUS_ANDROID_BOOT_MODES\) &&\n\t    !strcmp\("bootonce-bootloader", command\)\) \{.*?priv->boot_mode = ANDROID_BOOT_MODE_RECOVERY;', bm, re.S) is not None,
          "bootmeth_android.c: `bootonce-bootloader` boots recovery (no BCB clear, no fastboot)")
    check(re.search(r'!strcmp\("boot-recovery", command\) \|\|\n\t\t   \(CONFIG_IS_ENABLED\(THESEUS_ANDROID_BOOT_MODES\) &&\n\t\t    theseus_sbl_recovery\(\)\)\)', bm) is not None,
          "bootmeth_android.c: the SBL's `bootmode=2` boots recovery like the BCB's `boot-recovery`")
    check(re.search(r'priv->boot_mode == ANDROID_BOOT_MODE_NORMAL && theseus_sbl_charger\(\)\) \{\n\t\tret = bootflow_cmdline_set_arg\(bflow, "androidboot.mode",\n\t\t\t\t\t       "charger", false\);', bm) is not None,
          "bootmeth_android.c: `androidboot.mode=charger` only for a normal boot with `theseus_sbl_charger()` (recovery wins)")
    rd = re.search(r"\nstatic int android_read_bootflow\(.*?\n\}\n", bm, re.S)
    rdb = rd.group(0) if rd else ""
    check(rd is not None and rdb.count("bcb_store(") == 1 and re.search(r"if \(priv->boot_mode == ANDROID_BOOT_MODE_BOOTLOADER\) \{\n\t\t/\* Clear BCB \*/", rdb) is not None,
          "bootmeth_android.c: upstream's BCB clear (`bcb_store()`) runs only in BOOTLOADER mode, which this configuration never enters")
    for fn, allowed_calls in (("theseus_sbl_recovery", {"memcmp", "if", "while", "for"}), ("theseus_sbl_charger", set())):
        fbody = c_func(strip_c_strings(tc), fn)
        fcalls = set(re.findall(r"\b(\w+)\s*\(", fbody or ""))
        check(fbody is not None and not re.search(WR, fbody), f"trats.c: `{fn}` has no register write and no GPIO/pinmux call")
        check(fbody is not None and fcalls <= allowed_calls, f"trats.c: `{fn}` calls only " +
              (", ".join(sorted(allowed_calls - {"if", "while", "for"})) or "nothing"), ", ".join(sorted(fcalls - allowed_calls)))
        check(fbody is not None and not re.search(r"\btheseus_(atags|rst_stat|inform|atags_len|atags_status)\s*(\[[^\]]*\])?\s*([-+|&^]?=)(?!=)", fbody),
              f"trats.c: `{fn}` does not change the captured values")
        dd = disasm(fn)
        dc = [c for c in sorted(set(re.findall(r"<([A-Za-z_][\w.]*)>", dd)) - {fn}) if not c.startswith(fn + "+")]
        check(fn + ">:" in dd and set(dc) <= {"memcmp"}, f"disassembly: `{fn}` calls at most memcmp", ", ".join(dc))
    ch = c_func(tc, "theseus_sbl_charger") or ""
    check(re.search(r"return !\(theseus_rst_stat & THESEUS_RST_SWRESET\) &&\n\t       theseus_inform\[2\] == 1;", ch) is not None
          and re.search(r"#define THESEUS_RST_SWRESET\tBIT\(29\)", tc) is not None,
          "charger condition: RST_STAT without SWRESET (bit 29) and INFORM2 == 1")
    rc = c_func(tc, "theseus_sbl_recovery") or ""
    check('"bootmode=2"' in rc and "THESEUS_ATAG_CMDLINE" in rc and re.search(r"#define THESEUS_ATAG_CMDLINE\t0x54410009", tc) is not None
          and "c[-1] != ' '" in rc and "c[n] == ' '" in rc,
          "recovery condition: the whole word `bootmode=2` in ATAG_CMDLINE (0x54410009)")
    check(b"bootmode=2" in binstr, "u-boot.bin has the string `bootmode=2`")

    abc = (SRC / "boot/android_ab.c").read_text()
    dm = re.search(r"#if CONFIG_IS_ENABLED\(THESEUS_AB_DEFAULT_A_ONLY\)\n(.*?)#endif", abc, re.S)
    dmb = dm.group(1) if dm else ""
    check(dm is not None and "abc->slot_info[0].priority = 7;" in dmb
          and re.search(r"for \(i = 1; i < abc->nb_slot; \+\+i\) \{\n\t\tabc->slot_info\[i\]\.priority = 0;\n\t\tabc->slot_info\[i\]\.tries_remaining = 0;\n\t\tabc->slot_info\[i\]\.successful_boot = 0;\n\t\}", dmb) is not None,
          "android_ab.c: blank or corrupt metadata makes only slot a bootable (a: priority 7, tries 7; others: 0, 0, 0; as AOSP libboot_control)")
    check(re.search(r"\.priority = 15,\n\t\t\.tries_remaining = 7,\n\t\t\.successful_boot = 0,", abc) is not None and dm is not None
          and abc.find("abc->slot_info[i] = metadata;") < abc.find("#if CONFIG_IS_ENABLED(THESEUS_AB_DEFAULT_A_ONLY)")
          < abc.find("abc->crc32_le = ab_control_compute_crc(abc);", abc.find("static int ab_control_default")),
          "android_ab.c: the override comes after upstream's defaults and before the CRC")
else:
    check(off("THESEUS_MISC_AB_ONLY") and off("ANDROID_AB"), "`ANDROID_AB` and `THESEUS_MISC_AB_ONLY` are off")
    check("theseus_mmc_misc_bwrite" not in syms and "theseus_sbl_recovery" not in syms and "theseus_sbl_charger" not in syms,
          "none of the A/B code is linked")
out.append("")

# ---------------------------------------------------------------- 13. eMMC boot
out += ["## 13. THESEUS_EMMC_LAYOUT_CHECK (emmc): the eMMC is read only with the Theseus GPT", ""]
emc_path = SRC / "cmd/theseus_emmc.c"
bm13 = (SRC / "boot/bootmeth_android.c").read_text()
if "emmc" in VARIANTS:
    check({"android", "ab"} <= VARIANTS, "the emmc configuration includes android and A/B (the misc write guard is checked in section 12)")
    check(on("THESEUS_EMMC_LAYOUT_CHECK") and on("THESEUS_EMMC_LAYOUT_GT_I9100_16GB"),
          "`CONFIG_THESEUS_EMMC_LAYOUT_CHECK=y` with the 16 GB GT-I9100 layout")
    check(cfg.get("THESEUS_EMMC_LAYOUT_DEV") == "0", "`CONFIG_THESEUS_EMMC_LAYOUT_DEV=0` (the internal eMMC is mmc 0)",
          cfg.get("THESEUS_EMMC_LAYOUT_DEV", "unset"))
    check(on("THESEUS_AB_REQUIRE_BOOT_MAGIC"), "`CONFIG_THESEUS_AB_REQUIRE_BOOT_MAGIC=y`")
    check(off("MMC_WRITE"), "`CONFIG_MMC_WRITE` is still off")

    bc = env.get("bootcmd", "")
    check(bc == EMMC_BOOTCMD, "`bootcmd` is exactly the expected eMMC boot command", bc)
    m = re.match(r'^setenv vendor_boot_comp_addr_r 0x[0-9a-f]+; if test -n "\$\{pxe_label_override\}"; then (.*?); else (.*); fi$', bc)
    vol, rest = (m.group(1), m.group(2)) if m else ("", "")
    check(m is not None and "mmc0" not in vol and "theseus_emmc_check" not in vol and vol == "setenv bootmeths extlinux; bootflow scan -b",
          "Volume Down (`pxe_label_override`): only extlinux over boot_targets (mmc1); no eMMC, no eMMC check", vol)
    n_mmc0 = sum(v.count("mmc0") for v in env.values())
    check(n_mmc0 == 1 and EMMC_SCAN in rest,
          "the environment names `mmc0` once: the android-only scan after `theseus_emmc_check` succeeds", f"{n_mmc0} times")
    check(rest.find(EMMC_SCAN) == 0 and rest[len(EMMC_SCAN):] == "; setenv bootmeths 'android extlinux'; bootflow scan -b",
          "Android on the eMMC first, then android and extlinux on the SD card")
    check(EMMC_SCAN.endswith("setenv boot_targets mmc1; fi") and EMMC_SCAN.count("setenv boot_targets") == 2
          and EMMC_SCAN.index("setenv boot_targets mmc0") < EMMC_SCAN.index("bootflow scan -b") < EMMC_SCAN.index("setenv boot_targets mmc1"),
          "boot_targets is mmc0 only around the eMMC scan and back to mmc1 right after it")
    check(env.get("boot_targets", "").split() == ["mmc1"], "`boot_targets` is still only `mmc1`", env.get("boot_targets", ""))

    emc = emc_path.read_text() if emc_path.exists() else ""
    ecode = strip_c_comments(emc)
    tbl = re.search(r"static const struct theseus_emmc_part theseus_emmc_layout\[\] = \{\n(.*?)\n\};", ecode, re.S)
    rows = [(n, int(a), int(b)) for n, a, b in re.findall(r'\{ "(\w+)",\s+(\d+),\s+(\d+) \},', tbl.group(1) if tbl else "")]
    check(rows == EXPECTED_LAYOUT, "cmd/theseus_emmc.c: the layout table is the 18-entry PIT's GPT after MODEM (names, starts, sizes, order)",
          "; ".join(f"{n} {a}+{b}" for n, a, b in sorted(set(rows) ^ set(EXPECTED_LAYOUT))))
    if PIT_CONF is not None:
        pit = []
        for l in PIT_CONF.read_text().splitlines():
            mm = re.match(r"entry\s+name=(\S+)\s+id=\d+\s+start=(\d+)\s+count=(\d+)\s", l + " ")
            if mm:
                pit.append((mm.group(1), int(mm.group(2)), int(mm.group(3))))
        check(rows == pit, f"cmd/theseus_emmc.c: the layout table equals `{PIT_CONF.name}` entry by entry",
              "; ".join(f"{n} {a}+{b}" for n, a, b in sorted(set(rows) ^ set(pit))) or ("no entries" if not pit else ""))
    m2 = re.search(r"#if IS_ENABLED\(CONFIG_THESEUS_EMMC_LAYOUT_GT_I9100_16GB\)\n.*?static const struct theseus_emmc_part theseus_emmc_layout\[\]", emc, re.S)
    check(m2 is not None, "cmd/theseus_emmc.c: the table is the one selected by `THESEUS_EMMC_LAYOUT_GT_I9100_16GB`")
    check(not any(re.match(r"(dtbo|vbmeta)", r[0]) for r in rows), "the layout has no dtbo or vbmeta partition")
    check(not re.search(rb"dtbo_[ab]|vbmeta", binstr), "u-boot.bin has no `dtbo_a`/`dtbo_b`/`vbmeta` string",
          ", ".join(sorted({x.decode() for x in re.findall(rb"dtbo_[ab]|vbmeta\w*", binstr)})))
    check(off("AVB_VERIFY") and off("LIBAVB") and off("CMD_AVB"),
          "`AVB_VERIFY`, `LIBAVB` and `CMD_AVB` are off: bootmeth_android reads no vbmeta, only adds verifiedbootstate=orange")
    rav = re.search(r"#else\nstatic int run_avb_verification\(struct bootflow \*bflow\)\n\{(.*?)\n\}\n#endif /\* AVB_VERIFY \*/", bm13, re.S)
    check(rav is not None and "orange" in rav.group(1) and "part" not in rav.group(1),
          "bootmeth_android.c: without AVB, `run_avb_verification()` only adds orange and looks up no partition")
    # The SBL gives vendor_boot_a and vendor_boot_b the same unique GUID:
    # nothing may find a partition by its GUID.
    # scan_dev_for_boot_part is the distro boot script: it runs only for the
    # extlinux scan of the microSD card and stores the GUID in a variable for
    # extlinux.conf; it never selects a partition by it.
    uu = [k for k, v in env.items() if re.search(r"(?i)partuuid|part\s+uuid|boot_part_uuid|by-partuuid", v + " " + k)
          and k != "scan_dev_for_boot_part"]
    check(not uu and not re.search(r"(?i)uuid", strip_c_comments(bm13)) and not re.search(r"(?i)uuid", ecode)
          and EMMC_SCAN in env.get("bootcmd", ""),
          "nothing finds a partition by PARTUUID (bootcmd, bootmeth_android.c, theseus_emmc.c)", ", ".join(uu))
    check(re.search(r"#define THESEUS_EMMC_DEV\tCONFIG_THESEUS_EMMC_LAYOUT_DEV\n", emc) is not None
          and re.search(r"#define THESEUS_EMMC_BLKSZ\t512\n", emc) is not None,
          "the checked device is `CONFIG_THESEUS_EMMC_LAYOUT_DEV`, with 512-byte sectors")
    lo_ = c_func(ecode, "theseus_emmc_layout_ok") or ""
    econds = [
        (r"\tif \(desc->blksz != THESEUS_EMMC_BLKSZ \|\| desc->hwpart != 0\)\n\t\treturn theseus_emmc_skip\(",
         "user area only (hwpart 0, not boot0/boot1/RPMB), 512-byte sectors"),
        (r"\tfor \(i = 0; i < ARRAY_SIZE\(theseus_emmc_layout\); i\+\+\) \{", "every entry of the table is checked"),
        (r"\t\tif \(part_get_info_by_name\(desc, p->name, &info\) < 0\)\n\t\t\treturn theseus_emmc_skip\(", "every partition exists (exact name)"),
        (r"\t\tif \(desc->part_type != PART_TYPE_EFI\)\n\t\t\treturn theseus_emmc_skip\(", "the partition table is a GPT"),
        (r"\t\tif \(info\.start != p->start \|\| info\.size != p->size\)\n\t\t\treturn theseus_emmc_skip\(", "start and size are identical"),
    ]
    for pat, why in econds:
        check(re.search(pat, lo_) is not None, f"`theseus_emmc_layout_ok()`: {why}")
    erets = [r.strip() for r in re.findall(r"\breturn\b([^;]*);", lo_)]
    check(bool(erets) and erets[-1] == "CMD_RET_SUCCESS" and erets.count("CMD_RET_SUCCESS") == 1 and all(r.startswith("theseus_emmc_skip(") for r in erets[:-1]),
          "`theseus_emmc_layout_ok()`: success only at the end, after every check; every other return goes through `theseus_emmc_skip()`",
          ", ".join(erets))
    sk = c_func(ecode, "theseus_emmc_skip") or ""
    check([r.strip() for r in re.findall(r"\breturn\b([^;]*);", sk)] == ["CMD_RET_FAILURE"] and "mdelay(THESEUS_EMMC_WARN_MS);" in sk,
          "`theseus_emmc_skip()`: warns, waits and always fails")
    dc_ = c_func(ecode, "do_theseus_emmc_check") or ""
    check(dc_.strip() == "return theseus_emmc_layout_ok();", "`theseus_emmc_check` returns the result of the check", dc_.strip())
    ecalls = set(re.findall(r"\b(\w+)\s*\(", re.sub(r"#if IS_ENABLED\(\w+\)", "", strip_c_strings(ecode))))
    e_ok = {"find_mmc_device", "mmc_init", "mmc_get_blk_desc", "part_get_info_by_name", "printf", "mdelay", "ARRAY_SIZE",
            "theseus_emmc_skip", "theseus_emmc_layout_ok", "do_theseus_emmc_check", "U_BOOT_CMD", "if", "for"}
    check(emc != "" and ecalls <= e_ok, "cmd/theseus_emmc.c calls only " + ", ".join(sorted(e_ok - {"if", "for", "U_BOOT_CMD", "ARRAY_SIZE"})),
          ", ".join(sorted(ecalls - e_ok)))
    check(emc != "" and not re.search(r"write|erase|ERASE|trim|TRIM|discard|DISCARD|sanitize|SANITIZE|switch|env_set|run_command", ecode),
          "cmd/theseus_emmc.c (without comments) has no write, erase, trim, discard, sanitize, switch, env_set or run_command")
    check("_u_boot_list_2_cmd_2_theseus_emmc_check" in syms, "u-boot ELF: the `theseus_emmc_check` command is linked")
    de = disasm("do_theseus_emmc_check") + disasm("theseus_emmc_layout_ok") + disasm("theseus_emmc_skip")
    dce = sorted(c for c in set(re.findall(r"<([A-Za-z_][\w.]*)>", de))
                 if not re.match(r"(do_theseus_emmc_check|theseus_emmc_layout_ok|theseus_emmc_skip)(\+|$)", c))
    de_ok = {"find_mmc_device", "mmc_init", "mmc_get_blk_desc", "part_get_info_by_name", "printf", "mdelay", "udelay", "__udelay"}
    check("do_theseus_emmc_check>:" in de and set(dce) <= de_ok, "disassembly: the eMMC check calls only " + ", ".join(sorted(de_ok)),
          ", ".join(dce))

    ab_ = c_func(bm13, "theseus_any_boot_image") or ""
    check(re.search(r'static const char \*const names\[\] = \{\n\t\tBOOT_PART_NAME "_a", BOOT_PART_NAME "_b",\n\t\};', ab_) is not None,
          "`theseus_any_boot_image()` looks only at boot_a and boot_b")
    check("if (blk_read(blk, part.start, 1, buf) != 1)" in ab_ and "found = is_android_boot_image_header(buf);" in ab_ and "bool found = false;" in ab_,
          "`theseus_any_boot_image()` reads the first block of each and decides only by the Android boot image magic")
    ia = re.search(r"\nbool is_android_boot_image_header\(const void \*hdr\)\n\{\n\treturn !memcmp\(ANDR_BOOT_MAGIC, hdr, ANDR_BOOT_MAGIC_SIZE\);\n\}",
                   (SRC / "boot/image-android.c").read_text())
    check(ia is not None, "`is_android_boot_image_header()` compares only the `ANDROID!` magic")
    acalls = set(re.findall(r"\b(\w+)\s*\(", strip_c_strings(ab_)))
    a_ok = {"dev_get_uclass_plat", "malloc", "free", "part_get_info_by_name", "blk_read", "is_android_boot_image_header", "ARRAY_SIZE", "if", "for"}
    check(ab_ != "" and acalls <= a_ok, "`theseus_any_boot_image()` calls only " + ", ".join(sorted(a_ok - {"if", "for", "ARRAY_SIZE"})),
          ", ".join(sorted(acalls - a_ok)))
    rd13 = re.search(r"\nstatic int android_read_bootflow\(.*?\n\}\n", bm13, re.S)
    rb = strip_c_comments(rd13.group(0)) if rd13 else ""
    gate = 'if (CONFIG_IS_ENABLED(THESEUS_AB_REQUIRE_BOOT_MAGIC) &&\n\t    !theseus_any_boot_image(bflow->blk))\n\t\treturn log_msg_ret("theseus boot image", -ENOENT);'
    gi = rb.find(gate)
    check(gi >= 0 and rb.count("theseus_any_boot_image(") == 1 and gi < rb.find("bcb_find_partition_and_load(") < rb.find("android_read_slot_from_bcb("),
          "`android_read_bootflow()`: without a boot image it returns -ENOENT before reading the BCB and before `ab_select_slot()`")
    dr = disasm("android_read_bootflow")
    order = re.findall(r"\tbl(?:x)?(?:\.w)?\s+[0-9a-f]+ <([A-Za-z_][\w.]*)>", dr)
    first = lambda names: min((order.index(n) for n in names if n in order), default=10 ** 6)
    g_at = first({"theseus_any_boot_image", "is_android_boot_image_header", "blk_read"})
    check("android_read_bootflow>:" in dr and g_at < first({"bcb_find_partition_and_load"}) and g_at < first({"ab_select_slot", "android_read_slot_from_bcb"}),
          "disassembly: `android_read_bootflow` checks for a boot image before `bcb_find_partition_and_load` and `ab_select_slot`",
          " -> ".join(order[:12]))
else:
    check(off("THESEUS_EMMC_LAYOUT_CHECK") and off("THESEUS_AB_REQUIRE_BOOT_MAGIC"),
          "`THESEUS_EMMC_LAYOUT_CHECK` and `THESEUS_AB_REQUIRE_BOOT_MAGIC` are off")
    check("_u_boot_list_2_cmd_2_theseus_emmc_check" not in syms and "theseus_any_boot_image" not in syms, "none of the eMMC boot code is linked")
out.append("")

# ---------------------------------------------------------------- 14. booting code
out += ["## 14. THESEUS_SBL_BOOTCODE_CLEAR (emmc)", ""]
BOOTCODE_ADDR = 0x40000000
BOOTCODE_VALUES = (0x66262562, 0x66262563)
bc15 = (SRC / "board/samsung/common/board.c").read_text()
if "emmc" in VARIANTS:
    check(on("THESEUS_SBL_BOOTCODE_CLEAR"), "`CONFIG_THESEUS_SBL_BOOTCODE_CLEAR=y`")

    def hexval(v):
        try:
            return int(v, 16)
        except (TypeError, ValueError):
            return None
    addrs = {k: hexval(env.get(k)) for k in ("kernel_addr_r", "fdt_addr_r", "ramdisk_addr_r", "scriptaddr", "pxefile_addr_r", "loadaddr")}
    m15 = re.search(r"setenv vendor_boot_comp_addr_r (0x[0-9a-f]+);", env.get("bootcmd", ""))
    addrs["vendor_boot_comp_addr_r"] = int(m15.group(1), 16) if m15 else None
    for k in ("TEXT_BASE", "CUSTOM_SYS_INIT_SP_ADDR", "FASTBOOT_BUF_ADDR", "SYS_LOAD_ADDR"):
        addrs["CONFIG_" + k] = hexval(cfg.get(k))
    low = {k: v for k, v in addrs.items() if v is None or v < BOOTCODE_ADDR + 0x8000}
    check(not low, "U-Boot's load addresses, stack and TEXT_BASE are all at 0x40008000 or above (nothing is put at 0x40000000)",
          ", ".join(f"{k}={'unset' if v is None else hex(v)}" for k, v in low.items()))
    ms = (SRC / "common/memsize.c").read_text()
    grm = re.search(r"\nlong get_ram_size\(long \*base, long maxsize\)\n\{(.*?)\n\}\n", ms, re.S)
    gr = grm.group(1) if grm else ""
    check(gr.count("*base = save_base;") == 2 and "save_base = *addr;" in gr and "*addr = 0;" in gr and "don't restore save_base in this case" in gr,
          "`get_ram_size()` (dram_init) writes 0 to 0x40000000 only for a moment and restores it on every return path")
    th_src = [p for p in (SRC / "board/samsung/trats").glob("*") if p.is_file()] + \
             [SRC / p for p in ("drivers/mmc/theseus_misc_write.c", "cmd/theseus_emmc.c", "board/samsung/common/theseus_sbl.S") if (SRC / p).exists()]
    mentions = []
    for p in th_src:
        for ln in strip_c_comments(p.read_text(errors="replace")).splitlines():
            if re.search(r"0x40000000\b|0x6626256[0-9a-f]", ln, re.I):
                mentions.append(ln.strip())
    check(sorted(mentions) == sorted(["#define THESEUS_ATAG_LOW\t0x40000000", "#define THESEUS_SBL_BOOTCODE_ADDR\t0x40000000",
                                      "#define THESEUS_SBL_BOOTCODE_ERASE\t0x66262562", "#define THESEUS_SBL_BOOTCODE_ERASE_ONLY\t0x66262563"]),
          "the Theseus code names 0x40000000 and the booting codes only in the ATAG lower bound and the three definitions of the clear",
          "; ".join(mentions))
    cl = c_func(tc, "theseus_sbl_bootcode_clear") or ""
    clc = strip_c_strings(cl)
    check(re.search(r"#define THESEUS_SBL_BOOTCODE_ADDR\t0x40000000\n#define THESEUS_SBL_BOOTCODE_ERASE\t0x66262562\n#define THESEUS_SBL_BOOTCODE_ERASE_ONLY\t0x66262563\n", tc) is not None,
          "address 0x40000000; the two values are 0x66262562 and 0x66262563")
    check(cl.startswith("\n\tu32 v = readl(THESEUS_SBL_BOOTCODE_ADDR);\n\n\tif (v != THESEUS_SBL_BOOTCODE_ERASE &&\n\t    v != THESEUS_SBL_BOOTCODE_ERASE_ONLY)\n\t\treturn;\n\twritel(0, THESEUS_SBL_BOOTCODE_ADDR);\n"),
          "`theseus_sbl_bootcode_clear()` reads first and writes only 0, to the same address, only for one of the two values")
    check(clc.count("writel(") == 1 and not re.search(r"\b(write[bwq]?|memset|memcpy|blk_|mmc_|raw_write|__raw)\w*\s*\(", clc.replace("writel(0, THESEUS_SBL_BOOTCODE_ADDR)", "")),
          "`theseus_sbl_bootcode_clear()` has that one writel and no other write or storage call")
    check("flush_dcache_range(THESEUS_SBL_BOOTCODE_ADDR,\n\t\t\t   THESEUS_SBL_BOOTCODE_ADDR + ARCH_DMA_MINALIGN);" in cl,
          "the cache line is flushed after the write (the 0 is in DRAM before the reset)")
    ccalls = set(re.findall(r"\b(\w+)\s*\(", clc)) - {"if"}
    check(ccalls <= {"readl", "writel", "flush_dcache_range", "printf"}, "`theseus_sbl_bootcode_clear()` calls only readl, writel, flush_dcache_range and printf",
          ", ".join(sorted(ccalls)))
    qd = c_func(tc, "board_quiesce_devices")
    check(qd is not None and qd.strip() == "theseus_sbl_bootcode_clear();", "`board_quiesce_devices()` (bootm_final, before the OS) clears",
          (qd or "not found").strip())
    bf = c_func((SRC / "boot/bootm.c").read_text(), "bootm_final") or ""
    check("board_quiesce_devices();" in bf, "`bootm_final()` calls `board_quiesce_devices()`")
    al = (SRC / "arch/arm/lib/bootm.c").read_text()
    check(re.search(r"bootm_final\(flag\);\n\tcleanup_before_linux\(\);", al) is not None, "ARM `boot_jump_linux()` calls `bootm_final()` before the kernel")
    rm = c_func(bc15, "reset_misc") or ""
    check(re.search(r"^\n\tstruct gpio_desc gpio = \{\};\n\tint node;\n\n#if IS_ENABLED\(CONFIG_THESEUS_SBL_BOOTCODE_CLEAR\)\n\t/\*[^\n]*\*/\n\ttheseus_sbl_bootcode_clear\(\);\n#endif\n", rm) is not None,
          "`reset_misc()` (do_reset, before U-Boot resets) clears first")
    rs = (SRC / "arch/arm/lib/reset.c").read_text()
    check(re.search(r"\treset_misc\(\);\n\treset_cpu\(\);", rs) is not None, "`do_reset()` calls `reset_misc()` and then `reset_cpu()`")
    for fn in ("theseus_sbl_bootcode_clear", "board_quiesce_devices", "reset_misc"):
        check(fn in syms, f"u-boot ELF: `{fn}` is there")
    d15 = disasm("theseus_sbl_bootcode_clear")
    ins15 = insns(d15)
    st15 = [i for i in ins15 if re.match(r"str[bhd]?\b|stm|push", i)]
    check("theseus_sbl_bootcode_clear>:" in d15 and len([i for i in st15 if not i.startswith(("push", "stmdb\tsp", "str\tlr"))]) == 1,
          "disassembly: exactly one store (the 0)", "; ".join(st15))
    calls15 = [c for c in sorted(set(re.findall(r"<([A-Za-z_][\w.]*)>", d15)) - {"theseus_sbl_bootcode_clear"})
               if not c.startswith("theseus_sbl_bootcode_clear+")]
    check(set(calls15) <= {"flush_dcache_range", "printf"}, "disassembly: it calls only flush_dcache_range and printf", ", ".join(calls15))
    lits = set()
    for ln in d15.splitlines():
        m = re.match(r"\s*[0-9a-f]+:\t([0-9a-f]{8})\s+\.word\t0x([0-9a-f]+)", ln)
        if m:
            lits.add(int(m.group(2), 16))
    # gcc tests "v == 0x66262562 || v == 0x66262563" as (v - 0x66262562) <= 1
    neg = (-BOOTCODE_VALUES[0]) & 0xffffffff
    base_reg = [m.group(1) for i in ins15 for m in [re.match(r"mov(?:\.w|w)?\s+(r\d+), #1073741824\b", i)] if m]
    two_vals = all(v in lits for v in BOOTCODE_VALUES) or (
        neg in lits and any(re.match(r"cmp\s+r\d+, #1$", i) for i in ins15) and any(i.startswith("bhi") for i in ins15)
        and BOOTCODE_VALUES[1] - BOOTCODE_VALUES[0] == 1)
    check(len(base_reg) == 1 and two_vals, "disassembly: the address is 0x40000000 and the condition is 0x66262562 or 0x66262563",
          ", ".join(hex(v) for v in sorted(lits)))
    zero_store = [i for i in ins15 if re.match(r"str\s", i)]
    ok_store = False
    if len(zero_store) == 1 and len(base_reg) == 1:
        zs = re.match(r"str\s+(r\d+), \[(r\d+), #0\]$", zero_store[0])
        if zs and zs.group(2) == base_reg[0]:
            k = ins15.index(zero_store[0])
            w = [x for x in ins15[:k] if re.match(rf"[a-z.]+\s+{zs.group(1)}\b", x) and not x.startswith(("cmp", "str"))]
            ok_store = bool(w) and re.match(rf"movs?\s+{zs.group(1)}, #0$", w[-1]) is not None
    check(ok_store, "disassembly: the one write is a 32-bit `str` of a `mov rN, #0` to the 0x40000000 register", "; ".join(zero_store))
    dq = disasm("board_quiesce_devices")
    check("board_quiesce_devices>:" in dq and "theseus_sbl_bootcode_clear" in dq, "disassembly: `board_quiesce_devices` calls or jumps to the clear")
    order15 = re.findall(r"\tb(?:l|lx)?(?:\.w)?\s+[0-9a-f]+ <([A-Za-z_][\w.]*)>", disasm("reset_misc"))
    check(bool(order15) and order15[0] == "theseus_sbl_bootcode_clear", "disassembly: the first call of `reset_misc` is the clear", " -> ".join(order15[:5]))
else:
    check(off("THESEUS_SBL_BOOTCODE_CLEAR") and "theseus_sbl_bootcode_clear" not in syms, "`THESEUS_SBL_BOOTCODE_CLEAR` is off and not linked")
out.append("")

# ---------------------------------------------------------------- 15. device tree
out += ["## 15. Device tree", ""]
dtree = cfg.get("DEFAULT_DEVICE_TREE", "").strip('"')
check(dtree == "exynos4210-trats", "`CONFIG_DEFAULT_DEVICE_TREE` is `exynos4210-trats`", dtree)
out.append("")

failed = bool(errors)
ok_overall = failed if EXPECT_FAIL else not failed
title = "control build (must fail)" if EXPECT_FAIL else "Exynos Theseus GT-I9100 U-Boot"
total = len([l for l in out if l.startswith("- ")])
head = [f"# Write path verification: {title}", "",
        f"> Result: {'**as expected**' if ok_overall else '**NOT as expected**'}. "
        f"{len(errors)} of {total} checks failed." if failed else
        f"> Result: {'**as expected**' if ok_overall else '**NOT as expected**'}. All {total} checks passed.", ""]
if failed:
    head += ["## Failed checks", ""] + [f"- {e}" for e in errors] + [""]
REPORT.write_text("\n".join(head + out) + "\n", encoding="utf-8")
print(head[2])
sys.exit(0 if ok_overall else 5)
