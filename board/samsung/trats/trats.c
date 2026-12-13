// SPDX-License-Identifier: GPL-2.0+
/*
 * Copyright (C) 2011 Samsung Electronics
 * Heungjun Kim <riverful.kim@samsung.com>
 * Kyungmin Park <kyungmin.park@samsung.com>
 * Donghwa Lee <dh09.lee@samsung.com>
 */

#include <env.h>
#include <log.h>
#include <asm/io.h>
#include <asm/gpio.h>
#include <asm/arch/cpu.h>
#include <asm/arch/pinmux.h>
#include <asm/arch/clock.h>
#include <asm/arch/mipi_dsim.h>
#include <asm/arch/watchdog.h>
#include <asm/arch/power.h>
#include <linux/delay.h>
#include <power/pmic.h>
#include <usb/dwc2_udc.h>
#include <power/max8997_pmic.h>
#include <power/max8997_muic.h>
#include <power/battery.h>
#include <power/max17042_fg.h>
#include <power/pmic.h>
#include <libtizen.h>
#include <usb.h>
#include <usb_mass_storage.h>
#include <autoboot.h>
#include <fdt_support.h>
#include <linux/libfdt.h>
#include <bootm.h>
#include <cpu_func.h>
#include <asm/cache.h>
#include <samsung/misc.h>

#include "setup.h"

unsigned int board_rev;

#ifdef CONFIG_REVISION_TAG
u32 get_board_rev(void)
{
	return board_rev;
}
#endif

struct dwc2_plat_otg_data s5pc210_otg_data;

unsigned char max8997_reg_ldo(int uV)
{
	unsigned char ret;
	if (uV <= 800000)
		return 0;
	if (uV >= 3950000)
		return MAX8997_LDO_MAX_VAL;
	ret = (uV - 800000) / 50000;
	if (ret > MAX8997_LDO_MAX_VAL) {
		printf("MAX8997 LDO SETTING ERROR (%duV) -> %u\n", uV, ret);
		ret = MAX8997_LDO_MAX_VAL;
	}

	return ret;
}

