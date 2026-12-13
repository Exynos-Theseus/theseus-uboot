// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * Exynos Theseus: build-time checks for CONFIG_THESEUS_READONLY_CMDS
 *
 * Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
 *
 * The write subcommands of mmc, mem, i2c, pmic and gpio are removed in their
 * own files.  The commands below have Kconfig options of their own; with
 * read-only commands they must stay off.  This file only holds checks and
 * contributes no code.
 */

#if IS_ENABLED(CONFIG_CMD_LOADB) || IS_ENABLED(CONFIG_CMD_LOADS)
#error "THESEUS_READONLY_CMDS: loadb/loadx/loady/loads write arbitrary memory"
#endif
#if IS_ENABLED(CONFIG_CMD_RANDOM)
#error "THESEUS_READONLY_CMDS: random fills arbitrary memory"
#endif
#if IS_ENABLED(CONFIG_CMD_CRC32)
#error "THESEUS_READONLY_CMDS: crc32 can store its result at any address"
#endif
