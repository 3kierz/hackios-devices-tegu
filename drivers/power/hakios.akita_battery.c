/*
 * The Pixel 9a's battery and charger, for Darwin: the MAX77779's fuel gauge and charger, and the MAX77759 USB-C port
 * controller, read over I2C every five seconds (fuelgauge=1) and handed to drivers/power/hakios.battery.c
 * (hakios_battery_report): the kern.hakios.battery_* sysctls, and HakiosBattery, the IOPMPowerSource that the status
 * bar's battery, the lock screen's "Charging" and Settings > Battery read.
 *
 * THE BUS: hsi2c6 at 0x108d0000 (Android: i2c-6 under 108d0000.hsi2c), an Exynos 7 HSI2C in a USI block. On it: the
 * gauge (0x36), the charger (0x69), the port controller (0x25), and the MAX77779's PMIC, scratch and current monitor.
 * Nothing of HakiOS's sets this bus up. The Pixel 8's battery bus was also its eUSB repeater's, which U-Boot sets up;
 * the Pixel 9a's repeater is on hsi2c9. Google's bootloader talks to the charger, so the bus is expected as it leaves
 * it. What is found is said at the start: the USI's mode, its CON and OPTION, the controller's registers and the pins'
 * function. Then only what a transfer needs and is missing is set:
 *   - the USI's mode: I2C, 4, in sysreg_peric0 + 0x14 (the node's samsung,usi-offset);
 *   - the USI out of reset;
 *   - auto mode and the FIFOs;
 *   - if there are none, fast-mode timings for 400 kHz from the 200 MHz clock (Linux's formula).
 * The pins (gpp12-0 and -1, function 3, pulled up as Android has them) are only read. Transfers are polled, as U-Boot's
 * drivers/i2c/exynos_hs_i2c.c does them (completion and errors in INT_STATUS).
 *
 * THE CHIPS: the registers are Google's max77779_regs.h. The scales were read against Android's own values on this
 * phone (2026-12-19).
 *   gauge 0x36, little-endian words:
 *     0x00 Status (bit 3: no battery)
 *     0x06 RepCap, 0x18 DesignCap, 0x23 FullCapNom: 2.5 mAh a step
 *     0x07 RepSOC: 1/256 %
 *     0x17 Cycles: quarters of a cycle
 *     0x1a VCell: 78.125 uV
 *     0x1b Temp: 1/256 C
 *     0x1c Current, 0x1d AvgCurrent: 781.25 uA, signed, more than 0 while charging. The sense resistor is Google's
 *          default of 2 mOhm, as tegu's tree gives none. (The MAX77759's map differs: RepSOC 0x06, VCell 0x09,
 *          Current 0x0a.)
 *   charger 0x69, bytes:
 *     0x00 CHGIN_I_ADC: 16 bits, 166 uA. 0x02 CHGIN_V_ADC: 625 uV.
 *     0xb6 CHG_INT_OK: bit 6 CHGIN_OK (a source on the USB port), bit 5 WCIN_OK (one on the coil)
 *     0xb8 CHG_DETAILS_01, bits 3:0 CHG_DTLS: 0 precharge, 1 constant current, 2 constant voltage, 3 top-off, 4 done,
 *          0xb off by its watchdog; others not charging
 *     0xbc CHG_CNFG_00: bits 3:0 the mode (5: charger and buck on), bits 7:6 WDTCLR
 *     0xbe CHG_CNFG_02: CHGCC, bits 5:0, 133 mA + 66.67 mA a step from 2
 *     0xc2 CHG_CNFG_06: CHGPROT, bits 3:2
 *     0xc5 CHG_CNFG_09: CHGIN_ILIM, bits 6:0, 100 mA + 25 mA a step from 3
 *     0xcb CHG_CNFG_15: bit 0 WDTEN, the charger's 80 s watchdog (behind CHGPROT)
 *   port controller 0x25 (TCPCI):
 *     0x1d CC_STATUS: bit 4 the phone the sink; bits 1:0 / 3:2 CC1 / CC2, what the source advertises: 1 default,
 *          2 1.5 A, 3 3.0 A
 *     0x93 the MAX77759's USB data switch, connected again after BC1.2
 *
 * CHARGING: charger=0 leaves the charger as it is found (read only). On this phone and cable (a computer's USB-C port
 * advertising 3 A), Android had mode 5, CHGIN_ILIM 3 A (0x77), the watchdog off, and charging at constant current.
 * What the bootloader leaves for HakiOS is said at the start. Three things may be done to it, each said when done:
 *   - the watchdog: if WDTEN is set, WDTCLR is written at every look, every 5 s (it would stop charging after 80 s);
 *   - the mode: with a source on the cable and a battery not full, 0 (all off) or 4 (buck only) is made 5;
 *   - the input limit: raised to what the source advertises on CC (1.5 or 3 A, Android's own choice); never lowered,
 *     and left alone for a source that advertises only USB's default current.
 * The charge current, the voltage and the temperature limits (the chip's JEITA) stay the bootloader's and the chip's.
 */
