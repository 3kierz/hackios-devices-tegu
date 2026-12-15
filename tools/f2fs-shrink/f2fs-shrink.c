/*
 * f2fs-shrink: make a mounted f2fs smaller, online, with the kernel's own F2FS_IOC_RESIZE_FS (Linux 5.8+; the Pixel 9a's
 * 6.1 has it). The kernel moves the data out of the tail first (a pass without freezing the filesystem), then freezes it
 * briefly to commit the new size; it refuses and changes nothing when it cannot (ENOSPC: not enough free sections; EAGAIN:
 * something it may not move, such as a pinned file). The size is in filesystem blocks and must be a whole number of
 * sections. Static, no C library: built by build.sh with clang for aarch64 Linux.
 *
 *   f2fs-shrink /data BLOCKS
 */
typedef unsigned long u64;
#define F2FS_IOC_RESIZE_FS 0x4008f510UL         /* _IOW(0xf5, 16, __u64) */
#define AT_FDCWD (-100L)

static long sys(long n, long a, long b, long c, long d)
{
	register long x8 __asm__("x8") = n, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c,
	    x3 __asm__("x3") = d;
	__asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3) : "memory");
	return x0;
}
static unsigned long len(const char *s) { unsigned long n = 0; while (s[n]) n++; return n; }
static void out(const char *s) { sys(64, 2, (long)s, len(s), 0); }
static void num(long v)
{
	char b[24]; int i = 23; int neg = v < 0; unsigned long u = neg ? -v : v;
	b[i] = 0; do { b[--i] = '0' + u % 10; u /= 10; } while (u); if (neg) b[--i] = '-'; out(b + i);
}
static __attribute__((noreturn)) void quit(long code) { sys(93, code, 0, 0, 0); for (;;) ; }

void __attribute__((noreturn)) start_c(long *sp)
{
	long argc = sp[0]; char **argv = (char **)(sp + 1);
	u64 blocks = 0; long fd, r;
	const char *p;

	if (argc != 3) { out("usage: f2fs-shrink MOUNTPOINT BLOCKS\n"); quit(2); }
	for (p = argv[2]; *p; p++) {
		if (*p < '0' || *p > '9') { out("f2fs-shrink: BLOCKS must be a number\n"); quit(2); }
		blocks = blocks * 10 + (*p - '0');
	}
	fd = sys(56, AT_FDCWD, (long)argv[1], 0 /* O_RDONLY */, 0);
	if (fd < 0) { out("f2fs-shrink: open failed, errno "); num(-fd); out("\n"); quit(1); }
	out("f2fs-shrink: asking for "); num(blocks); out(" blocks\n");
	r = sys(29, fd, F2FS_IOC_RESIZE_FS, (long)&blocks, 0);
	if (r < 0) { out("f2fs-shrink: refused, errno "); num(-r); out(" (nothing committed)\n"); quit(1); }
	out("f2fs-shrink: done\n");
	quit(0);
}
__asm__(".globl _start\n_start:\n mov x0, sp\n b start_c\n");