static int pmic_init_max8997(void)
{
	printf("%s\n", __func__);
	struct udevice *dev;
	int i = 0, ret = 0;
	u32 val;

	ret = pmic_get("max8997-pmic@66", &dev);
	if (ret)
		return ret;

	/* BUCK1 VARM: 1.2V */
	val = (1200000 - 650000) / 25000;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK1DVS1, val);
	val = ENBUCK | ACTIVE_DISCHARGE;		/* DVS OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK1CTRL, val);

	/* BUCK2 VINT: 1.1V */
	val = (1100000 - 650000) / 25000;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK2DVS1, val);
	val = ENBUCK | ACTIVE_DISCHARGE;		/* DVS OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK2CTRL, val);


	/* BUCK3 G3D: 1.1V - OFF */
	val |= pmic_reg_read(dev, MAX8997_REG_BUCK3CTRL);
	val &= ~ENBUCK;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK3CTRL, val);

	val = (1100000 - 750000) / 50000;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK3DVS, val);

	/* BUCK4 CAMISP: 1.2V - OFF */
	val |= pmic_reg_read(dev, MAX8997_REG_BUCK4CTRL);
	val &= ~ENBUCK;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK4CTRL, val);

	val = (1200000 - 650000) / 25000;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK4DVS, val);

	/* BUCK5 VMEM: 1.2V */
	val = (1200000 - 650000) / 25000;
	for (i = 0; i < 8; i++)
		ret |= pmic_reg_write(dev, MAX8997_REG_BUCK5DVS1 + i, val);

	val = ENBUCK | ACTIVE_DISCHARGE;		/* DVS OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK5CTRL, val);

	/* BUCK6 CAM AF: 2.8V */
	/* No Voltage Setting Register */
	/* GNSLCT 3.0X */
	val = GNSLCT;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK6CTRL, val);

	/* BUCK7 VCC_SUB: 2.0V */
	val = (2000000 - 750000) / 50000;
	ret |= pmic_reg_write(dev, MAX8997_REG_BUCK7DVS, val);

	/* LDO1 VADC: 3.3V */
	val = max8997_reg_ldo(3300000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO1CTRL, val);

	/* LDO1 Disable active discharging */
	val |= pmic_reg_read(dev, MAX8997_REG_LDO1CONFIG);
	val &= ~LDO_ADE;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO1CONFIG, val);

	/* LDO2 VALIVE: 1.1V */
	val = max8997_reg_ldo(1100000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO2CTRL, val);

	/* LDO3 VUSB/MIPI: 1.1V */
	val = max8997_reg_ldo(1100000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO3CTRL, val);

	/*
	 * LDO4 VMIPI: 1.8V
	 * Exynos Theseus: on the GT-I9100 this is the LD9040 panel's vdd3
	 * supply.  Leave it as the SBL left it (on), so that the panel keeps
	 * showing the SBL frame buffer that U-Boot draws its console into.
	 */
	if (!IS_ENABLED(CONFIG_THESEUS_I9100)) {
		val = max8997_reg_ldo(1800000) | DIS_LDO;	/* OFF */
		ret |= pmic_reg_write(dev, MAX8997_REG_LDO4CTRL, val);
	}

	/* LDO5 VHSIC: 1.2V */
	val = max8997_reg_ldo(1200000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO5CTRL, val);

	/* LDO6 VCC_1.8V_PDA: 1.8V */
	val = max8997_reg_ldo(1800000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO6CTRL, val);

	/* LDO7 CAM_ISP: 1.8V */
	val = max8997_reg_ldo(1800000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO7CTRL, val);

	/* LDO8 VDAC/VUSB: 3.3V */
	val = max8997_reg_ldo(3300000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO8CTRL, val);

	/* LDO9 VCC_2.8V_PDA: 2.8V */
	val = max8997_reg_ldo(2800000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO9CTRL, val);

	/* LDO10 VPLL: 1.1V */
	val = max8997_reg_ldo(1100000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO10CTRL, val);

	/* LDO11 TOUCH: 2.8V */
	val = max8997_reg_ldo(2800000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO11CTRL, val);

	/* LDO12 VTCAM: 1.8V */
	val = max8997_reg_ldo(1800000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO12CTRL, val);

	/*
	 * LDO13 VCC_3.0_LCD: 3.0V
	 * Exynos Theseus: the LD9040 panel's vci supply on the GT-I9100;
	 * left as the SBL left it (on), see LDO4 above.
	 */
	if (!IS_ENABLED(CONFIG_THESEUS_I9100)) {
		val = max8997_reg_ldo(3000000) | DIS_LDO;	/* OFF */
		ret |= pmic_reg_write(dev, MAX8997_REG_LDO13CTRL, val);
	}

	/* LDO14 MOTOR: 3.0V */
	val = max8997_reg_ldo(3000000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO14CTRL, val);

	/* LDO15 LED_A: 2.8V */
	val = max8997_reg_ldo(2800000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO15CTRL, val);

	/* LDO16 CAM_SENSOR: 1.8V */
	val = max8997_reg_ldo(1800000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO16CTRL, val);

	/* LDO17 VTF: 2.8V */
	val = max8997_reg_ldo(2800000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO17CTRL, val);

	/* LDO18 TOUCH_LED 3.3V */
	val = max8997_reg_ldo(3300000) | DIS_LDO;	/* OFF */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO18CTRL, val);

	/* LDO21 VDDQ: 1.2V */
	val = max8997_reg_ldo(1200000) | EN_LDO;
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO21CTRL, val);

	/* SAFEOUT for both 1 and 2: 4.9V, Active discharge, Enable */
	val = (SAFEOUT_4_90V << 0) | (SAFEOUT_4_90V << 2) |
		ACTDISSAFEO1 | ACTDISSAFEO2 | ENSAFEOUT1 | ENSAFEOUT2;
	ret |= pmic_reg_write(dev, MAX8997_REG_SAFEOUTCTRL, val);

	if (ret) {
		puts("MAX8997 PMIC setting error!\n");
		return -1;
	}

	return 0;
}