#include <kern/clock.h>
#include <kern/startup.h>
#include <kern/thread.h>
#include <kern/thread_call.h>
#include <libkern/libkern.h>
#include <mach/mach_types.h>
#include <pexpert/pexpert.h>
#include <sys/hakios.input.h>
#include <sys/sysctl.h>
#include <sys/systm.h>

extern vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);

#define HSI2C_PHYS              0x108d0000UL    /* hsi2c6 */
#define SYSREG_PERIC0_PHYS      0x10821000UL    /* the peric0 USIs' modes */
#define USI_MODE                0x14            /* hsi2c6's: the node's samsung,usi-offset */
#define USI_MODE_MASK           0x7
#define USI_MODE_I2C            0x4
#define GPP12_CON_PHYS          0x10840180UL    /* pinctrl@10840000's bank gpp12 (the 13th, 0x20 apart): read only */

/* the HSI2C's registers (U-Boot's struct exynos5_hsi2c, Linux's i2c-exynos5.c) */
#define CTL                     0x00
#define FIFO_CTL                0x04
#define INT_STAT                0x24
#define FIFO_STAT               0x30
#define TX_DATA                 0x34
#define RX_DATA                 0x38
#define CONF                    0x40
#define AUTO_CONF               0x44
#define TIMEOUT                 0x48
#define TRANS_STATUS            0x50
#define TIMING_FS1              0x60
#define TIMING_FS2              0x64
#define TIMING_FS3              0x68
#define TIMING_SLA              0x6c
#define ADDR                    0x70
#define USI_CON                 0xc4            /* the USI v2's own registers, in the controller's page */
#define USI_OPTION              0xc8

#define CTL_FUNC_MODE_I2C       (1u << 0)
#define CTL_MASTER              (1u << 3)
#define CTL_RXCHON              (1u << 6)
#define CTL_TXCHON              (1u << 7)
#define FIFO_RX_EN              (1u << 0)
#define FIFO_TX_EN              (1u << 1)
#define CONF_HS_MODE            (1u << 29)
#define CONF_AUTO_MODE          (1u << 31)
#define AUTO_READ               (1u << 16)
#define AUTO_STOP               (1u << 17)
#define AUTO_RUN                (1u << 31)
#define TIMEOUT_EN              (1u << 31)
#define INT_DONE                (1u << 7)
#define INT_ABORT               (1u << 8)
#define INT_NO_ACK              (1u << 9)
#define INT_NO_DEV              (1u << 10)
#define INT_TIMEOUT             (1u << 11)
#define INT_ALL                 (INT_DONE | INT_ABORT | INT_NO_ACK | INT_NO_DEV | INT_TIMEOUT)
#define FIFO_TX_FULL            (1u << 7)
#define FIFO_RX_EMPTY           (1u << 24)
#define MASTER_BUSY             (1u << 17)
#define USI_CON_RESET           (1u << 0)
#define WAIT_US                 10000

#define GAUGE                   0x36
#define CHARGER                 0x69
#define TCPC                    0x25            /* the MAX77759's USB-C port controller (TCPCI) */
#define TCPC_CC_STATUS          0x1d
#define TCPC_POWER_STATUS       0x1e

/* the gauge's words */
#define FG_STATUS               0x00
#define FG_REPCAP               0x06
#define FG_REPSOC               0x07
#define FG_CYCLES               0x17
#define FG_DESIGNCAP            0x18
#define FG_VCELL                0x1a
#define FG_TEMP                 0x1b
#define FG_CURRENT              0x1c
#define FG_AVGCURRENT           0x1d
#define FG_DEVNAME              0x21
#define FG_FULLCAPNOM           0x23

/* the charger's bytes */
#define CHG_CHGIN_I_ADC         0x00            /* and 0x01; the voltage's at 0x02 and 0x03 */
#define CHG_INT_OK              0xb6
#define CHG_DETAILS_00          0xb7
#define CHG_DETAILS_01          0xb8
#define CHG_CNFG_00             0xbc
#define CHG_CNFG_02             0xbe
#define CHG_CNFG_06             0xc2
#define CHG_CNFG_09             0xc5
#define CHG_CNFG_12             0xc8
#define CHG_CNFG_15             0xcb

