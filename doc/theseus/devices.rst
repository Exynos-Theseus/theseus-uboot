.. SPDX-License-Identifier: GPL-2.0-or-later
.. Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>

Exynos Theseus devices
======================

Samsung Galaxy S II (GT-I9100)
------------------------------

Board ``trats`` with ``CONFIG_THESEUS_I9100``.  The SBL loads U-Boot from
the KERNEL partition (8 MiB) at 0x40008000.  The console is drawn on the
SBL's frame buffer (simple-framebuffer at 0x5ec00000), and the panel
supplies are left on.  The stop string ``theseus-stop`` is the only way into
the shell.

======================================== ==========================================
Configuration                            Boots
======================================== ==========================================
``theseus_i9100_sd_defconfig``           extlinux from the microSD card (mmc1)
``theseus_i9100_android_defconfig``      Android boot image v4 + vendor_boot from
                                         the microSD card, then extlinux; adds
                                         ``THESEUS_SBL_PARAMS``
``theseus_i9100_android_ab_defconfig``   the same with physical A/B
                                         (``ANDROID_AB``, ``THESEUS_MISC_AB_ONLY``,
                                         ``THESEUS_ANDROID_BOOT_MODES``,
                                         ``THESEUS_AB_DEFAULT_A_ONLY``)
``theseus_i9100_emmc_defconfig``         Android from the eMMC when
                                         ``theseus_emmc_check`` passes, then the
                                         microSD card; adds
                                         ``THESEUS_EMMC_LAYOUT_CHECK``,
                                         ``THESEUS_AB_REQUIRE_BOOT_MAGIC``,
                                         ``THESEUS_SBL_BOOTCODE_CLEAR``
======================================== ==========================================

In every configuration, holding Volume Down during the countdown boots the
extlinux label ``postmarketOS`` from the microSD card and never touches the
eMMC.  The eMMC layout checked by the emmc configuration is the one created
by the 18-entry Exynos Theseus PIT for the 16 GB phone: boot_a, boot_b,
vendor_boot_a, vendor_boot_b, misc, metadata, super and userdata after the
stock MODEM partition.

The package for Odin is a ``.tar.md5`` holding only ``zImage``, the flash
name of KERNEL in the stock PIT, so Odin writes KERNEL and nothing else.

Samsung Galaxy Note II (GT-N7100)
---------------------------------

Board ``trats2`` with ``CONFIG_THESEUS_T03G`` (``theseus_t03g_defconfig``).
sboot only boots Android boot image v0, so U-Boot is the kernel of a v0
image (``recovery.img``) for the RECOVERY partition, linked at 0x40008000.
The device tree (``exynos4412-n710x-theseus``) has only the UART, the GPIOs
and the microSD host; the eMMC host is disabled and its driver is not built.
The board code leaves sboot's GPIO pulls, INFORM registers and PMICs alone
and draws boot progress bars on the frame buffer that sboot names.  The
Odin package holds only ``recovery.img``.

Adding a device
---------------

1. Device tree: a ``-theseus`` DTS that describes only what U-Boot needs.
   Leave the eMMC host out (or disabled) if U-Boot does not boot from it.
2. Board: a ``CONFIG_THESEUS_<DEVICE>`` option in the board's Kconfig that
   documents what the vendor boot loader has done before U-Boot runs, and
   ``IS_ENABLED()`` guards in the board code for everything that must not
   run on the phone (PMIC or GPIO set-up, registers the vendor boot loader
   keeps state in).  The default environment boots only what it should and
   holds no variable that writes storage.
3. Configuration: ``configs/theseus_<device>[_<variant>]_defconfig`` with
   ``CONFIG_THESEUS_MMC_READONLY`` and ``CONFIG_THESEUS_READONLY_CMDS``,
   ``CONFIG_ENV_IS_NOWHERE``, ``CONFIG_MMC_WRITE`` off, and the generic
   options the device needs.
4. Verification: a ``tools/theseus/verify_<device>.py`` that checks the
   configuration, environment, device tree, symbols and source of the
   device, and mutation tests that show each check catches what it is
   meant to (see :doc:`building`); ``build-inside.sh`` runs it and builds
   the package for the vendor flashing tool.
