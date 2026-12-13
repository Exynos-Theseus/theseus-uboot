// SPDX-License-Identifier: GPL-2.0+
/*
 * Exynos Theseus (Galaxy Note II, GT-N7100): what sboot hands over, and progress marks on the
 * screen.
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * The phone has no UART and this U-Boot drives no display, so a boot that stops leaves no trace.
 * sboot, however, leaves its boot logo on screen and tells the next stage where that frame buffer
 * is: its ATAG command line carries "s3cfb.bootloaderfb=0x<address>".  The display controller
 * keeps scanning that memory out, so writing into it shows up immediately.
 *
 * theseus_mark(n) paints a horizontal bar into that frame buffer; the bar's position tells the
 * stage (the colour helps, but the pixel format is not known for certain, so read the position):
 *
 *   n   row     colour (if XRGB8888)   meaning
 *   0   top     white                  U-Boot runs (before relocation)
 *   1           yellow                 board initialisation done (after relocation)
 *   2           cyan                   boot command starts
 *   3           blue                   the microSD card answers (mmc dev 1)
 *   4           magenta                /extlinux/extlinux.conf found on it
 *   6           grey                   kernel device tree prepared (ft_board_setup)
 *   7           green                  about to jump into the kernel
 *   12          red                    the microSD card does not answer
 *   13          orange                 the boot command returned: booting failed
 *
 * Only memory is written, and only inside the frame buffer sboot named, after checking that it
 * lies in DRAM and away from U-Boot's own memory and the image load addresses.  Nothing is
 * written to any storage device or controller register.
 *
 * ft_board_setup() also records what sboot handed over in /chosen of the DTB given to Linux:
 * theseus,sbl-regs (r0-r3), theseus,sbl-cmdline (sboot's command line, with the serial number
 * masked), theseus,fb and theseus,fb-status.
 */

#include <command.h>
#include <cpu_func.h>
#include <asm/cache.h>
#include <fdt_support.h>
#include <vsprintf.h>
#include <asm/setup.h>
#include <linux/libfdt.h>
#include <linux/string.h>

extern u32 theseus_sbl_regs[5];		/* r0, r1, r2, r3, marker (theseus_sbl.S) */

#define T_ATAG_LOW	0x40000000UL
#define T_ATAG_HIGH	((ulong)CONFIG_TEXT_BASE)
#define T_ATAG_MAX	4096
#define T_CMDLINE_MAX	1024

#define T_FB_W		720
#define T_FB_H		1280
#define T_FB_BYTES	((ulong)T_FB_W * T_FB_H * 4)
#define T_DRAM_HIGH	0xbfc00000UL	/* 0x40000000 + 0x7fc00000, exynos4412-n710x.dts */
/* never paint here: U-Boot's load window and the image load addresses ... */
#define T_LOAD_LOW	0x40000000UL
#define T_LOAD_HIGH	0x50000000UL
/* ... nor U-Boot's relocated copy, malloc area and stack at the top of its first GiB */
#define T_RELOC_LOW	0x78000000UL
#define T_RELOC_HIGH	0x80000000UL

/* theseus,fb-status */
#define T_FB_OK		0
#define T_FB_NO_REGS	1	/* save_boot_params did not run */
#define T_FB_BAD_ATAGS	2	/* r2 outside the window, unaligned, or no ATAG_CORE */
#define T_FB_NO_CMDLINE	3	/* no ATAG_CMDLINE */
#define T_FB_NO_PARAM	4	/* the command line has no s3cfb.bootloaderfb= */
#define T_FB_BAD_ADDR	5	/* the address is unaligned, outside DRAM or in U-Boot's memory */

/*
 * Set before relocation, when only .data may be written (.bss is not usable yet); relocation
 * copies .data, so the values survive.
 */
static ulong theseus_fb __section(".data") = 0;
static u32 theseus_fb_status __section(".data") = T_FB_NO_REGS;
static char theseus_cmdline[T_CMDLINE_MAX] __section(".data") = { 0 };

static int overlaps(ulong a, ulong b, ulong lo, ulong hi)
{
	return a < hi && lo < b;
}