#define INT_OK_WCIN             (1u << 5)
#define INT_OK_CHGIN            (1u << 6)
#define CNFG_00_MODE            0x0f
#define CNFG_00_WDTCLR          0xc0
#define CNFG_00_WDTCLR_CLEAR    0x40
#define CNFG_06_CHGPROT         0x0c
#define CNFG_09_ILIM            0x7f
#define CNFG_15_WDTEN           0x01
#define MODE_ALL_OFF            0x0
#define MODE_BUCK_ON            0x4
#define MODE_CHARGER_BUCK_ON    0x5
#define DTLS_DONE               0x4
#define DTLS_WATCHDOG           0xb

#if defined(HAKIOS_AKITA_USB)
extern bool akita_usb_host_configured(void);    /* drivers/usb/hakios.akita_usb.c */
extern void akita_usb_reconnect(void);
#else
static bool akita_usb_host_configured(void) { return false; }
static void akita_usb_reconnect(void) {}
#endif

static vm_offset_t i2c;
static uint32_t errors;

static inline uint32_t
rd(uint32_t off)
{
	return *(volatile uint32_t *)(i2c + off);
}

static inline void
wr(uint32_t off, uint32_t v)
{
	*(volatile uint32_t *)(i2c + off) = v;
}

/* until (register & mask) == want; false after WAIT_US */
static bool
wait_for(uint32_t off, uint32_t mask, uint32_t want)
{
	for (unsigned i = 0; i < WAIT_US; i++) {
		if ((rd(off) & mask) == want) {
			return true;
		}
		delay(1);
	}
	return false;
}

/* the end of a transfer: done, or what went wrong (0 for done) */
static uint32_t
transfer_end(void)
{
	for (unsigned i = 0; i < WAIT_US; i++) {
		uint32_t s = rd(INT_STAT);

		if (s & INT_ALL) {
			wr(INT_STAT, s);
			return s & (INT_ABORT | INT_NO_ACK | INT_NO_DEV | INT_TIMEOUT) ? s : 0;
		}
		delay(1);
	}
	return ~0u;
}

/* one transfer to or from the chip at addr: len bytes, a stop after it or not (a repeated start follows) */
static bool
transfer(uint8_t addr, bool read, uint8_t *buf, unsigned len, bool stop)
{
	uint32_t end;
	bool ok = true;

	wr(TIMEOUT, rd(TIMEOUT) & ~TIMEOUT_EN);
	wr(ADDR, (uint32_t)(addr & 0x3ff) << 10);
	wr(CTL, (read ? CTL_RXCHON : CTL_TXCHON) | CTL_FUNC_MODE_I2C | CTL_MASTER);
	wr(INT_STAT, INT_ALL);
	wr(AUTO_CONF, len | AUTO_RUN | (stop ? AUTO_STOP : 0) | (read ? AUTO_READ : 0));
	for (unsigned i = 0; i < len && ok; i++) {
		if (read) {
			ok = wait_for(FIFO_STAT, FIFO_RX_EMPTY, 0);
			if (ok) {
				buf[i] = (uint8_t)rd(RX_DATA);
			}
		} else {
			ok = wait_for(FIFO_STAT, FIFO_TX_FULL, 0);
			if (ok) {
				wr(TX_DATA, buf[i]);
			}
		}
	}
	end = transfer_end();
	if (stop) {
		wait_for(TRANS_STATUS, MASTER_BUSY, 0);
	}
	wr(CTL, CTL_FUNC_MODE_I2C);
	if (!ok || end) {
		if (errors++ < 8) {
			printf("akita battery: I2C %s of %u bytes at %#x failed (%s, INT_STAT %#x)\n", read ? "read" : "write",
			    len, addr, ok ? "the end" : "the FIFO", end);
		}
		return false;
	}
	return true;
}

/* len bytes from register reg of the chip at addr: the register's number written, then a repeated start and the read */
static bool
read_regs(uint8_t addr, uint8_t reg, uint8_t *buf, unsigned len)
{
	return transfer(addr, false, &reg, 1, false) && transfer(addr, true, buf, len, true);
}

static bool
write_reg(uint8_t addr, uint8_t reg, uint8_t value)
{
	uint8_t b[2] = { reg, value };

	return transfer(addr, false, b, 2, true);
}

static bool
gauge_word(uint8_t reg, int32_t *value, bool is_signed)
{
	uint8_t b[2];

	if (!read_regs(GAUGE, reg, b, 2)) {
		return false;
	}
	*value = is_signed ? (int32_t)(int16_t)(b[0] | b[1] << 8) : (int32_t)(b[0] | b[1] << 8);
	return true;
}

/* the charger's input limit and charge current, in mA, from their codes (Google's max77779_charger.c) */
static int
ilim_ma(uint8_t code)
{
	code &= CNFG_09_ILIM;
	return code == 0 ? 0 : code <= 3 ? 100 : 100 + (code - 3) * 25;
}

