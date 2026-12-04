/* SPDX-License-Identifier: MIT
 * vendorlib: a minimal loader for an aarch64 Android shared library (see vendorlib.h). */
#define _GNU_SOURCE
#include "vendorlib.h"
#include "bnc_math.h"
#include <elf.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

/* Relocation formats used by Android's linker (packed RELA "APS2" and RELR) */
#define VL_DT_ANDROID_RELA   0x60000011
#define VL_DT_ANDROID_RELASZ 0x60000012
#define VL_DT_ANDROID_RELR   0x6fffe000
#define VL_DT_ANDROID_RELRSZ 0x6fffe001
#define VL_DT_RELR   36
#define VL_DT_RELRSZ 35

struct vendorlib {
	uint8_t *base;
	size_t size;
	const Elf64_Sym *dynsym;
	size_t nsym;
	const char *dynstr;
	size_t strsz;
	int nstub;
};

uint64_t vendorlib_saved_tp;

/* ---- the imports we provide ---- */

static void restore_tp(void)
{
	if (vendorlib_saved_tp)
		vendorlib_tp_set(vendorlib_saved_tp);
}

static void vl_stub(void)
{
	restore_tp();
	fputs("vendorlib: the library called a function that is not provided\n", stderr);
	abort();
}

static void vl_stack_chk_fail(void)
{
	restore_tp();
	fputs("vendorlib: stack check failed in the library\n", stderr);
	abort();
}

static void vl_abort(void)
{
	restore_tp();
	fputs("vendorlib: the library aborted\n", stderr);
	abort();
}

static int vl_log_print(int prio, const char *tag, const char *fmt, ...)
{
	(void)prio; (void)tag; (void)fmt;
	return 0;
}

/* glibc's own functions may set errno, which lives in glibc's thread-local storage: call them with the
   caller's thread pointer back in place */
#define VL_GLIBC(ret, name, params, args)                       \
	static ret vl_##name params                             \
	{                                                       \
		uint64_t tp = vendorlib_tp_get();               \
		vendorlib_tp_set(vendorlib_saved_tp);           \
		ret r = name args;                              \
		vendorlib_tp_set(tp);                           \
		return r;                                       \
	}
VL_GLIBC(double, pow, (double x, double y), (x, y))
VL_GLIBC(double, tan, (double x), (x))
VL_GLIBC(float, tanf, (float x), (x))
VL_GLIBC(double, ldexp, (double x, int e), (x, e))

static void vl_cxa_finalize(void *d) { (void)d; }
static int vl_isnanf(float x) { return isnan(x); }
static uint64_t vl_dummy_file[64];

struct vl_import { const char *name; void *addr; };
static const struct vl_import vl_imports[] = {
	{"memcpy", (void *)memcpy}, {"memmove", (void *)memmove}, {"memset", (void *)memset},
	{"memcmp", (void *)memcmp}, {"strlen", (void *)strlen},
	/* bionic-compatible math: the same results as the library's own platform, bit for bit */
	{"powf", (void *)bnc_powf}, {"expf", (void *)bnc_expf}, {"exp2f", (void *)bnc_exp2f},
	{"log10f", (void *)bnc_log10f}, {"log10", (void *)bnc_log10}, {"cos", (void *)bnc_cos},
	{"sin", (void *)bnc_sin}, {"sincos", (void *)bnc_sincos},
	/* imported but not used by the functions we call: glibc's versions rather than a stub */
	{"pow", (void *)vl_pow}, {"tan", (void *)vl_tan}, {"tanf", (void *)vl_tanf}, {"ldexp", (void *)vl_ldexp},
	{"isnanf", (void *)vl_isnanf},
	{"__stack_chk_fail", (void *)vl_stack_chk_fail}, {"__android_log_print", (void *)vl_log_print},
	{"abort", (void *)vl_abort}, {"__cxa_finalize", (void *)vl_cxa_finalize},
	{"stderr", (void *)vl_dummy_file}, {"stdout", (void *)vl_dummy_file},
};

static void *resolve(vendorlib *l, const char *name)
{
	for (size_t i = 0; i < sizeof vl_imports / sizeof *vl_imports; i++)
		if (!strcmp(vl_imports[i].name, name))
			return vl_imports[i].addr;
	l->nstub++;
	return (void *)vl_stub;
}

