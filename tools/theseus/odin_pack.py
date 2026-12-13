#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
"""Package an Exynos Theseus U-Boot for Samsung's Odin (or Heimdall).

Usage:
  odin_pack.py kernel   U-BOOT.BIN OUT.tar.md5
      GT-I9100: a tar with one file, "zImage" (the flash file name of the
      KERNEL partition in the stock PIT), so Odin writes only KERNEL.
  odin_pack.py bootimg  U-BOOT.BIN OUT.img
      GT-N7100: wrap U-Boot in an Android boot image v0 for sboot.
  odin_pack.py recovery RECOVERY.IMG OUT.tar.md5
      GT-N7100: a tar with one file, "recovery.img" (the flash file name of
      the RECOVERY partition in the stock PIT), so Odin writes only RECOVERY.
  odin_pack.py check    FILE.tar.md5 [PAYLOAD]
      Check the md5 line and that the tar holds exactly one file, zImage or
      recovery.img (and, if given, that it equals PAYLOAD); for recovery.img
      also check the boot image.

An Odin .tar.md5 is a ustar archive followed by one line
"<md5 of the archive>  <file name without .md5>\\n".  Time stamps, modes and
owners in the archive are fixed, so the output depends only on the input
and the output file name.

The GT-N7100 boot image (sboot reads the header of an "ANDROID!" v0 image,
loads the whole image at 0x40007800 and enters the kernel, which starts one
2048-byte page later, at 0x40008000, with ATAGs):
  - kernel: u-boot.bin (CONFIG_TEXT_BASE=0x40008000);
  - ramdisk: an empty gzip newc cpio (stock images always have one);
  - header addresses as loaded: base 0x40000000, kernel 0x40008000,
    ramdisk 0x41000000, tags 0x40000100; empty command line (sboot makes
    its own);
  - id: SHA-1 over kernel, kernel size, ramdisk, ramdisk size, second,
    second size, as AOSP mkbootimg computes it for v0;
  - no SEANDROIDENFORCE footer or signature.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import re
import struct
import sys
import tarfile
from pathlib import Path

PARTITION_MAX = 8 * 1024 * 1024        # KERNEL (GT-I9100) and RECOVERY (GT-N7100) are 8 MiB
UBOOT_MAX = 1 * 1024 * 1024            # far above any U-Boot here: larger means a wrong file
ZIMAGE_MAGIC_OFF, ZIMAGE_MAGIC = 0x24, 0x016F2818

PAGE = 2048
BASE = 0x40000000
KERNEL_ADDR = BASE + 0x00008000
RAMDISK_ADDR = BASE + 0x01000000
SECOND_ADDR = BASE + 0x00f00000
TAGS_ADDR = BASE + 0x00000100
HDR = struct.Struct("<8s10I16s512s32s1024s")


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def check_uboot(ub: bytes):
    if not 0 < len(ub) <= UBOOT_MAX:
        die(f"u-boot.bin is {len(ub)} bytes")
    if len(ub) > 0x30 and struct.unpack_from("<I", ub, ZIMAGE_MAGIC_OFF)[0] == ZIMAGE_MAGIC:
        die("this is a Linux zImage, not u-boot.bin")
    if len(ub) > 262 and ub[257:262] == b"ustar":
        die("this is a tar file, not u-boot.bin")
    # u-boot.bin starts with the ARM exception vectors: "b reset" (0xeaxxxxxx)
    if ub[3] != 0xEA:
        die("the first word of u-boot.bin is not an ARM branch")


def write_tar_md5(name: str, payload: bytes, dest: Path):
    if len(payload) > PARTITION_MAX:
        die(f"{name} is {len(payload)} bytes, more than the 8 MiB partition")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as t:
        ti = tarfile.TarInfo(name)
        ti.size, ti.mtime, ti.mode = len(payload), 0, 0o644
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        t.addfile(ti, io.BytesIO(payload))
    tar = buf.getvalue()
    tar_name = dest.name[:-4] if dest.name.endswith(".md5") else dest.name
    dest.write_bytes(tar + f"{hashlib.md5(tar).hexdigest()}  {tar_name}\n".encode())


def empty_cpio_gz() -> bytes:
    name = b"TRAILER!!!\0"
    hdr = b"070701" + b"".join(b"%08X" % v for v in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name), 0))
    rec = hdr + name
    rec += b"\0" * ((4 - len(rec) % 4) % 4)
    rec += b"\0" * ((512 - len(rec) % 512) % 512)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=9) as g:
        g.write(rec)
    out = bytearray(buf.getvalue())
    out[9] = 3      # OS = Unix, whatever the host
    return bytes(out)


def pad(b: bytes) -> bytes:
    return b + b"\0" * ((PAGE - len(b) % PAGE) % PAGE)


def bootimg(uboot: Path, dest: Path):
    ub = uboot.read_bytes()
    check_uboot(ub)
    rd = empty_cpio_gz()
    sha = hashlib.sha1()
    for blob in (ub, rd, b""):
        sha.update(blob)
        sha.update(struct.pack("<I", len(blob)))
    hdr = HDR.pack(b"ANDROID!", len(ub), KERNEL_ADDR, len(rd), RAMDISK_ADDR, 0, SECOND_ADDR,
                   TAGS_ADDR, PAGE, 0, 0, b"", b"", sha.digest().ljust(32, b"\0"), b"")
    img = pad(hdr) + pad(ub) + pad(rd)
    if len(img) > PARTITION_MAX:
        die(f"the image is {len(img)} bytes, more than RECOVERY's 8 MiB")
    dest.write_bytes(img)
    check_bootimg(img, ub)
    print(f"{dest}: {len(img)} bytes (u-boot {len(ub)}, ramdisk {len(rd)})")


def check_bootimg(img: bytes, ub_expected: bytes | None):
    if len(img) > PARTITION_MAX:
        die("the boot image is larger than 8 MiB")
    f = HDR.unpack_from(img, 0)
    magic, ks, ka, rs, ra, ss, sa, ta, ps, hv, osv = f[:11]
    if magic != b"ANDROID!" or hv != 0 or ps != PAGE:
        die("not a boot image v0 with 2048-byte pages")
    if ss != 0 or ka != KERNEL_ADDR:
        die("the second stage is not empty, or the kernel address is not 0x40008000")
    ub = img[PAGE:PAGE + ks]
    check_uboot(ub)
    if ub_expected is not None and ub != ub_expected:
        die("the kernel of the boot image is not this u-boot.bin")
    roff = PAGE + ((ks + PAGE - 1) // PAGE) * PAGE
    if img[roff:roff + rs] != empty_cpio_gz():
        die("the ramdisk is not the expected empty cpio")
    if len(img) != roff + ((rs + PAGE - 1) // PAGE) * PAGE:
        die("extra data after the ramdisk")


def check(path: Path, payload_path: Path | None):
    data = path.read_bytes()
    m = re.search(rb"([0-9a-f]{32})  ([^\n/\x00]+)\n?\Z", data)
    if not m or hashlib.md5(data[:m.start()]).hexdigest() != m.group(1).decode():
        die(f"{path}: the Odin md5 line is missing or wrong")
    with tarfile.open(fileobj=io.BytesIO(data[:m.start()])) as t:
        names = t.getnames()
        if names not in (["zImage"], ["recovery.img"]):
            die(f"{path}: the tar must hold only zImage or only recovery.img, not {names}")
        payload = t.extractfile(names[0]).read()
    if names == ["zImage"]:
        check_uboot(payload)
    else:
        check_bootimg(payload, None)
    if payload_path is not None and payload != payload_path.read_bytes():
        die(f"{path}: {names[0]} is not {payload_path}")
    print(f"{path}: OK, only {names[0]} ({len(payload)} bytes, sha256 {hashlib.sha256(payload).hexdigest()})")


def main():
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == "kernel":
        ub = Path(a[1]).read_bytes()
        check_uboot(ub)
        write_tar_md5("zImage", ub, Path(a[2]))
        check(Path(a[2]), Path(a[1]))
    elif len(a) == 3 and a[0] == "bootimg":
        bootimg(Path(a[1]), Path(a[2]))
    elif len(a) == 3 and a[0] == "recovery":
        img = Path(a[1]).read_bytes()
        check_bootimg(img, None)
        write_tar_md5("recovery.img", img, Path(a[2]))
        check(Path(a[2]), Path(a[1]))
    elif len(a) in (2, 3) and a[0] == "check":
        check(Path(a[1]), Path(a[2]) if len(a) == 3 else None)
    else:
        die(__doc__)


if __name__ == "__main__":
    main()
