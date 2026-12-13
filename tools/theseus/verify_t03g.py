#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
"""Check that an Exynos Theseus GT-N7100 (t03g) U-Boot build cannot write the eMMC.

Usage:
  verify_t03g.py SRC BUILD REPORT.md [--expect-fail]
  verify_t03g.py SRC BUILD REPORT.md --mutations

BUILD must hold .config, u-boot-initial-env, u-boot.dtb and u-boot (ELF).

Rules:
  1. configuration: the environment is not stored anywhere; no MMC write,
     erase, hardware partitioning, GPT, ext4/FAT write, DFU, thor, UMS,
     fastboot, USB or EFI; the eMMC host driver (dw_mmc) is not even built;
     linked at 0x40008000, where sboot loads it; boots only from the SD card
     (mmc1); none of the Trats2 bootargs.
  2. default environment: only mmc1 is scanned; no write or download command.
  3. device tree: the eMMC host (dwmmc@12550000) is disabled; the only
     enabled MMC host is the SD card's sdhci@12530000; no mmc0 alias.
  4. symbols: no dw_mmc function, no MMC write/erase, no write or download
     command.
  5. source: with THESEUS_T03G, trats2.c leaves the GPIO pulls, the board
     revision pins and the PMU INFORM registers alone; theseus_t03g.c only
     writes the frame buffer that sboot names, after range checks, and makes
     no register, MMC, block, I2C, PMIC or GPIO call; sboot's command line
     has its serial number masked before it goes into the device tree.
--mutations: break a copy of those inputs one way at a time; every mutation
must make the verification fail.
"""
from __future__ import annotations
import copy
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------- inputs

def load_config(path: Path) -> dict:
    cfg = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^CONFIG_([A-Za-z0-9_]+)=(.*)$", line)
        if m:
            cfg[m.group(1)] = m.group(2)
            continue
        m = re.match(r"^# CONFIG_([A-Za-z0-9_]+) is not set$", line)
        if m:
            cfg[m.group(1)] = "n"
    return cfg


def load_env(path: Path) -> dict:
    env = {}
    for item in path.read_bytes().replace(b"\0", b"\n").decode(errors="replace").splitlines():
        if "=" in item:
            k, v = item.split("=", 1)
            env[k] = v
    return env


