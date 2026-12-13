.. SPDX-License-Identifier: GPL-2.0-or-later
.. Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>

Building and verifying
======================

Plain build
-----------

Any ARM cross toolchain works::

    make CROSS_COMPILE=arm-linux-gnueabihf- theseus_i9100_emmc_defconfig
    make CROSS_COMPILE=arm-linux-gnueabihf-

Reproducible build
------------------

``tools/theseus/build.sh`` builds in a container whose every input is
pinned (``tools/theseus/Dockerfile``: ubuntu:24.04 by digest for
linux/arm64, packages from snapshot.ubuntu.com at 2026-11-11, which gives
``arm-linux-gnueabihf-gcc`` 13.3.0-6ubuntu2~24.04.1).  It exports ``HEAD``
with ``git archive``, sets ``SOURCE_DATE_EPOCH=1794572882``, ``TZ=UTC`` and
``LC_ALL=C.UTF-8``, and runs ``tools/theseus/build-inside.sh`` without
network access::

    tools/theseus/build.sh -o out all
    tools/theseus/build.sh -o out --mutations --control all

For every configuration ``out/<configuration>/`` holds ``u-boot.bin``,
``u-boot.dtb``, ``u-boot-initial-env``, ``u-boot.config``, the verifier
report ``verify.md``, the Odin package and ``SHA256SUMS``.  The empty
``.scmversion`` keeps the version string at ``2026.07-rc4`` whatever git
state the tree is built from.  The container needs an arm64 host or
emulation.

Verification
------------

``verify_i9100.py`` (GT-I9100) and ``verify_t03g.py`` (GT-N7100) check a
build directory:

* the configuration: every option that can write storage is off;
* the default environment: no write command; for the GT-I9100, the eMMC is
  named only in the boot command's check-guarded scan, and no
  ``bootflow scan`` names a bootdev label (with ``bootmeths`` set, a label
  makes the scan fail with -EPERM and nothing boots);
* the symbols and strings of the built image: no write, erase or
  repartitioning code is linked;
* the source of every change, and the disassembly of the code that reads
  keys, records the boot loader's parameters, writes the misc sector and
  clears the boot loader's erase codes.

``--expect-fail`` inverts the result; ``build.sh --control`` uses it to
check that ``trats_defconfig`` and ``trats2_defconfig``, built from the same
tree with the Exynos Theseus options off, are rejected.

Mutation tests
--------------

``tools/theseus/mutate.sh`` (GT-I9100 android_ab and emmc) breaks one
condition of a guard at a time in the source or the boot command, rebuilds
incrementally, and requires the verifier to fail on the matching check.  At
the end the source is restored, rebuilt to the same ``u-boot.bin`` and
verified again.  ``verify_t03g.py --mutations`` does the same on the parsed
inputs.  ``build.sh --mutations`` runs both.

Results
-------

Built from the ``theseus-v2026.07-rc4`` branch with ``build.sh``:

=========================== ==================================================================
Configuration               sha256 of u-boot.bin
=========================== ==================================================================
theseus_i9100_sd            ``795fa0797c3a97d1857f22fc546165dd5260a6916a44e1cf1e842d836c404e69``
theseus_i9100_android       ``2490585223afa898108cef629645c060d9f0df1859b8114540a79d5b191aab84``
theseus_i9100_android_ab    ``0b1f64490f702bf15196831e020f5af931a7723b9409faf0e6d982eb3d3b692f``
theseus_i9100_emmc          ``55e46326fcd7c880b2f28772c5b3d70628d379f20716c62b89e2ef25a257860a``
theseus_t03g                ``6f6dc32417120da31aa7551a2ac4312f308b9d469acc3fcb5890b016a0b0c797``
=========================== ==================================================================

These are the same binaries as those built and tested on the phones before
this tree existed.