static uint8_t
ilim_code(int ma)
{
	return ma >= 3200 ? 0x7f : (uint8_t)(0x04 + (ma - 125) / 25);
}

static int
chgcc_ma(uint8_t code)
{
	code &= 0x3f;
	return code == 0 ? 0 : code < 3 ? 133 : code >= 0x3c ? 4000 : 133 + ((code - 2) * 6667) / 100;
}

/*
 * THE BUS, as the bootloader leaves it: said, and what a transfer needs and is missing, set. False if it cannot be used
 * (not mapped).
 */
static bool
bus_setup(void)
{
	vm_offset_t sysreg = ml_io_map(SYSREG_PERIC0_PHYS, 0x100);
	vm_offset_t pins = ml_io_map(GPP12_CON_PHYS, 0x10);
	uint32_t mode = sysreg ? *(volatile uint32_t *)(sysreg + USI_MODE) : ~0u;
	uint32_t con = pins ? *(volatile uint32_t *)pins : ~0u;

	printf("akita battery: hsi2c6 as the bootloader left it: USI mode %#x, USI_CON %#x, USI_OPTION %#x, CTL %#x, "
	    "FIFO_CTL %#x, CONF %#x, FS timings %#x %#x %#x, SLA %#x; pins gpp12 CON %#x (SCL and SDA in function 3: "
	    "%s)\n", mode, rd(USI_CON), rd(USI_OPTION), rd(CTL), rd(FIFO_CTL), rd(CONF), rd(TIMING_FS1), rd(TIMING_FS2),
	    rd(TIMING_FS3), rd(TIMING_SLA), con, (con & 0xff) == 0x33 ? "yes" : "NO");
	if (sysreg && (mode & USI_MODE_MASK) != USI_MODE_I2C) {
		*(volatile uint32_t *)(sysreg + USI_MODE) = (mode & ~USI_MODE_MASK) | USI_MODE_I2C;
		printf("akita battery: the USI's mode made I2C (now %#x)\n", *(volatile uint32_t *)(sysreg + USI_MODE));
	}
	if (rd(USI_CON) & USI_CON_RESET) {
		wr(USI_CON, rd(USI_CON) & ~USI_CON_RESET);
		delay(10);
		printf("akita battery: the USI out of reset (USI_CON now %#x)\n", rd(USI_CON));
	}
	if (!(rd(CONF) & CONF_AUTO_MODE) || (rd(FIFO_CTL) & (FIFO_RX_EN | FIFO_TX_EN)) != (FIFO_RX_EN | FIFO_TX_EN)) {
		wr(CONF, rd(CONF) | CONF_AUTO_MODE);
		wr(FIFO_CTL, rd(FIFO_CTL) | FIFO_RX_EN | FIFO_TX_EN);
		printf("akita battery: auto mode and the FIFOs on (CONF %#x, FIFO_CTL %#x)\n", rd(CONF), rd(FIFO_CTL));
	}
	if (!(rd(CONF) & CONF_HS_MODE) && rd(TIMING_FS1) == 0 && rd(TIMING_FS2) == 0 && rd(TIMING_FS3) == 0) {
		/*
		 * Linux's exynos5_i2c_set_timing() for an Exynos 7: clock / bus = (div + 1) * (low + high + 2) + 8 + filter
		 * cycles; the low part 64 % of the cycle at fast mode, both at most 255.
		 */
		uint32_t filter = (rd(CONF) >> 16) & 7;
		uint32_t temp = 200000000 / 400000 - 8 - filter;
		uint32_t div = temp / 512, cycle = temp / (div + 1) - 2;
		uint32_t low = cycle * 64 / 100 > 0xff ? 0xff : cycle * 64 / 100;
		uint32_t high = cycle - low > 0xff ? 0xff : cycle - low;

		wr(TIMING_FS1, low << 24 | low << 16 | low << 8);
		wr(TIMING_FS2, (low / 2) << 24 | low << 8 | high);
		wr(TIMING_FS3, div << 16 | cycle);
		wr(TIMING_SLA, low / 2);
		printf("akita battery: no timings: 400 kHz from 200 MHz set (FS %#x %#x %#x)\n", rd(TIMING_FS1),
		    rd(TIMING_FS2), rd(TIMING_FS3));
	}
	return true;
}

/*
 * The charge current's thermal limit (Android's fcc cooling device, from hakios.akita_dvfs.c's controllers): asked for
 * from any thread, written by this driver's own thread on its next look (the I2C is its). The MAX77779's CHG_CNFG_02
 * CHGCC (bits 5:0; not behind CHGPROT on this chip); 0 asks for the charger's own value again (what it was before the
 * first limit). kern.hakios.charge_limit_ma (0: none).
 */
