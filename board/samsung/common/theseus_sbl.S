/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Exynos Theseus: save the registers Samsung's boot loader starts U-Boot with
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * The SBL (sboot on later phones) loads U-Boot and enters it like a Linux
 * zImage: r0 = 0, r1 = machine type, r2 = ATAG list.  arch/arm/cpu/armv7/
 * start.S branches here (a plain "b", so this must be ARM code like start.S)
 * before anything else runs.  There is no stack yet; only r12 is used as
 * scratch.  r0-r3 and a non-zero marker go into theseus_sbl_regs, in U-Boot's
 * own .data (relocation carries it along).  Nothing else is written.
 */
#include <linux/linkage.h>

	.section .data
	.align	5			@ one 32-byte cache line
	.globl	theseus_sbl_regs
theseus_sbl_regs:
	.word	0, 0, 0, 0, 0		@ r0, r1, r2, r3, marker

	.text
	.arm
ENTRY(save_boot_params)
	ldr	r12, =theseus_sbl_regs
	stmia	r12, {r0-r3}
	str	r12, [r12, #16]		@ marker: the buffer's own address, never 0
	mcr	p15, 0, r12, c7, c10, 1	@ DCCMVAC: to memory, in case the D-cache is on
	dsb	sy
	b	save_boot_params_ret
	.ltorg				@ the literal for theseus_sbl_regs, inside the function
ENDPROC(save_boot_params)
