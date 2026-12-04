/* SPDX-License-Identifier: MIT
 * vendorlib: map an aarch64 Android (bionic) shared library that the user supplied, from a buffer, into this
 * glibc process, and call its plain C functions.
 *
 * Only a fixed list of libc/libm imports is bound (memcpy and friends, a bionic-compatible libm, a few no-op
 * stubs). Every other import is bound to a function that aborts, so code that would need the Android runtime
 * can never run by accident. The library's constructors are never run. Text is mapped read+execute and
 * everything else read+write, never both.
 *
 * Calls into the library must go through VENDORLIB_CALL (see below): bionic code reads its stack guard from
 * a thread-pointer slot that glibc uses for something else, so the thread pointer is pointed at a small block
 * of our own for the duration of the call.
 */
#ifndef CAPSTAN_VENDORLIB_H
#define CAPSTAN_VENDORLIB_H
#include <stddef.h>
#include <stdint.h>

typedef struct vendorlib vendorlib;

/* Map the ELF image in buf (len bytes; the buffer may be freed afterwards). NULL on error, with a message in err. */
vendorlib *vendorlib_open(const void *buf, size_t len, char *err, size_t errlen);
void *vendorlib_sym(const vendorlib *l, const char *name);
void vendorlib_close(vendorlib *l);
/* How many imports were bound to the aborting stub (informational). */
int vendorlib_stub_count(const vendorlib *l);

/* Thread-pointer block for calls into bionic code: bionic keeps its stack guard in TLS slot 5. */
typedef struct vendorlib_tls {
	uint64_t slot[16];
} __attribute__((aligned(64))) vendorlib_tls;

void vendorlib_tls_init(vendorlib_tls *t);

static inline uint64_t vendorlib_tp_get(void)
{
	uint64_t v;
	__asm__ volatile("mrs %0, tpidr_el0" : "=r"(v));
	return v;
}

static inline void vendorlib_tp_set(uint64_t v)
{
	__asm__ volatile("msr tpidr_el0, %0" : : "r"(v) : "memory");
}

/* The thread pointer of the caller while a vendor call is running (for the stubs that must print or abort). */
extern uint64_t vendorlib_saved_tp;

/* rc = VENDORLIB_CALL(tls, fn(args...)): run one call into the library with tls as the thread pointer.
 * Nothing between the two thread-pointer writes may touch glibc thread-local state. */
#define VENDORLIB_CALL(tls, call) __extension__({                       \
	uint64_t vl_tp_ = vendorlib_tp_get();                            \
	vendorlib_saved_tp = vl_tp_;                                     \
	vendorlib_tp_set((uint64_t)(uintptr_t)(tls));                    \
	__typeof__(call) vl_rc_ = (call);                                \
	vendorlib_tp_set(vl_tp_);                                        \
	vl_rc_;                                                          \
})

#endif