static volatile int32_t cc_wanted_ua;           /* 0 none */
static int32_t cc_applied_ua;                   /* what is in the charger (0: its own) */
static int cc_own = -1;                         /* CHGCC before the first limit; -1 not read */
static int charge_limit_ma;

SYSCTL_DECL(_kern_hakios);
SYSCTL_INT(_kern_hakios, OID_AUTO, charge_limit_ma, CTLFLAG_RD | CTLFLAG_LOCKED, &charge_limit_ma, 0,
    "the charge current's thermal limit, in mA (0: none)");

void akita_charger_limit_ua(int32_t ua);
void
akita_charger_limit_ua(int32_t ua)
{
	cc_wanted_ua = ua > 0 ? ua : 0;
}

static void
charge_limit_apply(void)
{
	int32_t want = cc_wanted_ua;
	uint8_t cc;
	int value;

	if (want == cc_applied_ua || !read_regs(CHARGER, CHG_CNFG_02, &cc, 1)) {
		return;
	}
	if (cc_own < 0) {
		cc_own = cc & 0x3f;
	}
	if (want == 0) {
		value = cc_own;
	} else {
		value = want <= 133000 ? 0x02 : want >= 4000000 ? 0x3c : 0x02 + (want - 133000) / 66670;
		value = value > cc_own && cc_own >= 0x02 ? cc_own : value;      /* never above the charger's own */
	}
	if (!write_reg(CHARGER, CHG_CNFG_02, (uint8_t)((cc & 0xc0) | value))) {
		return;
	}
	cc_applied_ua = want;
	charge_limit_ma = want / 1000;
	printf("akita battery: charge current %s (CHGCC 0x%02x, %d mA; the charger's own 0x%02x)\n", want ? "held down by "
	    "the heat" : "back to the charger's own", value, chgcc_ma((uint8_t)value), cc_own);
}

/*
 * charge=0 (a boot argument for power tests on the cable): the charger's mode to 0, all off -- the phone then runs from
 * its battery with the cable in, and the gauge's current is the phone's draw, as off the cable. Said with what it was;
 * the next boot's bootloader sets its own again. Nothing else here changes the charger after that.
 */
static bool charge_off;

static void
charge_off_for_tests(void)
{
	uint32_t charge = 1;
	uint8_t mode = 0, now = 0;

	if (!PE_parse_boot_argn("charge", &charge, sizeof(charge)) || charge != 0) {
		return;
	}
	charge_off = true;
	if (!read_regs(CHARGER, CHG_CNFG_00, &mode, 1)) {
		printf("akita battery: charge=0: CHG_CNFG_00 not read\n");
		return;
	}
	bool ok = write_reg(CHARGER, CHG_CNFG_00, (uint8_t)(mode & ~(CNFG_00_MODE | CNFG_00_WDTCLR)));
	(void)read_regs(CHARGER, CHG_CNFG_00, &now, 1);
	printf("akita battery: charge=0: the charger and its buck off for this boot (CHG_CNFG_00 %#x -> %#x, %s): the phone "
	    "runs from the battery with the cable in\n", mode, now, ok ? "written" : "NOT written");
}

/* what one look at the charger and the port finds (for the decisions below, and the lines said) */
struct charger_look {
	uint8_t int_ok, details0, details1, cnfg00, cnfg02, cnfg09, cnfg15;
	uint8_t cc;                     /* the port controller's CC_STATUS, when on a cable; 0 when not read */
	int chgin_ma, chgin_mv;
};

static bool
charger_read(struct charger_look *c)
{
	uint8_t ok3[3], cfg3[3], adc[4];

	bzero(c, sizeof(*c));
	if (!read_regs(CHARGER, CHG_INT_OK, ok3, 3) || !read_regs(CHARGER, CHG_CNFG_00, cfg3, 3) ||
	    !read_regs(CHARGER, CHG_CNFG_09, &c->cnfg09, 1) || !read_regs(CHARGER, CHG_CNFG_15, &c->cnfg15, 1)) {
		return false;
	}
	c->int_ok = ok3[0];
	c->details0 = ok3[1];
	c->details1 = ok3[2];
	c->cnfg00 = cfg3[0];
	c->cnfg02 = cfg3[2];
	if (read_regs(CHARGER, CHG_CHGIN_I_ADC, adc, 4)) {
		c->chgin_ma = (int)(((adc[0] | adc[1] << 8) * 166) / 1000);
		c->chgin_mv = (int)(((adc[2] | adc[3] << 8) * 625) / 1000);
	}
	if (c->int_ok & INT_OK_CHGIN) {
		(void)read_regs(TCPC, TCPC_CC_STATUS, &c->cc, 1);
	}
	return true;
}