/* ---- relocations ---- */

static int in_image(const vendorlib *l, uint64_t off, uint64_t len)
{
	return off <= l->size && len <= l->size - off;
}

static int apply(vendorlib *l, uint64_t off, uint64_t info, int64_t addend)
{
	uint32_t type = ELF64_R_TYPE(info), si = ELF64_R_SYM(info);
	uint64_t S = 0;
	if (!in_image(l, off, 8))
		return -1;
	uint8_t *where = l->base + off;
	if (si) {
		if (si >= l->nsym || l->dynsym[si].st_name >= l->strsz)
			return -1;
		const Elf64_Sym *s = &l->dynsym[si];
		if (s->st_shndx != SHN_UNDEF)
			S = (uint64_t)(uintptr_t)(l->base + s->st_value);
		else
			S = (uint64_t)(uintptr_t)resolve(l, l->dynstr + s->st_name);
	}
	uint64_t v;
	switch (type) {
	case R_AARCH64_NONE:
		return 0;
	case R_AARCH64_RELATIVE:
		v = (uint64_t)(uintptr_t)l->base + (uint64_t)addend;
		break;
	case R_AARCH64_GLOB_DAT:
	case R_AARCH64_JUMP_SLOT:
		v = S;
		break;
	case R_AARCH64_ABS64:
		v = S + (uint64_t)addend;
		break;
	default:
		return -1;
	}
	memcpy(where, &v, 8);
	return 0;
}

static int sleb(const uint8_t **p, const uint8_t *end, int64_t *out)
{
	uint64_t v = 0;
	int sh = 0;
	uint8_t b;
	do {
		if (*p >= end || sh > 63)
			return -1;
		b = *(*p)++;
		v |= (uint64_t)(b & 0x7f) << sh;
		sh += 7;
	} while (b & 0x80);
	if (sh < 64 && (b & 0x40))
		v |= ~(uint64_t)0 << sh;
	*out = (int64_t)v;
	return 0;
}

static int do_aps2(vendorlib *l, const uint8_t *p, size_t sz)
{
	const uint8_t *end = p + sz;
	if (sz < 4 || memcmp(p, "APS2", 4))
		return -1;
	p += 4;
	int64_t n, off, info = 0, addend = 0;
	if (sleb(&p, end, &n) || sleb(&p, end, &off))
		return -1;
	while (n > 0) {
		int64_t gsz, fl, gdelta = 0, t;
		if (sleb(&p, end, &gsz) || sleb(&p, end, &fl) || gsz <= 0)
			return -1;
		if ((fl & 2) && sleb(&p, end, &gdelta))
			return -1;
		if ((fl & 1) && sleb(&p, end, &info))
			return -1;
		if ((fl & 8) && (fl & 4)) {
			if (sleb(&p, end, &t))
				return -1;
			addend += t;
		} else if (!(fl & 8)) {
			addend = 0;
		}
		for (int64_t i = 0; i < gsz; i++) {
			if (fl & 2) {
				off += gdelta;
			} else {
				if (sleb(&p, end, &t))
					return -1;
				off += t;
			}
			if (!(fl & 1) && sleb(&p, end, &info))
				return -1;
			if ((fl & 8) && !(fl & 4)) {
				if (sleb(&p, end, &t))
					return -1;
				addend += t;
			}
			if (apply(l, (uint64_t)off, (uint64_t)info, addend))
				return -1;
		}
		n -= gsz;
	}
	return 0;
}

static int add_base(vendorlib *l, uint64_t off)
{
	uint64_t v;
	if (!in_image(l, off, 8))
		return -1;
	memcpy(&v, l->base + off, 8);
	v += (uint64_t)(uintptr_t)l->base;
	memcpy(l->base + off, &v, 8);
	return 0;
}