#if IS_ENABLED(CONFIG_THESEUS_AUTOBOOT_POLL)
/*
 * Exynos Theseus (GT-I9100): Volume Down is GPX2_1, active low (the same pin
 * as in the Linux exynos4210-i9100.dts).  Polled from the autoboot countdown
 * every 10 ms.  The pin is only read: the GPX2 data register is read with
 * readl(); its function (CON), pull (PUD) and drive registers are never
 * written, so the pin keeps the state the SBL left it in.
 *
 * The key must first be seen released during the countdown, then held for 5
 * consecutive samples (about 50 ms): a pin that reads "pressed" from the
 * start (unknown pin state) never triggers, so the default entry still boots.
 * Then pxe_label_override is set to the label in theseus_fallback_label.
 *
 * Holding Volume Down while powering on makes the GT-I9100's SBL enter
 * Download mode, so the key has to be pressed once the countdown runs.
 */
#define THESEUS_GPX2_CON	0x11000c40
#define THESEUS_GPX2_DAT	0x11000c44
#define THESEUS_GPX2_PUD	0x11000c48
#define THESEUS_VOLDOWN_BIT	BIT(1)

int theseus_autoboot_poll(void)
{
	static int shown, released, held, done;
	const char *label;

	if (done)
		return 1;
	if (!shown) {
		shown = 1;
		printf("Theseus: GPX2 con %08x dat %02x pud %04x\n",
		       readl(THESEUS_GPX2_CON), readl(THESEUS_GPX2_DAT) & 0xff,
		       readl(THESEUS_GPX2_PUD) & 0xffff);
	}
	if (readl(THESEUS_GPX2_DAT) & THESEUS_VOLDOWN_BIT) {
		released = 1;
		held = 0;
		return 0;
	}
	if (!released)
		return 0;
	if (++held < 5)
		return 0;
	label = env_get("theseus_fallback_label");
	if (!label)
		return 0;
	env_set("pxe_label_override", label);
	printf("Theseus: Volume Down is held: booting the known-good label %s\n", label);
	done = 1;
	return 1;
}
#endif

int exynos_power_init(void)
{
	int ret;

	/*
	 * For PMIC/MUIC the I2C bus is named as I2C5, but it is connected
	 * to logical I2C adapter 0
	 *
	 * The FUEL_GAUGE is marked as I2C9 on the schematic, but connected
	 * to logical I2C adapter 1
	 */
	ret = pmic_init_max8997();
	if (ret)
		return ret;

	return 0;
}

static unsigned int get_hw_revision(void)
{
	int hwrev = 0;
	char str[10];
	int i;

	/* hw_rev[3:0] == GPE1[3:0] */
	for (i = 0; i < 4; i++) {
		int pin = i + EXYNOS4_GPIO_E10;

		sprintf(str, "hw_rev%d", i);
		gpio_request(pin, str);
		gpio_cfg_pin(pin, S5P_GPIO_INPUT);
		gpio_set_pull(pin, S5P_GPIO_PULL_NONE);
	}

	udelay(1);

	for (i = 0; i < 4; i++)
		hwrev |= (gpio_get_value(EXYNOS4_GPIO_E10 + i) << i);

	debug("hwrev 0x%x\n", hwrev);

	return hwrev;
}

static void check_hw_revision(void)
{
	int hwrev;

	hwrev = get_hw_revision();

	board_rev |= hwrev;
}