/* what the source on the cable advertises on CC, in mA: 1500 or 3000; 0 for USB's default current or not known */
static int
cc_advertised_ma(const struct charger_look *c)
{
	unsigned level;

	if (!(c->cc & 0x10)) {
		return 0;                                       /* the phone not the sink */
	}
	level = (c->cc & 0x03) ? (c->cc & 0x03) : ((c->cc >> 2) & 0x03);
	return level == 3 ? 3000 : level == 2 ? 1500 : 0;
}

static bool charger_read_only;

/* the three things done to the charger (see the top of the file); each said when it is done */
static void
charger_tend(const struct charger_look *c)
{
	static bool said_watchdog;
	unsigned dtls = c->details1 & 0x0f, mode = c->cnfg00 & CNFG_00_MODE;

	if (charger_read_only || charge_off) {
		return;
	}
	if (c->cnfg15 & CNFG_15_WDTEN) {
		bool ok = write_reg(CHARGER, CHG_CNFG_00, (uint8_t)((c->cnfg00 & ~CNFG_00_WDTCLR) | CNFG_00_WDTCLR_CLEAR));

		if (!said_watchdog) {
			said_watchdog = true;
			printf("akita battery: the charger's watchdog is on (CHG_CNFG_15 %#x): cleared at every look from now "
			    "(%s)%s\n", c->cnfg15, ok ? "written" : "NOT written", dtls == DTLS_WATCHDOG ?
			    "; it had stopped the charging" : "");
		}
	}
	if ((c->int_ok & INT_OK_CHGIN) && dtls != DTLS_DONE && (mode == MODE_ALL_OFF || mode == MODE_BUCK_ON)) {
		uint8_t now = 0;
		bool ok = write_reg(CHARGER, CHG_CNFG_00, (uint8_t)((c->cnfg00 & ~(CNFG_00_MODE | CNFG_00_WDTCLR)) |
		    MODE_CHARGER_BUCK_ON));

		(void)read_regs(CHARGER, CHG_CNFG_00, &now, 1);
		printf("akita battery: a source on the cable and the charger's mode %u (%s): made 5, charger and buck on "
		    "(%s, CHG_CNFG_00 now %#x)\n", mode, mode == MODE_ALL_OFF ? "all off" : "buck only", ok ? "written" :
		    "NOT written", now);
	}
	if (c->int_ok & INT_OK_CHGIN) {
		int want = cc_advertised_ma(c), have = ilim_ma(c->cnfg09);

		if (want > have) {
			uint8_t now = 0, code = ilim_code(want);
			bool ok = write_reg(CHARGER, CHG_CNFG_09, (uint8_t)((c->cnfg09 & ~CNFG_09_ILIM) | code));

			(void)read_regs(CHARGER, CHG_CNFG_09, &now, 1);
			printf("akita battery: the source advertises %d mA on CC (CC_STATUS %#x); the input limit raised from "
			    "%d mA to %d (%s, CHG_CNFG_09 now %#x)\n", want, c->cc, have, ilim_ma(now), ok ? "written" :
			    "NOT written", now);
		}
	}
}

static bool
battery_read(struct hakios_battery_state *s, const struct charger_look *c)
{
	int32_t status, rep_cap, soc, temp, vcell, current, full, cycles, design;

	if (!gauge_word(FG_STATUS, &status, false) || !gauge_word(FG_REPCAP, &rep_cap, false) ||
	    !gauge_word(FG_REPSOC, &soc, false) || !gauge_word(FG_TEMP, &temp, true) ||
	    !gauge_word(FG_VCELL, &vcell, false) || !gauge_word(FG_CURRENT, &current, true) ||
	    !gauge_word(FG_FULLCAPNOM, &full, false) || !gauge_word(FG_CYCLES, &cycles, false) ||
	    !gauge_word(FG_DESIGNCAP, &design, false)) {
		return false;
	}
	bzero(s, sizeof(*s));
	s->size = sizeof(*s);
	s->percent_hundredths = (int32_t)(((int64_t)soc * 100 + 128) / 256);
	s->voltage_uv = (int32_t)(((int64_t)vcell * 78125) / 1000);
	s->current_ua = (int32_t)(((int64_t)current * 78125) / 100);
	s->temperature_hundredths = (int32_t)(((int64_t)temp * 100) / 256);
	s->present = !(status & 0x08);
	s->external = (c->int_ok & (INT_OK_CHGIN | INT_OK_WCIN)) != 0;
	if (!s->external) {
		s->status = 2;                                  /* POWER_SUPPLY_STATUS_DISCHARGING */
	} else {
		switch (c->details1 & 0x0f) {
		case 0: case 1: case 2: case 3:
			s->status = 1;                          /* charging */
			break;
		case DTLS_DONE:
			s->status = 4;                          /* full */
			break;
		default:
			s->status = 3;                          /* on a charger, not charging */
			break;
		}
	}
	s->charge_uah = rep_cap * 2500;
	s->full_uah = full * 2500;
	s->design_uah = design * 2500;
	s->cycles = (cycles + 2) / 4;
	/*
	 * What is on the cable: CC_STATUS says what the other end advertises. 1.5 or 3 A makes it a USB-C source; else a
	 * computer that configured the phone's USB is a computer's port (Android's "SDP"); else not known. 5 V either
	 * way: nothing here asks for Power Delivery.
	 */
	s->usb_type = 0;                                        /* Darwin's "USB, unknown" */
	if (c->int_ok & INT_OK_CHGIN) {
		int advertised = cc_advertised_ma(c);

		s->usb_voltage_uv = 5000000;
		s->usb_current_ua = (advertised ? advertised : 500) * 1000;
		if (advertised) {
			s->usb_type = 5;                        /* USB-C: kIOPSFamilyCodeUSBCTypeC */
		} else if (akita_usb_host_configured()) {
			s->usb_type = 1;                        /* SDP, a computer's port: kIOPSFamilyCodeUSBHost */
		}
	}
	return true;
}

