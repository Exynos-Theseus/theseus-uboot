// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Exynos Theseus: the only block write this U-Boot can do
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * MMC_WRITE stays off, so mmc_bwrite(), mmc_berase() and the mmc write, erase
 * and swrite commands do not exist.  Android A/B needs one thing written: the
 * boot control block that ab_select_slot() keeps in the misc partition
 * (struct bootloader_control at byte 2048, one 512-byte sector), where it
 * counts down boot attempts and records the chosen slot.  This is the block
 * driver's .write operation, and it refuses everything except exactly that
 * sector:
 *
 * - one block, 512 bytes, on the user data area (hardware partition 0);
 * - the disk has a GPT with a partition named "misc" (exact match), at least
 *   THESEUS_MISC_AB_SECTOR + 1 sectors long;
 * - the block is misc's first sector + THESEUS_MISC_AB_SECTOR;
 * - the data carries the A/B metadata magic (BOOT_CTRL_MAGIC at byte 4).
 *
 * There is no .erase operation, so blk_erase() keeps returning -ENOSYS, and the
 * write is a plain CMD24: no erase, trim, discard or sanitize is ever sent.
 */

#include <android_bootloader_message.h>
#include <blk.h>
#include <dm.h>
#include <log.h>
#include <mmc.h>
#include <part.h>
#include <linux/kernel.h>
#include <linux/types.h>
#include "mmc_private.h"

#define THESEUS_MISC_NAME	"misc"
#define THESEUS_MISC_AB_SECTOR	4	/* byte 2048 / 512 */
#define THESEUS_MISC_BLKSZ	512

static int theseus_misc_ab_allowed(struct blk_desc *desc, lbaint_t start,
				   lbaint_t blkcnt, const void *src)
{
	struct disk_partition misc;
	const u32 *w = src;

	if (blkcnt != 1)
		return -EPERM;
	if (desc->blksz != THESEUS_MISC_BLKSZ || desc->hwpart != 0)
		return -EPERM;
	if (part_get_info_by_name(desc, THESEUS_MISC_NAME, &misc) < 0)
		return -EPERM;
	if (desc->part_type != PART_TYPE_EFI)	/* set by the lookup above */
		return -EPERM;
	if (misc.blksz != THESEUS_MISC_BLKSZ ||
	    misc.size < THESEUS_MISC_AB_SECTOR + 1)
		return -EPERM;
	if (start != misc.start + THESEUS_MISC_AB_SECTOR)
		return -EPERM;
	if (w[1] != BOOT_CTRL_MAGIC)
		return -EPERM;
	return 0;
}

ulong theseus_mmc_misc_bwrite(struct udevice *dev, lbaint_t start,
			      lbaint_t blkcnt, const void *src)
{
	struct blk_desc *desc = dev_get_uclass_plat(dev);
	struct mmc_cmd cmd;
	struct mmc_data data;
	struct mmc *mmc;
	int err;

	if (theseus_misc_ab_allowed(desc, start, blkcnt, src)) {
		printf("Theseus: refused write of " LBAF " block(s) at " LBAF
		       " on mmc %d\n", blkcnt, start, desc->devnum);
		return 0;
	}

	mmc = find_mmc_device(desc->devnum);
	if (!mmc || mmc->read_bl_len != THESEUS_MISC_BLKSZ)
		return 0;
	if (blk_select_hwpart_devnum(UCLASS_MMC, desc->devnum, 0) < 0)
		return 0;
	if (start >= desc->lba)
		return 0;
	if (mmc_set_blocklen(mmc, THESEUS_MISC_BLKSZ))
		return 0;

	cmd.cmdidx = MMC_CMD_WRITE_SINGLE_BLOCK;
	cmd.cmdarg = mmc->high_capacity ? start : start * THESEUS_MISC_BLKSZ;
	cmd.resp_type = MMC_RSP_R1;
	data.src = src;
	data.blocks = 1;
	data.blocksize = THESEUS_MISC_BLKSZ;
	data.flags = MMC_DATA_WRITE;

	err = mmc_send_cmd(mmc, &cmd, &data);
	if (mmc_poll_for_busy(mmc, 1000) || err) {
		printf("Theseus: misc A/B metadata write failed\n");
		return 0;
	}

	return 1;
}