/* Copies sboot's command line (bounded) and finds the frame buffer in it.  Only reads memory. */
static void theseus_find_fb(void)
{
	const u32 *p;
	ulong base, off = 0, size, len, fb;
	const char *s;
	char *e;

	if (!theseus_sbl_regs[4])
		return;
	theseus_fb_status = T_FB_BAD_ATAGS;
	base = theseus_sbl_regs[2];
	if (base < T_ATAG_LOW || base > T_ATAG_HIGH - 8 || (base & 3))
		return;
	p = (const u32 *)base;
	if (p[1] != ATAG_CORE)
		return;
	theseus_fb_status = T_FB_NO_CMDLINE;
	while (off + 8 <= T_ATAG_MAX && base + off + 8 <= T_ATAG_HIGH) {
		size = p[off / 4];
		if (size < 2 || off + size * 4 > T_ATAG_MAX || base + off + size * 4 > T_ATAG_HIGH)
			return;
		if (p[off / 4 + 1] == ATAG_CMDLINE)
			break;
		off += size * 4;
	}
	if (off + 8 > T_ATAG_MAX || p[off / 4 + 1] != ATAG_CMDLINE)
		return;
	len = (p[off / 4] - 2) * 4;
	if (len > T_CMDLINE_MAX - 1)
		len = T_CMDLINE_MAX - 1;
	memcpy(theseus_cmdline, &p[off / 4 + 2], len);
	theseus_cmdline[len] = '\0';

	/* mask the serial number before it can go anywhere */
	for (s = theseus_cmdline; (s = strstr(s, "serialno=")); ) {
		for (e = (char *)s + strlen("serialno="); *e && *e != ' '; e++)
			*e = 'x';
		s = e;
	}

	theseus_fb_status = T_FB_NO_PARAM;
	s = strstr(theseus_cmdline, "s3cfb.bootloaderfb=");
	if (!s)
		return;
	fb = simple_strtoul(s + strlen("s3cfb.bootloaderfb="), NULL, 16);
	theseus_fb_status = T_FB_BAD_ADDR;
	if ((fb & 0xfff) || fb < T_ATAG_LOW || fb + T_FB_BYTES > T_DRAM_HIGH ||
	    overlaps(fb, fb + T_FB_BYTES, T_LOAD_LOW, T_LOAD_HIGH) ||
	    overlaps(fb, fb + T_FB_BYTES, T_RELOC_LOW, T_RELOC_HIGH))
		return;
	theseus_fb = fb;
	theseus_fb_status = T_FB_OK;
}

static const u32 theseus_colours[16] = {
	0xffffffff, 0xffffff00, 0xff00ffff, 0xff0000ff, 0xffff00ff, 0xff808080, 0xff808080, 0xff00ff00,
	0xff808080, 0xff808080, 0xff808080, 0xff808080, 0xffff0000, 0xffff8000, 0xff808080, 0xff808080,
};

void theseus_mark(unsigned int n)
{
	ulong start, end;
	u32 *px;
	unsigned int y, x;

	if (!theseus_fb || n > 15)
		return;
	/* bar n: rows 40 + 72n .. +48 (the last bar ends at row 1168 < 1280) */
	start = theseus_fb + (40 + 72UL * n) * T_FB_W * 4;
	end = start + 48UL * T_FB_W * 4;
	if (start < theseus_fb || end > theseus_fb + T_FB_BYTES)
		return;
	for (y = 0; y < 48; y++) {
		px = (u32 *)(start + (ulong)y * T_FB_W * 4);
		for (x = 0; x < T_FB_W; x++)
			px[x] = theseus_colours[n];
	}
	flush_dcache_range(start & ~(ulong)(ARCH_DMA_MINALIGN - 1),
			   ALIGN(end, ARCH_DMA_MINALIGN));
}

/* exynos_early_init_f(), before relocation */
void theseus_t03g_early(void)
{
	theseus_find_fb();
	theseus_mark(0);
}

/* last call before the jump into the kernel (boot/bootm.c) */
void board_quiesce_devices(void)
{
	theseus_mark(7);
}

/* Never fails the boot: a property that does not fit is just left out. */
int ft_board_setup(void *blob, struct bd_info *bd)
{
	fdt32_t v[4];
	int node, i;

	theseus_mark(6);
	node = fdt_find_or_add_subnode(blob, 0, "chosen");
	if (node < 0)
		return 0;
	for (i = 0; i < 4; i++)
		v[i] = cpu_to_fdt32(theseus_sbl_regs[i]);
	fdt_setprop(blob, node, "theseus,sbl-regs", v, sizeof(v));
	fdt_setprop_string(blob, node, "theseus,sbl-cmdline", theseus_cmdline);
	fdt_setprop_u32(blob, node, "theseus,fb", theseus_fb);
	fdt_setprop_u32(blob, node, "theseus,fb-status", theseus_fb_status);
	return 0;
}

static int do_theseus_mark(struct cmd_tbl *cmdtp, int flag, int argc, char *const argv[])
{
	ulong n;

	if (argc != 2)
		return CMD_RET_USAGE;
	n = simple_strtoul(argv[1], NULL, 10);
	if (n > 15)
		return CMD_RET_USAGE;
	theseus_mark(n);
	return CMD_RET_SUCCESS;
}

U_BOOT_CMD(theseus_mark, 2, 0, do_theseus_mark,
	   "Exynos Theseus: progress bar on sboot's frame buffer (memory only)",
	   "<0-15>");