/*
 * THE USB DATA SWITCH in the USB-C port controller (the MAX77759's TCPC, vendor registers; Google's tcpci_max77759.c,
 * enable_data_path_locked): at every attach the chip's BC1.2 charger detection takes D+/D- for itself, and Android
 * connects them to the USB PHY again afterwards -- USBSW_CTRL (0x93) = 0x09. After a replug nobody here did, and the
 * Pixel 8's host saw no device at all. The Pixel 9a has the same port controller; its eUSB repeater (a TUSB2E11 on
 * hsi2c9) is not this driver's.
 */
#define TCPC_BC_STATUS1         0x87            /* bits 1:0 the charger type found (0: none yet) */
#define TCPC_BC_CTRL1           0x8f            /* bit 0 BC1.2 detection on */
#define TCPC_USBSW_CTRL         0x93
#define USBSW_CONNECT           0x09

static void
usb_switch_say(const char *when)
{
	uint8_t sw = 0xff, bc = 0xff, st = 0xff;

	(void)read_regs(TCPC, TCPC_USBSW_CTRL, &sw, 1);
	(void)read_regs(TCPC, TCPC_BC_CTRL1, &bc, 1);
	(void)read_regs(TCPC, TCPC_BC_STATUS1, &st, 1);
	printf("akita battery: %s: USB data switch (TCPC 0x93) %#x, BC1.2 control %#x, status %#x\n", when, sw, bc, st);
}

/* after an attach: the charger detection's end awaited (3 s at most), then D+/D- connected to the USB PHY */
static void
usb_switch_connect(void)
{
	uint8_t st = 0, sw = 0;
	unsigned waited = 0;

	usb_switch_say("the cable is back");
	while (waited < 3000 && read_regs(TCPC, TCPC_BC_STATUS1, &st, 1) && (st & 3) == 0) {
		delay(100000);
		waited += 100;
	}
	bool ok = write_reg(TCPC, TCPC_USBSW_CTRL, USBSW_CONNECT);

	(void)read_regs(TCPC, TCPC_USBSW_CTRL, &sw, 1);
	printf("akita battery: charger detection ended after %u ms (type %u); the USB data switch connected (%s, now %#x); "
	    "USB started again\n", waited, st & 3, ok ? "written" : "NOT written", sw);
	akita_usb_reconnect();
}

static void
cable_check(bool external, bool was_external)
{
	static bool said;

	if (!said) {
		said = true;
		usb_switch_say("as the bootloader left it");
	}
	if (external && !was_external) {
		usb_switch_connect();
	} else if (!external && was_external) {
		printf("akita battery: the cable went\n");
	}
}

/* the charger's whole state, in a line: once at the start, and when it changes what it does */
static void
charger_say(const char *when, const struct charger_look *c)
{
	printf("akita battery: charger %s: CHG_INT_OK %#x (USB %s, coil %s), CHG_DTLS %#x, DETAILS_00 %#x, mode %u, "
	    "input limit %d mA (CNFG_09 %#x), charge current %d mA (CNFG_02 %#x), watchdog %s (CNFG_15 %#x), CHGIN %d mV "
	    "%d mA, CC_STATUS %#x\n", when, c->int_ok, (c->int_ok & INT_OK_CHGIN) ? "yes" : "no", (c->int_ok & INT_OK_WCIN) ?
	    "yes" : "no", c->details1 & 0x0f, c->details0, c->cnfg00 & CNFG_00_MODE, ilim_ma(c->cnfg09), c->cnfg09,
	    chgcc_ma(c->cnfg02), c->cnfg02, (c->cnfg15 & CNFG_15_WDTEN) ? "on" : "off", c->cnfg15, c->chgin_mv,
	    c->chgin_ma, c->cc);
}

