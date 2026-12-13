// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Exynos Theseus: build-time checks for CONFIG_THESEUS_MMC_READONLY
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * Each option below adds a way for U-Boot to write to, erase or repartition
 * an MMC or SD card, or to keep state on one.  None of them may be enabled
 * together with CONFIG_THESEUS_MMC_READONLY.  This file only holds checks
 * and contributes no code.
 */

#if CONFIG_IS_ENABLED(MMC_WRITE)
#error "THESEUS_MMC_READONLY: MMC_WRITE adds mmc write/erase/swrite and the block write and erase operations"
#endif
#if CONFIG_IS_ENABLED(MMC_HW_PARTITIONING)
#error "THESEUS_MMC_READONLY: MMC_HW_PARTITIONING permanently changes the eMMC's partition setup"
#endif
#if IS_ENABLED(CONFIG_SUPPORT_EMMC_RPMB)
#error "THESEUS_MMC_READONLY: SUPPORT_EMMC_RPMB writes the eMMC's RPMB partition"
#endif
#if IS_ENABLED(CONFIG_ENV_IS_IN_MMC) || IS_ENABLED(CONFIG_ENV_IS_IN_FAT) || \
	IS_ENABLED(CONFIG_ENV_IS_IN_EXT4)
#error "THESEUS_MMC_READONLY: the environment must not be stored on a card"
#endif
#if IS_ENABLED(CONFIG_CMD_SAVEENV) || IS_ENABLED(CONFIG_CMD_ERASEENV)
#error "THESEUS_MMC_READONLY: env save/env erase must not exist"
#endif
#if IS_ENABLED(CONFIG_CMD_GPT)
#error "THESEUS_MMC_READONLY: gpt write/restore rewrite the partition table"
#endif
#if IS_ENABLED(CONFIG_EXT4_WRITE) || IS_ENABLED(CONFIG_FAT_WRITE)
#error "THESEUS_MMC_READONLY: no filesystem write support"
#endif
#if IS_ENABLED(CONFIG_DFU_MMC)
#error "THESEUS_MMC_READONLY: DFU_MMC writes MMC devices"
#endif
#if IS_ENABLED(CONFIG_EFI_LOADER)
#error "THESEUS_MMC_READONLY: the EFI loader stores variables on the ESP"
#endif
#if IS_ENABLED(CONFIG_BOOTMETH_VBE)
#error "THESEUS_MMC_READONLY: VBE keeps boot state on the boot device"
#endif
#if IS_ENABLED(CONFIG_USB_FUNCTION_MASS_STORAGE)
#error "THESEUS_MMC_READONLY: USB mass storage lets the host write the card"
#endif
#if IS_ENABLED(CONFIG_FASTBOOT_FLASH)
#error "THESEUS_MMC_READONLY: fastboot flash and erase write the card"
#endif
