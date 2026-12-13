// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Exynos Theseus: may the internal eMMC be booted?
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * The boot command scans the internal eMMC for Android only after this
 * command succeeds.  It succeeds only when the eMMC's GPT is the one the
 * Exynos Theseus partition table for this phone creates: every partition of
 * the new layout, by exact name, start and size.  On the stock layout, after
 * a failed or different repartition, or on any other phone, it prints a
 * warning, waits and fails, and the boot goes on with the SD card.
 * Read-only: it initializes the card and reads the GPT, nothing else.
 */

#include <blk.h>
#include <command.h>
#include <mmc.h>
#include <part.h>
#include <linux/delay.h>
#include <linux/kernel.h>

#define THESEUS_EMMC_DEV	CONFIG_THESEUS_EMMC_LAYOUT_DEV
#define THESEUS_EMMC_BLKSZ	512
#define THESEUS_EMMC_WARN_MS	8000

struct theseus_emmc_part {
	const char *name;
	lbaint_t start;
	lbaint_t size;
};

#if IS_ENABLED(CONFIG_THESEUS_EMMC_LAYOUT_GT_I9100_16GB)
/*
 * The 16 GB GT-I9100 with the Exynos Theseus PIT (18 entries), in 512-byte
 * sectors.  Everything before boot_a is the stock layout and is not checked
 * here.
 */
#define THESEUS_EMMC_HINT \
	"  Android on the eMMC needs the Exynos Theseus PIT\n" \
	"  (16 GB GT-I9100 only).  Booting from the SD card.\n\n"

static const struct theseus_emmc_part theseus_emmc_layout[] = {
	{ "boot_a",		344064,		65536 },
	{ "boot_b",		409600,		65536 },
	{ "vendor_boot_a",	475136,		131072 },
	{ "vendor_boot_b",	606208,		131072 },
	{ "misc",		737280,		2048 },
	{ "metadata",		745472,		32768 },
	{ "super",		778240,		8388608 },
	{ "userdata",		9166848,	21602304 },
};
#endif

static int theseus_emmc_skip(const char *why, const char *name)
{
	printf("\n"
	       "********************************************************\n"
	       "*  Theseus: NOT booting from the internal eMMC         *\n"
	       "********************************************************\n"
	       "  %s%s%s\n"
	       THESEUS_EMMC_HINT,
	       why, name ? ": " : "", name ? name : "");
	mdelay(THESEUS_EMMC_WARN_MS);

	return CMD_RET_FAILURE;
}

static int theseus_emmc_layout_ok(void)
{
	const struct theseus_emmc_part *p;
	struct disk_partition info;
	struct blk_desc *desc;
	struct mmc *mmc;
	int i;

	mmc = find_mmc_device(THESEUS_EMMC_DEV);
	if (!mmc)
		return theseus_emmc_skip("no eMMC", NULL);
	if (mmc_init(mmc))
		return theseus_emmc_skip("eMMC did not initialize", NULL);
	desc = mmc_get_blk_desc(mmc);
	if (!desc)
		return theseus_emmc_skip("no eMMC block device", NULL);
	if (desc->blksz != THESEUS_EMMC_BLKSZ || desc->hwpart != 0)
		return theseus_emmc_skip("not the eMMC user area", NULL);

	for (i = 0; i < ARRAY_SIZE(theseus_emmc_layout); i++) {
		p = &theseus_emmc_layout[i];
		if (part_get_info_by_name(desc, p->name, &info) < 0)
			return theseus_emmc_skip("missing partition", p->name);
		if (desc->part_type != PART_TYPE_EFI)
			return theseus_emmc_skip("not a GPT", NULL);
		if (info.blksz != THESEUS_EMMC_BLKSZ)
			return theseus_emmc_skip("wrong block size", p->name);
		if (info.start != p->start || info.size != p->size)
			return theseus_emmc_skip("wrong start or size", p->name);
	}

	return CMD_RET_SUCCESS;
}

static int do_theseus_emmc_check(struct cmd_tbl *cmdtp, int flag, int argc,
				 char *const argv[])
{
	return theseus_emmc_layout_ok();
}

U_BOOT_CMD(theseus_emmc_check, 1, 0, do_theseus_emmc_check,
	   "check (read-only) that the eMMC has the Exynos Theseus layout",
	   "");