#if IS_ENABLED(CONFIG_THESEUS_SBL_PARAMS)
/*
 * Exynos Theseus (GT-I9100): record what the SBL hands over, read-only.
 *
 * The SBL decides recovery and charger boots before U-Boot runs and tells the
 * next stage through its boot parameters (the stock kernel's init reads
 * "bootmode" from the command line).  This records them without acting on
 * them: save_boot_params (board/samsung/common/theseus_sbl.S) keeps r0-r3,
 * theseus_sbl_capture() copies the ATAG list r2 points to and reads the PMU's
 * reset status and INFORM0-7, and ft_board_setup() adds all of it to /chosen
 * in the DTB handed to Linux.
 *
 * The ATAG list must lie in DRAM below U-Boot's load address (CONFIG_TEXT_BASE):
 * nothing loads there (the early stack is at CONFIG_CUSTOM_SYS_INIT_SP_ADDR,
 * images go to the *_addr_r addresses).  Only that window is read, at most
 * THESEUS_ATAG_MAX bytes, and only up to the terminating zero-size tag.
 */
#define THESEUS_ATAG_CORE	0x54410001
#define THESEUS_ATAG_LOW	0x40000000
#define THESEUS_ATAG_HIGH	CONFIG_TEXT_BASE
#define THESEUS_ATAG_MAX	4096

/* theseus,sbl-atags-status */
#define THESEUS_ATAGS_COMPLETE	0
#define THESEUS_ATAGS_NOT_SAVED	1	/* save_boot_params did not run */
#define THESEUS_ATAGS_BAD_PTR	2	/* r2 outside the window or unaligned */
#define THESEUS_ATAGS_NO_CORE	3	/* r2 does not start with ATAG_CORE */
#define THESEUS_ATAGS_TRUNCATED	4	/* bad tag size or longer than the window */

extern u32 theseus_sbl_regs[5];		/* r0, r1, r2, r3, marker */
static u8 theseus_atags[THESEUS_ATAG_MAX] __aligned(4);
static u32 theseus_atags_len;
static u32 theseus_atags_status = THESEUS_ATAGS_NOT_SAVED;
static u32 theseus_rst_stat;
static u32 theseus_inform[8];

static void theseus_sbl_capture(void)
{
	struct exynos4_power *pmu =
		(struct exynos4_power *)samsung_get_base_power();
	const u32 *p;
	u32 base, off = 0, size;

	theseus_rst_stat = readl(&pmu->rst_stat);
	theseus_inform[0] = readl(&pmu->inform0);
	theseus_inform[1] = readl(&pmu->inform1);
	theseus_inform[2] = readl(&pmu->inform2);
	theseus_inform[3] = readl(&pmu->inform3);
	theseus_inform[4] = readl(&pmu->inform4);
	theseus_inform[5] = readl(&pmu->inform5);
	theseus_inform[6] = readl(&pmu->inform6);
	theseus_inform[7] = readl(&pmu->inform7);

	if (!theseus_sbl_regs[4])
		return;
	base = theseus_sbl_regs[2];
	if (base < THESEUS_ATAG_LOW || base > THESEUS_ATAG_HIGH - 8 || (base & 3)) {
		theseus_atags_status = THESEUS_ATAGS_BAD_PTR;
		return;
	}
	p = (const u32 *)(uintptr_t)base;
	if (p[1] != THESEUS_ATAG_CORE) {
		theseus_atags_status = THESEUS_ATAGS_NO_CORE;
		return;
	}
	theseus_atags_status = THESEUS_ATAGS_TRUNCATED;
	while (off + 8 <= THESEUS_ATAG_MAX && base + off + 8 <= THESEUS_ATAG_HIGH) {
		size = p[off / 4];
		if (!size) {
			off += 8;	/* the terminating tag, kept */
			theseus_atags_status = THESEUS_ATAGS_COMPLETE;
			break;
		}
		if (size < 2 || size > THESEUS_ATAG_MAX / 4 ||
		    off + size * 4 > THESEUS_ATAG_MAX ||
		    base + off + size * 4 > THESEUS_ATAG_HIGH)
			break;
		off += size * 4;
	}
	if (off > THESEUS_ATAG_MAX)
		off = THESEUS_ATAG_MAX;
	memcpy(theseus_atags, p, off);
	theseus_atags_len = off;
}

