.. SPDX-License-Identifier: GPL-2.0-or-later
.. Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>

Exynos Theseus options
======================

Every option is off by default, so no other board changes.  The device
options (``THESEUS_I9100``, ``THESEUS_T03G``, see :doc:`devices`) select or
expect the generic ones below.

Read-only storage
-----------------

``CONFIG_THESEUS_MMC_READONLY`` (drivers/mmc)
    Fails the build if any option that writes, erases or repartitions MMC
    or SD storage, or keeps state on it, is enabled: ``MMC_WRITE``,
    ``MMC_HW_PARTITIONING``, RPMB, an environment on MMC, FAT or ext4,
    ``env save``/``env erase``, ``gpt``, ext4 and FAT write support, DFU to
    MMC, the EFI loader, VBE, USB mass storage and fastboot flashing.  It
    has no code; it only guards the configuration.

``CONFIG_THESEUS_MISC_AB_ONLY`` (drivers/mmc)
    The one exception.  Android's A/B boot (``ab_select_slot()``) has to
    write the boot control block to count boot attempts.  With
    ``MMC_WRITE`` off, this gives the MMC block driver a ``.write`` that
    accepts exactly one 512-byte block: sector 4 (byte 2048) of the GPT
    partition named ``misc`` in the user area, and only data that carries
    the A/B magic.  It sends a single CMD24 (WRITE_SINGLE_BLOCK).  Every
    other write is refused before any command is sent, and there is still
    no ``.erase``.

``CONFIG_THESEUS_AB_DEFAULT_A_ONLY`` (common)
    Blank or corrupt A/B metadata is initialised as AOSP's libboot_control
    does: only slot a bootable (priority 7, 7 tries).  After a first
    install slot b is empty and must not be tried.

``CONFIG_THESEUS_AB_REQUIRE_BOOT_MAGIC`` (boot)
    bootmeth_android reads the BCB and updates the A/B metadata only if
    ``boot_a`` or ``boot_b`` starts with ``ANDROID!``.  A freshly
    repartitioned eMMC still holds old data in misc until the boot images
    are flashed; it must not be taken for a boot control block, and nothing
    is written.

``CONFIG_THESEUS_EMMC_LAYOUT_CHECK`` (cmd)
    Adds the read-only command ``theseus_emmc_check``: it succeeds only if
    the eMMC (``CONFIG_THESEUS_EMMC_LAYOUT_DEV``) has the expected GPT, every
    partition by exact name, start and size (the table is chosen with
    ``THESEUS_EMMC_LAYOUT_*``), in the user area, with 512-byte sectors.
    Otherwise it prints a warning, waits and fails, and the boot command
    does not touch the eMMC.

Shell and boot flow
-------------------

``CONFIG_THESEUS_READONLY_CMDS`` (cmd)
    Keeps the shell but removes the commands that change storage, memory,
    I2C devices, PMIC registers or GPIO pins and cannot be switched off one
    by one: ``mmc wp`` (a permanent eMMC setting), ``mm``, ``nm``, ``mw``,
    ``cp``, the write subcommands of ``i2c``, ``pmic write``, and every
    ``gpio`` subcommand except ``status``.  The build fails with the serial
    loaders, ``random`` or ``crc32`` (they write memory).

``CONFIG_THESEUS_AUTOBOOT_POLL`` (boot)
    The keyed autoboot countdown calls the board's
    ``theseus_autoboot_poll()`` every 10 ms; a non-zero return ends the
    countdown and boots at once (no shell).  The GT-I9100 uses it to boot
    a fallback extlinux label while Volume Down is held.

Samsung boot loader hand-over
-----------------------------

``CONFIG_THESEUS_SBL_PARAMS`` (board/samsung/common)
    Samsung's boot loader starts U-Boot like a zImage (r0 = 0, r1 = machine
    type, r2 = ATAGs) and has already decided on a recovery or charger boot.
    ``save_boot_params`` stores r0-r3 before anything else runs; the board
    copies the ATAGs and the reset and INFORM registers it reads, and
    ``ft_board_setup`` passes them to the OS in ``/chosen`` (read only).

``CONFIG_THESEUS_ANDROID_BOOT_MODES`` (boot)
    bootmeth_android follows the board's ``theseus_sbl_recovery()`` (boot
    recovery) and ``theseus_sbl_charger()`` (``androidboot.mode=charger``);
    ``bootonce-bootloader`` in the BCB boots recovery, since there is no
    fastboot and the BCB is not written.

``CONFIG_THESEUS_SBL_BOOTCODE_CLEAR`` (board/samsung/common)
    The GT-I9100 SBL reads the word at 0x40000000 on every start; the values
    0x66262562 and 0x66262563 make it erase the PIT and the GPT.  Before the
    OS starts and before U-Boot resets, the board clears that word if it
    holds one of them (one 32-bit write of 0, then a cache flush).