static int do_relr(vendorlib *l, const uint8_t *r, size_t sz)
{
	uint64_t where = 0;
	for (size_t i = 0; i + 8 <= sz; i += 8) {
		uint64_t e;
		memcpy(&e, r + i, 8);
		if (!(e & 1)) {
			if (add_base(l, e))
				return -1;
			where = e + 8;
		} else {
			for (int b = 0; (e >>= 1); b++)
				if ((e & 1) && add_base(l, where + 8 * (uint64_t)b))
					return -1;
			where += 63 * 8;
		}
	}
	return 0;
}

static int do_rela(vendorlib *l, uint64_t off, uint64_t sz)
{
	if (!in_image(l, off, sz))
		return -1;
	for (uint64_t o = 0; o + sizeof(Elf64_Rela) <= sz; o += sizeof(Elf64_Rela)) {
		Elf64_Rela r;
		memcpy(&r, l->base + off + o, sizeof r);
		if (apply(l, r.r_offset, r.r_info, r.r_addend))
			return -1;
	}
	return 0;
}

/* ---- loading ---- */

vendorlib *vendorlib_open(const void *buf, size_t len, char *err, size_t errlen)
{
#define FAIL(...) do { snprintf(err, errlen, __VA_ARGS__); goto fail; } while (0)
	const uint8_t *f = buf;
	vendorlib *l = calloc(1, sizeof *l);
	if (!l) {
		snprintf(err, errlen, "out of memory");
		return NULL;
	}
	l->base = MAP_FAILED;
	if (len < sizeof(Elf64_Ehdr))
		FAIL("not an ELF file");
	const Elf64_Ehdr *eh = (const Elf64_Ehdr *)f;
	if (memcmp(eh->e_ident, ELFMAG, SELFMAG) || eh->e_ident[EI_CLASS] != ELFCLASS64 || eh->e_machine != EM_AARCH64
	    || eh->e_type != ET_DYN)
		FAIL("not an aarch64 shared library");
	if (eh->e_phoff > len || (uint64_t)eh->e_phnum * sizeof(Elf64_Phdr) > len - eh->e_phoff
	    || eh->e_shoff > len || (uint64_t)eh->e_shnum * sizeof(Elf64_Shdr) > len - eh->e_shoff)
		FAIL("truncated ELF headers");
	const Elf64_Phdr *ph = (const Elf64_Phdr *)(f + eh->e_phoff), *dyn = NULL;
	uint64_t top = 0;
	for (int i = 0; i < eh->e_phnum; i++) {
		if (ph[i].p_type == PT_LOAD) {
			if (ph[i].p_offset > len || ph[i].p_filesz > len - ph[i].p_offset || ph[i].p_filesz > ph[i].p_memsz
			    || ph[i].p_vaddr > (1ull << 32) || ph[i].p_memsz > (1ull << 32))
				FAIL("bad program header");
			if (ph[i].p_vaddr + ph[i].p_memsz > top)
				top = ph[i].p_vaddr + ph[i].p_memsz;
		}
		if (ph[i].p_type == PT_DYNAMIC)
			dyn = &ph[i];
	}
	if (!top || !dyn)
		FAIL("no loadable segments or no dynamic section");
	l->size = (top + 0xffff) & ~(uint64_t)0xffff;
	l->base = mmap(NULL, l->size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (l->base == MAP_FAILED)
		FAIL("mmap");
	for (int i = 0; i < eh->e_phnum; i++)
		if (ph[i].p_type == PT_LOAD)
			memcpy(l->base + ph[i].p_vaddr, f + ph[i].p_offset, ph[i].p_filesz);
	const Elf64_Shdr *sh = (const Elf64_Shdr *)(f + eh->e_shoff);
	for (int i = 0; i < eh->e_shnum; i++)
		if (sh[i].sh_type == SHT_DYNSYM && sh[i].sh_entsize == sizeof(Elf64_Sym))
			l->nsym = sh[i].sh_size / sizeof(Elf64_Sym);
	if (!in_image(l, dyn->p_vaddr, dyn->p_memsz))
		FAIL("bad dynamic section");
	uint64_t rela = 0, relasz = 0, arela = 0, arelasz = 0, relr = 0, relrsz = 0, jmprel = 0, pltsz = 0;
	uint64_t symtab = 0, strtab = 0;
	for (uint64_t o = 0; o + sizeof(Elf64_Dyn) <= dyn->p_memsz; o += sizeof(Elf64_Dyn)) {
		Elf64_Dyn d;
		memcpy(&d, l->base + dyn->p_vaddr + o, sizeof d);
		if (d.d_tag == DT_NULL)
			break;
		switch (d.d_tag) {
		case DT_SYMTAB: symtab = d.d_un.d_ptr; break;
		case DT_STRTAB: strtab = d.d_un.d_ptr; break;
		case DT_STRSZ: l->strsz = d.d_un.d_val; break;
		case DT_RELA: rela = d.d_un.d_ptr; break;
		case DT_RELASZ: relasz = d.d_un.d_val; break;
		case VL_DT_ANDROID_RELA: arela = d.d_un.d_ptr; break;
		case VL_DT_ANDROID_RELASZ: arelasz = d.d_un.d_val; break;
		case VL_DT_RELR: case VL_DT_ANDROID_RELR: relr = d.d_un.d_ptr; break;
		case VL_DT_RELRSZ: case VL_DT_ANDROID_RELRSZ: relrsz = d.d_un.d_val; break;
		case DT_JMPREL: jmprel = d.d_un.d_ptr; break;
		case DT_PLTRELSZ: pltsz = d.d_un.d_val; break;
		}
	}
	if (!symtab || !strtab || !l->nsym || !in_image(l, symtab, l->nsym * sizeof(Elf64_Sym))
	    || !in_image(l, strtab, l->strsz))
		FAIL("no dynamic symbols");
	l->dynsym = (const Elf64_Sym *)(l->base + symtab);
	l->dynstr = (const char *)(l->base + strtab);
	if (relr && (!in_image(l, relr, relrsz) || do_relr(l, l->base + relr, relrsz)))
		FAIL("bad RELR relocations");
	if (arela && (!in_image(l, arela, arelasz) || do_aps2(l, l->base + arela, arelasz)))
		FAIL("bad packed relocations");
	if (rela && do_rela(l, rela, relasz))
		FAIL("bad RELA relocations");
	if (jmprel && do_rela(l, jmprel, pltsz))
		FAIL("bad PLT relocations");
	long pg = sysconf(_SC_PAGESIZE);
	uint64_t pm = (uint64_t)(pg > 0 ? pg : 4096) - 1;
	for (int i = 0; i < eh->e_phnum; i++)
		if (ph[i].p_type == PT_LOAD && (ph[i].p_flags & PF_X)) {
			uint64_t a = ph[i].p_vaddr & ~pm, e = (ph[i].p_vaddr + ph[i].p_memsz + pm) & ~pm;
			if (mprotect(l->base + a, e - a, PROT_READ | PROT_EXEC))
				FAIL("mprotect");
			__builtin___clear_cache((char *)l->base + a, (char *)l->base + e);
		}
	return l;
fail:
	if (l->base != MAP_FAILED)
		munmap(l->base, l->size);
	free(l);
	return NULL;
#undef FAIL
}

void *vendorlib_sym(const vendorlib *l, const char *name)
{
	for (size_t i = 1; i < l->nsym; i++) {
		const Elf64_Sym *s = &l->dynsym[i];
		if (s->st_shndx != SHN_UNDEF && s->st_name < l->strsz && ELF64_ST_TYPE(s->st_info) == STT_FUNC
		    && !strcmp(l->dynstr + s->st_name, name) && in_image(l, s->st_value, 4))
			return l->base + s->st_value;
	}
	return NULL;
}

int vendorlib_stub_count(const vendorlib *l) { return l->nstub; }

void vendorlib_close(vendorlib *l)
{
	if (l) {
		munmap(l->base, l->size);
		free(l);
	}
}

void vendorlib_tls_init(vendorlib_tls *t)
{
	uint64_t g = 0;
	memset(t, 0, sizeof *t);
	FILE *r = fopen("/dev/urandom", "rb");
	if (!r || fread(&g, sizeof g, 1, r) != 1)
		g = 0x2f8e5d1c4b3a6978ull ^ (uint64_t)(uintptr_t)t;
	if (r)
		fclose(r);
	t->slot[5] = g & ~(uint64_t)0xff;  /* stack guard; low byte zero like glibc's */
}