#if CONFIG_IS_ENABLED(THESEUS_ANDROID_BOOT_MODES)
#include <theseus_bootmode.h>

#define THESEUS_ATAG_CMDLINE	0x54410009
#define THESEUS_RST_SWRESET	BIT(29)

/*
 * Measured on the GT-I9100: the recovery key combo (Volume Up + Home + Power)
 * adds "bootmode=2" to the ATAG command line; RST_STAT is 0x20000000
 * (SWRESET) after Linux reboots and 0x00010000 after a power-key or charger
 * power-on; INFORM2 is 1 whenever a charger is attached, warm reboots
 * included.  So a charger boot is INFORM2 == 1 without SWRESET.
 */
bool theseus_sbl_recovery(void)
{
	const char *c, *end, *tok = "bootmode=2";
	const size_t n = 10;		/* strlen("bootmode=2") */
	u32 off = 0, size, tag;

	if (theseus_atags_status != THESEUS_ATAGS_COMPLETE)
		return false;
	while (off + 8 <= theseus_atags_len) {
		size = *(const u32 *)(theseus_atags + off);
		tag = *(const u32 *)(theseus_atags + off + 4);
		if (size < 2 || off + size * 4 > theseus_atags_len)
			return false;
		if (tag == THESEUS_ATAG_CMDLINE)
			break;
		off += size * 4;
	}
	if (off + 8 > theseus_atags_len)
		return false;
	c = (const char *)theseus_atags + off + 8;
	end = c + (size - 2) * 4;
	for (; c + n <= end && *c; c++) {
		if (c != (const char *)theseus_atags + off + 8 && c[-1] != ' ')
			continue;
		if (memcmp(c, tok, n))
			continue;
		if (c + n == end || c[n] == ' ' || c[n] == '\0')
			return true;
	}
	return false;
}

bool theseus_sbl_charger(void)
{
	return !(theseus_rst_stat & THESEUS_RST_SWRESET) &&
	       theseus_inform[2] == 1;
}
#endif

/* Never fails the boot: a property that does not fit is just left out. */
int ft_board_setup(void *blob, struct bd_info *bd)
{
	fdt32_t v[8];
	int node, i;

	node = fdt_find_or_add_subnode(blob, 0, "chosen");
	if (node < 0)
		return 0;
	for (i = 0; i < 4; i++)
		v[i] = cpu_to_fdt32(theseus_sbl_regs[i]);
	fdt_setprop(blob, node, "theseus,sbl-regs", v, 4 * sizeof(fdt32_t));
	fdt_setprop_u32(blob, node, "theseus,sbl-atags-status", theseus_atags_status);
	if (theseus_atags_len)
		fdt_setprop(blob, node, "theseus,sbl-atags", theseus_atags,
			    theseus_atags_len);
	fdt_setprop_u32(blob, node, "theseus,rst-stat", theseus_rst_stat);
	for (i = 0; i < 8; i++)
		v[i] = cpu_to_fdt32(theseus_inform[i]);
	fdt_setprop(blob, node, "theseus,inform", v, sizeof(v));
	return 0;
}
#endif

void exynos_init(void)
{
	check_hw_revision();
	printf("HW Revision:\t0x%x\n", board_rev);
#if IS_ENABLED(CONFIG_THESEUS_SBL_PARAMS)
	theseus_sbl_capture();
	printf("Theseus: SBL r1 %08x r2 %08x, ATAGs %u bytes (status %u), RST_STAT %08x\n",
	       theseus_sbl_regs[1], theseus_sbl_regs[2], theseus_atags_len,
	       theseus_atags_status, theseus_rst_stat);
#if CONFIG_IS_ENABLED(THESEUS_ANDROID_BOOT_MODES)
	if (theseus_sbl_recovery())
		printf("Theseus: SBL asks for recovery (bootmode=2)\n");
	else if (theseus_sbl_charger())
		printf("Theseus: charger power-on (INFORM2=1, no SWRESET)\n");
#endif
#endif
}

