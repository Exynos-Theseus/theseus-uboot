/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Exynos Theseus: boot modes Samsung's boot loader asks for
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * With CONFIG_THESEUS_ANDROID_BOOT_MODES, bootmeth_android asks the board,
 * which decides from the parameters it recorded (CONFIG_THESEUS_SBL_PARAMS).
 * Read-only: nothing is written anywhere.
 */
#ifndef __THESEUS_BOOTMODE_H
#define __THESEUS_BOOTMODE_H

#include <linux/types.h>

/* the boot loader was asked for recovery (for example, by the key combo) */
bool theseus_sbl_recovery(void);
/* the phone was powered on by a charger, not by the user or a reboot */
bool theseus_sbl_charger(void);

#endif