def fdt(dtb: Path, *args) -> str | None:
    r = subprocess.run(["fdtget", str(dtb), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def load_dtb(dtb: Path) -> dict:
    nodes = (fdt(dtb, "-l", "/") or "").split()
    info = {"hosts": {}, "aliases": {}}
    for n in nodes:
        compat = fdt(dtb, f"/{n}", "compatible") or ""
        if re.search(r"sdhci|mshc|dw-mmc|dwmmc|mmc", compat + " " + n):
            info["hosts"][n] = (compat, fdt(dtb, f"/{n}", "status") or "okay")
    for a in (fdt(dtb, "-p", "/aliases") or "").split():
        info["aliases"][a] = fdt(dtb, "/aliases", a)
    return info


def load_syms(elf: Path) -> set:
    r = subprocess.run(["arm-linux-gnueabihf-nm", str(elf)], capture_output=True, text=True, check=True)
    return {line.split()[-1] for line in r.stdout.splitlines() if line.strip()}


def load_all(src: Path, build: Path) -> dict:
    return {
        "cfg": load_config(build / ".config"),
        "env": load_env(build / "u-boot-initial-env"),
        "dtb": load_dtb(build / "u-boot.dtb"),
        "syms": load_syms(build / "u-boot"),
        "trats2_c": (src / "board/samsung/trats2/trats2.c").read_text(),
        "trats2_h": (src / "include/configs/trats2.h").read_text(),
        "t03g_c": (src / "board/samsung/trats2/theseus_t03g.c").read_text()
                  if (src / "board/samsung/trats2/theseus_t03g.c").exists() else "",
    }

# ---------------------------------------------------------------- rules

MUST_BE_OFF = {
    "CMD_SAVEENV": "saveenv / env save", "CMD_ERASEENV": "env erase",
    "MMC_WRITE": "MMC block writes and erase", "MMC_HW_PARTITIONING": "mmc hwpartition",
    "SUPPORT_EMMC_BOOT": "EXT_CSD boot settings", "CMD_MMC_SWRITE": "mmc swrite",
    "CMD_MMC_RPMB": "mmc rpmb", "CMD_GPT": "gpt write", "CMD_MBR": "mbr write",
    "CMD_EXT4_WRITE": "ext4write", "EXT4_WRITE": "ext4 writes", "FAT_WRITE": "fatwrite",
    "CMD_UNZIP": "gzwrite", "CMD_MTD": "mtd", "DFU": "DFU", "CMD_DFU": "dfu", "DFU_MMC": "DFU MMC backend",
    "CMD_THOR_DOWNLOAD": "thor download", "USB_FUNCTION_MASS_STORAGE": "UMS", "CMD_USB_MASS_STORAGE": "ums",
    "FASTBOOT": "fastboot", "CMD_FASTBOOT": "fastboot command", "USB_GADGET": "USB gadget", "USB": "USB",
    "EFI_LOADER": "EFI loader", "CMD_BOOTEFI": "bootefi", "BOOTMETH_EFI_BOOTMGR": "EFI bootmgr",
    "BOOTMETH_VBE": "VBE", "CMD_LOADB": "loadb", "CMD_LOADS": "loads",
    "MMC_DW": "the eMMC host driver (dw_mmc)", "MMC_DW_EXYNOS": "the eMMC host driver (Exynos dw_mmc)",
    "USE_BOOTARGS": "the Trats2 default bootargs", "ARCH_FIXUP_FDT_MEMORY": "rewriting the kernel DTB memory node",
}
MUST_BE = {
    "THESEUS_T03G": "y", "THESEUS_READONLY_CMDS": "y", "THESEUS_MMC_READONLY": "y", "ENV_IS_NOWHERE": "y", "TEXT_BASE": "0x40008000",
    "DEFAULT_DEVICE_TREE": '"exynos4412-n710x-theseus"', "OF_BOARD_SETUP": "y",
    "MMC": "y", "CMD_MMC": "y", "MMC_SDHCI": "y", "MMC_SDHCI_S5P": "y", "CMD_SYSBOOT": "y",
    "CMD_BOOTZ": "y", "FS_EXT4": "y", "CMD_EXT4": "y", "FS_FAT": "y", "CMD_FAT": "y",
}
ENV_FORBIDDEN = [r"\bmmc\s+(write|erase|swrite|hwpartition|partconf|bootbus|rst-function|wp)\b",
                 r"\bgpt\b", r"\bmbr\b", r"\bums\b", r"\bdfu\b", r"\bthor", r"\bfastboot\b",
                 r"ext4write", r"fatwrite", r"\bsaveenv\b", r"\benv\s+(save|erase)\b",
                 r"\bmw(\.[bwlq])?\b", r"\bcp(\.[bwlq])?\b", r"\berase\b", r"\bgzwrite\b",
                 r"\bmmc0\b", r"\bmmc\s+dev\s+0\b", r"\bblkmap\b"]
SYM_FORBIDDEN_RE = [r"^dwmci_", r"^exynos_dwmci", r"^mmc_bwrite$", r"^mmc_berase$", r"^mmc_write_blocks$",
                    r"^mmc_erase_t$", r"^mmc_hwpart_config$", r"^mmc_set_part_conf$",
                    r"^do_mmc_(write|erase|swrite|hwpartition|partconf|bootbus|rst_func)$",
                    r"^do_gpt$", r"^do_dfu$", r"^do_thor_down$", r"^do_usb_mass_storage$",
                    r"^do_ext4_write$", r"^do_fat_fswrite$", r"^do_env_save$", r"^do_env_erase$",
                    r"^do_mem_mw$", r"^do_mem_cp$", r"^do_fastboot$", r"^do_bootefi$"]


def c_func(text: str, name: str) -> str | None:
    m = re.search(r"^[a-z][^\n;]*\b" + re.escape(name) + r"\([^)]*\)\s*\{", text, re.M)
    if not m:
        return None
    i, depth = m.end(), 1
    while depth and i < len(text):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[m.end():i - 1]


def verify(d: dict) -> list:
    """return [(ok, description, detail)]"""
    r = []
    chk = lambda ok, desc, det="": r.append((bool(ok), desc, det))
    cfg, env, dtb, syms = d["cfg"], d["env"], d["dtb"], d["syms"]
    # 1. config
    for k in sorted(k for k in cfg if k.startswith("ENV_IS_IN_")):
        chk(cfg[k] == "n", f"`CONFIG_{k}` is off (the environment is not stored on a device)", cfg[k])
    for k, why in sorted(MUST_BE_OFF.items()):
        v = cfg.get(k)
        chk(v in (None, "n"), f"`CONFIG_{k}` is off: {why}", "" if v in (None, "n") else f"set to {v}")
    for k, want in sorted(MUST_BE.items()):
        chk(cfg.get(k) == want, f"`CONFIG_{k}={want}`", f"set to {cfg.get(k)}")
    # 2. default environment
    chk(env.get("boot_targets", "").split() == ["mmc1"], "`boot_targets` is only mmc1", env.get("boot_targets"))
    bc = env.get("bootcmd", "")
    chk("run bootcmd_mmc1" in bc and re.fullmatch(r"(theseus_mark \d+|if mmc dev 1|then|else|fi|run bootcmd_mmc1|"
        r"if test -e mmc 1:1 /extlinux/extlinux\.conf|[; ]+)+", bc) is not None,
        "`bootcmd` consists only of theseus_mark, `mmc dev 1`, `test -e mmc 1:1 .../extlinux.conf` and `run bootcmd_mmc1`", bc)
    chk(cfg.get("BOOTCOMMAND", "").strip('"') == bc, "`CONFIG_BOOTCOMMAND` equals the default environment's bootcmd")
    chk("bootargs" not in env, "the default environment has no `bootargs`", env.get("bootargs", ""))
    bad = [(k, p) for k, v in env.items() for p in ENV_FORBIDDEN if re.search(p, v)]
    chk(not bad, "the default environment has no write or download command and does not touch mmc0", "; ".join(f"{k}: {p}" for k, p in bad))
    # 3. DTB
    hosts = dtb["hosts"]
    okay = sorted(n for n, (_, st) in hosts.items() if st in ("okay", "ok"))
    chk(hosts.get("dwmmc@12550000", ("", ""))[1] == "disabled", "DTB: the eMMC host `dwmmc@12550000` (mshc_0) is disabled",
        str(hosts.get("dwmmc@12550000")))
    chk(okay == ["sdhci@12530000"], "DTB: the only enabled MMC host is the SD card's `sdhci@12530000`", ", ".join(okay))
    chk("mmc0" not in dtb["aliases"], "DTB: no mmc0 alias", dtb["aliases"].get("mmc0", ""))
    chk(dtb["aliases"].get("mmc1") == "/sdhci@12530000", "DTB: mmc1 = `/sdhci@12530000`", dtb["aliases"].get("mmc1", ""))
    # 4. symbols
    hit = sorted(s for s in syms for p in SYM_FORBIDDEN_RE if re.search(p, s))
    chk(not hit, "the ELF has no dw_mmc function, no MMC write/erase and no write or download command", ", ".join(hit))
    # 5. source
    tc, th = d["trats2_c"], d["trats2_h"]
    ef = c_func(tc, "exynos_early_init_f") or ""
    chk(re.search(r"if\s*\(!IS_ENABLED\(CONFIG_THESEUS_T03G\)\)\s*board_external_gpio_init\(\);", ef)
        and len(re.findall(r"board_external_gpio_init\(\)", ef)) == 1,
        "`exynos_early_init_f()`: with THESEUS_T03G it does not call `board_external_gpio_init()` (GPIO pulls)")
    ei = c_func(tc, "exynos_init") or ""
    g = re.search(r"if\s*\(IS_ENABLED\(CONFIG_THESEUS_T03G\)\)\s*\{\s*theseus_mark\(1\);\s*return;\s*\}", ei)
    first_effect = min([m.start() for m in re.finditer(r"check_hw_revision\(|writel\(|gpio_|printf\(", ei)] or [len(ei)])
    chk(g is not None and g.start() < first_effect,
        "`exynos_init()`: with THESEUS_T03G it only paints bar 1 and returns before any GPIO access or INFORM4/5 clear")
    blk = re.search(r"#ifdef CONFIG_THESEUS_T03G(.*?)#else /\* !CONFIG_THESEUS_T03G \*/", th, re.S)
    code = re.sub(r"/\*.*?\*/", "", blk.group(1), flags=re.S) if blk else ""
    chk(blk is not None and "BOOTENV" in code and not re.search(r"mmc write|gpt|dfu|ext4write|ums", code),
        "`trats2.h`: the THESEUS_T03G environment has only load addresses and distro boot")
    # 5b. theseus_t03g.c
    t = re.sub(r"/\*.*?\*/|//[^\n]*", "", d["t03g_c"], flags=re.S)
    chk(t != "", "`board/samsung/trats2/theseus_t03g.c` exists")
    bad = sorted(set(re.findall(r"\b(writel|writeb|writew|setbits|clrbits|clrsetbits|mmc_\w+|blk_\w+|i2c_\w+|dm_i2c\w*|"
                                 r"pmic_\w+|gpio_\w+|dm_gpio\w*|run_command\w*|env_set\w*|env_save)\b", t)))
    chk(not bad, "`theseus_t03g.c` makes no register, MMC, block, I2C, PMIC, GPIO, run_command or env write call", ", ".join(bad))
    ff = c_func(t, "theseus_find_fb") or ""
    for cond, what in ((r"\(fb & 0xfff\)", "4 KiB aligned"), (r"fb < T_ATAG_LOW", "above the start of DRAM"),
                       (r"fb \+ T_FB_BYTES > T_DRAM_HIGH", "entirely inside DRAM"),
                       (r"overlaps\(fb, fb \+ T_FB_BYTES, T_LOAD_LOW, T_LOAD_HIGH\)", "clear of the load addresses"),
                       (r"overlaps\(fb, fb \+ T_FB_BYTES, T_RELOC_LOW, T_RELOC_HIGH\)", "clear of U-Boot's own memory")):
        chk(re.search(cond, ff) is not None, f"frame buffer address check: {what}")
    chk(re.search(r"theseus_fb = fb;\s*theseus_fb_status = T_FB_OK;\s*$", ff) is not None,
        "`theseus_fb` is set only after every check (at the end of the function)")
    chk(len(re.findall(r"\btheseus_fb\s*=[^=]", t)) == 1 and
        re.search(r"static ulong theseus_fb __section\(\"\.data\"\) = 0;", t) is not None,
        "`theseus_fb` starts at 0 and is set in that one place only")
    mk = c_func(t, "theseus_mark") or ""
    chk(re.match(r"\s*ulong start, end;\s*u32 \*px;\s*unsigned int y, x;\s*if \(!theseus_fb \|\| n > 15\)\s*return;", mk) is not None,
        "`theseus_mark()` returns at once without a frame buffer or for n > 15")
    chk(re.search(r"if \(start < theseus_fb \|\| end > theseus_fb \+ T_FB_BYTES\)\s*return;", mk) is not None,
        "`theseus_mark()` writes only inside the frame buffer")
    chk("T_DRAM_HIGH\t0xbfc00000UL" in d["t03g_c"] and "T_LOAD_HIGH\t0x50000000UL" in d["t03g_c"]
        and "T_RELOC_LOW\t0x78000000UL" in d["t03g_c"], "range constants: DRAM up to 0xbfc00000, load area 0x40000000-0x50000000, U-Boot 0x78000000-0x80000000")
    chk(re.search(r'strstr\(s, "serialno="\)', t) is not None and
        t.find('"serialno="') < t.find('"s3cfb.bootloaderfb="'),
        "sboot's command line has `serialno=` masked before use")
    return r

# ---------------------------------------------------------------- mutations

def mutations(src: Path, build: Path):
    base = load_all(src, build)

    def cfg(k, v):
        def f(d): d["cfg"][k] = v
        return f

    def env(k, v):
        def f(d): d["env"][k] = v
        return f

    def dtb_put(path, prop, val):
        def f(d, _p=path, _k=prop, _v=val):
            with tempfile.TemporaryDirectory() as t:
                x = Path(t) / "x.dtb"
                shutil.copy(build / "u-boot.dtb", x)
                subprocess.run(["fdtput", "-t", "s", str(x), _p, _k, _v], check=True)
                d["dtb"] = load_dtb(x)
        return f

    def sym(s):
        def f(d): d["syms"].add(s)
        return f

    def src_sub(key, old, new):
        def f(d):
            assert old in d[key], old
            d[key] = d[key].replace(old, new, 1)
        return f

    ms = [
        ("MMC_DW=y (eMMC host driver built)", cfg("MMC_DW", "y")),
        ("MMC_WRITE=y", cfg("MMC_WRITE", "y")),
        ("THESEUS_READONLY_CMDS off", cfg("THESEUS_READONLY_CMDS", "n")),
        ("THESEUS_MMC_READONLY off", cfg("THESEUS_MMC_READONLY", "n")),
        ("environment on the eMMC (ENV_IS_IN_MMC=y)", cfg("ENV_IS_IN_MMC", "y")),
        ("USB gadget", cfg("USB_GADGET", "y")),
        ("CMD_GPT=y", cfg("CMD_GPT", "y")),
        ("TEXT_BASE back to the Trats2 0x43e00000 (over sboot)", cfg("TEXT_BASE", "0x43e00000")),
        ("USE_BOOTARGS=y", cfg("USE_BOOTARGS", "y")),
        ("ARCH_FIXUP_FDT_MEMORY=y", cfg("ARCH_FIXUP_FDT_MEMORY", "y")),
        ("bootcmd also scans mmc0", env("bootcmd", "theseus_mark 2; run bootcmd_mmc1; run bootcmd_mmc0")),
        ("bootcmd carries mw", env("bootcmd", "theseus_mark 2; mw 0x40000000 0; run bootcmd_mmc1")),
        ("theseus_t03g.c without the U-Boot memory check", src_sub("t03g_c", " ||\n\t    overlaps(fb, fb + T_FB_BYTES, T_RELOC_LOW, T_RELOC_HIGH))", ")")),
        ("theseus_t03g.c without the DRAM top check", src_sub("t03g_c", "fb + T_FB_BYTES > T_DRAM_HIGH ||", "")),
        ("theseus_mark() does not check n", src_sub("t03g_c", "if (!theseus_fb || n > 15)", "if (!theseus_fb)")),
        ("theseus_mark() without the range check", src_sub("t03g_c", "\tif (start < theseus_fb || end > theseus_fb + T_FB_BYTES)\n\t\treturn;\n", "")),
        ("theseus_t03g.c with an extra writel", src_sub("t03g_c", "\ttheseus_mark(7);\n", "\ttheseus_mark(7);\n\twritel(0, 0x10020800);\n")),
        ("theseus_t03g.c with an extra mmc call", src_sub("t03g_c", "\ttheseus_mark(6);\n", "\ttheseus_mark(6);\n\tmmc_init(NULL);\n")),
        ("serial number not masked", src_sub("t03g_c", 'strstr(s, "serialno=")', 'strstr(s, "nothing=")')),
        ("OF_BOARD_SETUP off", cfg("OF_BOARD_SETUP", "n")),
        ("environment with updatebackup (mmc write)", env("updatebackup", "mmc dev 0 2; mmc write 0x51000000 0 0x800")),
        ("boot_targets with mmc0", env("boot_targets", "mmc1 mmc0 ")),
        ("environment with ums", env("ums_mode", "ums 0 mmc 0")),
        ("DTB enables the eMMC host", dtb_put("/dwmmc@12550000", "status", "okay")),
        ("DTB with an mmc0 alias", dtb_put("/aliases", "mmc0", "/dwmmc@12550000")),
        ("ELF has dwmci_init", sym("dwmci_init")),
        ("ELF has mmc_bwrite", sym("mmc_bwrite")),
        ("ELF has do_mem_mw", sym("do_mem_mw")),
        ("exynos_init() without the THESEUS_T03G return", src_sub("trats2_c", "\t\ttheseus_mark(1);\n\t\treturn;\n", "\t\ttheseus_mark(1);\n")),
        ("theseus_find_fb() sets theseus_fb before the checks", src_sub("t03g_c", "\ttheseus_fb_status = T_FB_BAD_ADDR;\n", "\ttheseus_fb = fb;\n\ttheseus_fb_status = T_FB_BAD_ADDR;\n")),
        ("exynos_early_init_f() still sets the GPIO pulls", src_sub("trats2_c", "if (!IS_ENABLED(CONFIG_THESEUS_T03G))\n\t\tboard_external_gpio_init();", "board_external_gpio_init();")),
        ("trats2.h t03g environment with mmc write", src_sub("trats2_h", "\tBOOTENV\n\n#else", '\tBOOTENV \\\n\t"updatebackup=mmc write 0 0 1\\0"\n\n#else')),
    ]
    rows, missed = [], 0
    for name, fn in ms:
        d = copy.deepcopy(base)
        fn(d)
        fails = [desc for ok, desc, _ in verify(d) if not ok]
        caught = bool(fails)
        missed += not caught
        rows.append(f"| {name} | {'caught' if caught else 'MISSED'} | {fails[0] if fails else ''} |")
    return rows, missed, len(ms)


def main():
    a = sys.argv[1:]
    if len(a) < 3:
        sys.exit(__doc__)
    src, build, report = Path(a[0]), Path(a[1]), Path(a[2])
    if "--mutations" in a:
        rows, missed, n = mutations(src, build)
        out = ["# GT-N7100 U-Boot verifier mutations", "",
               f"Result: {n - missed}/{n} caught.", "", "| Mutation | Result | First failure reported |", "|---|---|---|", *rows, ""]
        report.write_text("\n".join(out))
        print(f"mutations: {n - missed}/{n} caught")
        sys.exit(1 if missed else 0)
    res = verify(load_all(src, build))
    nfail = sum(not ok for ok, _, _ in res)
    out = ["# Write path verification: Exynos Theseus GT-N7100 U-Boot", "",
           f"Result: **{'pass' if nfail == 0 else 'FAIL'}**, {nfail} of {len(res)} checks failed.", ""]
    out += [f"- {'PASS' if ok else 'FAIL'} {desc}" + (f" ({det})" if det and not ok else "") for ok, desc, det in res]
    report.write_text("\n".join(out) + "\n")
    print(f"verification: {len(res) - nfail}/{len(res)} checks passed")
    expect_fail = "--expect-fail" in a
    if expect_fail:
        sys.exit(0 if nfail else 1)
    sys.exit(1 if nfail else 0)


if __name__ == "__main__":
    main()