#ifdef CONFIG_USB_GADGET
static int s5pc210_phy_control(int on)
{
	struct udevice *dev;
	int reg, ret;

	ret = pmic_get("max8997-pmic@66", &dev);
	if (ret)
		return ret;

	if (on) {
		reg = pmic_reg_read(dev, MAX8997_REG_SAFEOUTCTRL);
		reg |= ENSAFEOUT1;
		ret = pmic_reg_write(dev, MAX8997_REG_SAFEOUTCTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}
		reg = pmic_reg_read(dev, MAX8997_REG_LDO3CTRL);
		reg |= EN_LDO;
		ret = pmic_reg_write(dev, MAX8997_REG_LDO3CTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}
		reg = pmic_reg_read(dev, MAX8997_REG_LDO8CTRL);
		reg |= EN_LDO;
		ret = pmic_reg_write(dev, MAX8997_REG_LDO8CTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}
	} else {
		reg = pmic_reg_read(dev, MAX8997_REG_LDO8CTRL);
		reg &= DIS_LDO;
		ret = pmic_reg_write(dev, MAX8997_REG_LDO8CTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}
		reg = pmic_reg_read(dev, MAX8997_REG_LDO3CTRL);
		reg &= DIS_LDO;
		ret = pmic_reg_write(dev, MAX8997_REG_LDO3CTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}
		reg = pmic_reg_read(dev, MAX8997_REG_SAFEOUTCTRL);
		reg &= ~ENSAFEOUT1;
		ret = pmic_reg_write(dev, MAX8997_REG_SAFEOUTCTRL, reg);
		if (ret) {
			puts("MAX8997 setting error!\n");
			return ret;
		}

	}

	return 0;
}

struct dwc2_plat_otg_data s5pc210_otg_data = {
	.phy_control	= s5pc210_phy_control,
	.regs_phy	= EXYNOS4_USBPHY_BASE,
	.regs_otg	= EXYNOS4_USBOTG_BASE,
	.usb_phy_ctrl	= EXYNOS4_USBPHY_CONTROL,
	.usb_flags	= PHY0_SLEEP,
};

int board_usb_init(int index, enum usb_init_type init)
{
	debug("USB_udc_probe\n");
	return dwc2_udc_probe(&s5pc210_otg_data);
}

int g_dnl_board_usb_cable_connected(void)
{
	struct udevice *dev;
	int ret;

	ret = pmic_get("max8997-pmic@66", &dev);
	if (ret)
		return 0;

	return !!muic->chrg->chrg_type(muic);

}
#endif

static void pmic_reset(void)
{
	gpio_direction_output(EXYNOS4_GPIO_X07, 1);
	gpio_set_pull(EXYNOS4_GPIO_X27, S5P_GPIO_PULL_NONE);
}