static void
akita_battery_thread(__unused void *parameter, __unused wait_result_t result)
{
	struct hakios_battery_state s;
	struct charger_look c;
	uint32_t reads = 0, failed = 0;
	unsigned say = 0;                       /* boot-arg battery_say=N: a line every N reads (N x 5 s), for power tests */
	bool was_external = true;
	int last_dtls = -1, last_mode = -1;
	int32_t name = 0;

	PE_parse_boot_argn("battery_say", &say, sizeof(say));
	if (gauge_word(FG_DEVNAME, &name, false)) {
		printf("akita battery: the gauge answers (DevName %#x)\n", name);
	}
	for (unsigned tick = 0;; tick++) {
		bool have_charger = charger_read(&c);

		if (have_charger) {
			static unsigned changes;

			if (last_dtls < 0) {
				charger_say("as the bootloader left it", &c);
				charge_off_for_tests();
			}
			charger_tend(&c);
			/* (said the first 20 times, then at most every five minutes: a weak source could flip it every look) */
			if (last_dtls >= 0 && ((c.details1 & 0x0f) != last_dtls || (c.cnfg00 & CNFG_00_MODE) != last_mode) &&
			    (changes++ < 20 || tick % 60 == 0)) {
				charger_say("changed", &c);
			}
			last_dtls = c.details1 & 0x0f;
			last_mode = c.cnfg00 & CNFG_00_MODE;
		}
		if (have_charger && battery_read(&s, &c)) {
			reads++;
			hakios_battery_report(&s);
			cable_check(s.external, was_external);
			was_external = s.external;
			if (say != 0 && tick % say == 0) {
				int32_t avg = 0;

				(void)gauge_word(FG_AVGCURRENT, &avg, true);
				printf("akita battery say: %d mA (mean %d mA), %d mV, charge %d uAh, CHGIN %d mV %d mA, %s\n",
				    s.current_ua / 1000, (int)(((int64_t)avg * 78125) / 100000), s.voltage_uv / 1000, s.charge_uah,
				    c.chgin_mv, c.chgin_ma, s.external ? "on a charger" : "not on a charger");
			}
			if (tick % 60 == 0) {           /* every five minutes, and the first */
				printf("akita battery: %d.%02d%%, %d mV, %d mA, %d.%d C, %s (CHG_DTLS %d, mode %d, input limit %d mA, "
				    "CHGIN %d mA), %d of %d mAh, %d cycles (%u reads, %u failed)\n", s.percent_hundredths / 100,
				    s.percent_hundredths % 100, s.voltage_uv / 1000, s.current_ua / 1000,
				    s.temperature_hundredths / 100, (s.temperature_hundredths % 100) / 10,
				    s.external ? (s.status == 1 ? "charging" : s.status == 4 ? "full" :
				    "on a charger, not charging") : "not on a charger", c.details1 & 0x0f, c.cnfg00 & CNFG_00_MODE,
				    ilim_ma(c.cnfg09), c.chgin_ma, s.charge_uah / 1000, s.full_uah / 1000, s.cycles, reads, failed);
			}
		} else {
			failed++;
		}
		charge_limit_apply();
		delay_for_interval(5000, NSEC_PER_MSEC);
	}
}

static void
akita_battery_start(__unused thread_call_param_t p0, __unused thread_call_param_t p1)
{
	thread_t thread;
	uint32_t charger = 1;

	if (PE_parse_boot_argn("charger", &charger, sizeof(charger)) && charger == 0) {
		charger_read_only = true;
		printf("akita battery: charger=0: the charger only read\n");
	}
	if (!bus_setup()) {
		return;
	}
	if (kernel_thread_start(akita_battery_thread, NULL, &thread) == KERN_SUCCESS) {
		thread_deallocate(thread);
	} else {
		printf("akita battery: no thread\n");
	}
}

__startup_func
static void
akita_battery_init(void)
{
	uint32_t enabled = 0;
	uint64_t deadline;
	static thread_call_t start;

	if (!PE_parse_boot_argn("fuelgauge", &enabled, sizeof(enabled)) || !enabled) {
		return;
	}
	i2c = ml_io_map(HSI2C_PHYS, 0x1000);
	if (!i2c) {
		printf("akita battery: could not map the I2C controller; off\n");
		return;
	}
	/* a thread of its own once the kernel is up (IOKit for the power source): started from a thread call, 5 s from now */
	start = thread_call_allocate(akita_battery_start, NULL);
	clock_interval_to_deadline(5, NSEC_PER_SEC, &deadline);
	thread_call_enter_delayed(start, deadline);
}
STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, akita_battery_init);