static void board_clock_init(void)
{
	struct exynos4_clock *clk =
		(struct exynos4_clock *)samsung_get_base_clock();

	writel(CLK_SRC_CPU_VAL, (unsigned int)&clk->src_cpu);
	writel(CLK_SRC_TOP0_VAL, (unsigned int)&clk->src_top0);
	writel(CLK_SRC_FSYS_VAL, (unsigned int)&clk->src_fsys);
	writel(CLK_SRC_PERIL0_VAL, (unsigned int)&clk->src_peril0);

	writel(CLK_DIV_CPU0_VAL, (unsigned int)&clk->div_cpu0);
	writel(CLK_DIV_CPU1_VAL, (unsigned int)&clk->div_cpu1);
	writel(CLK_DIV_DMC0_VAL, (unsigned int)&clk->div_dmc0);
	writel(CLK_DIV_DMC1_VAL, (unsigned int)&clk->div_dmc1);
	writel(CLK_DIV_LEFTBUS_VAL, (unsigned int)&clk->div_leftbus);
	writel(CLK_DIV_RIGHTBUS_VAL, (unsigned int)&clk->div_rightbus);
	writel(CLK_DIV_TOP_VAL, (unsigned int)&clk->div_top);
	writel(CLK_DIV_FSYS1_VAL, (unsigned int)&clk->div_fsys1);
	writel(CLK_DIV_FSYS2_VAL, (unsigned int)&clk->div_fsys2);
	writel(CLK_DIV_FSYS3_VAL, (unsigned int)&clk->div_fsys3);
	writel(CLK_DIV_PERIL0_VAL, (unsigned int)&clk->div_peril0);
	writel(CLK_DIV_PERIL3_VAL, (unsigned int)&clk->div_peril3);

	writel(PLL_LOCKTIME, (unsigned int)&clk->apll_lock);
	writel(PLL_LOCKTIME, (unsigned int)&clk->mpll_lock);
	writel(PLL_LOCKTIME, (unsigned int)&clk->epll_lock);
	writel(PLL_LOCKTIME, (unsigned int)&clk->vpll_lock);
	writel(APLL_CON1_VAL, (unsigned int)&clk->apll_con1);
	writel(APLL_CON0_VAL, (unsigned int)&clk->apll_con0);
	writel(MPLL_CON1_VAL, (unsigned int)&clk->mpll_con1);
	writel(MPLL_CON0_VAL, (unsigned int)&clk->mpll_con0);
	writel(EPLL_CON1_VAL, (unsigned int)&clk->epll_con1);
	writel(EPLL_CON0_VAL, (unsigned int)&clk->epll_con0);
	writel(VPLL_CON1_VAL, (unsigned int)&clk->vpll_con1);
	writel(VPLL_CON0_VAL, (unsigned int)&clk->vpll_con0);

	writel(CLK_GATE_IP_CAM_VAL, (unsigned int)&clk->gate_ip_cam);
	writel(CLK_GATE_IP_VP_VAL, (unsigned int)&clk->gate_ip_tv);
	writel(CLK_GATE_IP_MFC_VAL, (unsigned int)&clk->gate_ip_mfc);
	writel(CLK_GATE_IP_G3D_VAL, (unsigned int)&clk->gate_ip_g3d);
	writel(CLK_GATE_IP_IMAGE_VAL, (unsigned int)&clk->gate_ip_image);
	writel(CLK_GATE_IP_LCD0_VAL, (unsigned int)&clk->gate_ip_lcd0);
	writel(CLK_GATE_IP_LCD1_VAL, (unsigned int)&clk->gate_ip_lcd1);
	writel(CLK_GATE_IP_FSYS_VAL, (unsigned int)&clk->gate_ip_fsys);
	writel(CLK_GATE_IP_GPS_VAL, (unsigned int)&clk->gate_ip_gps);
	writel(CLK_GATE_IP_PERIL_VAL, (unsigned int)&clk->gate_ip_peril);
	writel(CLK_GATE_IP_PERIR_VAL, (unsigned int)&clk->gate_ip_perir);
	writel(CLK_GATE_BLOCK_VAL, (unsigned int)&clk->gate_block);
}

static void board_power_init(void)
{
	struct exynos4_power *pwr =
		(struct exynos4_power *)samsung_get_base_power();

	/* PS HOLD */
	writel(EXYNOS4_PS_HOLD_CON_VAL, (unsigned int)&pwr->ps_hold_control);

	/* Set power down */
	writel(0, (unsigned int)&pwr->cam_configuration);
	writel(0, (unsigned int)&pwr->tv_configuration);
	writel(0, (unsigned int)&pwr->mfc_configuration);
	writel(0, (unsigned int)&pwr->g3d_configuration);
	writel(0, (unsigned int)&pwr->lcd1_configuration);
	writel(0, (unsigned int)&pwr->gps_configuration);
	writel(0, (unsigned int)&pwr->gps_alive_configuration);

	/* It is necessary to power down core 1 */
	/* to successfully boot CPU1 in kernel */
	writel(0, (unsigned int)&pwr->arm_core1_configuration);
}

static void exynos_uart_init(void)
{
	/* UART_SEL GPY4[7] (part2) at EXYNOS4 */
	gpio_request(EXYNOS4_GPIO_Y47, "uart_sel");
	gpio_set_pull(EXYNOS4_GPIO_Y47, S5P_GPIO_PULL_UP);
	gpio_direction_output(EXYNOS4_GPIO_Y47, 1);
}

int exynos_early_init_f(void)
{
	wdt_stop();
	pmic_reset();
	board_clock_init();
	exynos_uart_init();
	board_power_init();

	return 0;
}

int lcd_power(void)
{
	struct udevice *dev;
	int ret = 0;

	ret = pmic_get("max8997-pmic@66", &dev);
	if (ret)
		return -ENODEV;

	/* LDO15 voltage: 2.2v */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO15CTRL, 0x1c | EN_LDO);
	/* LDO13 voltage: 3.0v */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO13CTRL, 0x2c | EN_LDO);

	if (ret) {
		puts("MAX8997 LDO setting error!\n");
		return -1;
	}
	return 0;
}

int mipi_power(void)
{
	struct udevice *dev;
	int ret = 0;

	ret = pmic_get("max8997-pmic@66", &dev);
	if (ret)
		return -ENODEV;

	/* LDO3 voltage: 1.1v */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO3CTRL, 0x6 | EN_LDO);
	/* LDO4 voltage: 1.8v */
	ret |= pmic_reg_write(dev, MAX8997_REG_LDO4CTRL, 0x14 | EN_LDO);

	if (ret) {
		puts("MAX8997 LDO setting error!\n");
		return -1;
	}
	return 0;
}

#if IS_ENABLED(CONFIG_THESEUS_SBL_BOOTCODE_CLEAR)
/*
 * Exynos Theseus: the SBL's "booting code".  The GT-I9100's SBL reads the word
 * at the start of DRAM whenever it starts, on a cold or a warm reset;
 * 0x66262562 or 0x66262563 there make it erase the eMMC's first 4 MiB (PIT
 * and GPT).  The SBL itself never leaves either value behind, and U-Boot
 * never stores one; this only makes sure that no image U-Boot loaded can
 * leave one there for the next reset.  A read, a compare and at most one
 * 32-bit write of 0 to RAM; the cache line is flushed so that the 0 is in
 * DRAM before a reset.
 */
#define THESEUS_SBL_BOOTCODE_ADDR	0x40000000
#define THESEUS_SBL_BOOTCODE_ERASE	0x66262562
#define THESEUS_SBL_BOOTCODE_ERASE_ONLY	0x66262563

void theseus_sbl_bootcode_clear(void)
{
	u32 v = readl(THESEUS_SBL_BOOTCODE_ADDR);

	if (v != THESEUS_SBL_BOOTCODE_ERASE &&
	    v != THESEUS_SBL_BOOTCODE_ERASE_ONLY)
		return;
	writel(0, THESEUS_SBL_BOOTCODE_ADDR);
	flush_dcache_range(THESEUS_SBL_BOOTCODE_ADDR,
			   THESEUS_SBL_BOOTCODE_ADDR + ARCH_DMA_MINALIGN);
	printf("Theseus: cleared the SBL erase code at 0x%08x\n",
	       THESEUS_SBL_BOOTCODE_ADDR);
}

/* bootm_final(), right before the jump to Linux (bootm, bootz, bootflow) */
void board_quiesce_devices(void)
{
	theseus_sbl_bootcode_clear();
}
#endif
