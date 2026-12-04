/* SPDX-License-Identifier: MIT
 * Small SHA-256 (FIPS 180-4) for checking the vendor files. */
#ifndef CAPSTAN_SHA256_H
#define CAPSTAN_SHA256_H
#include <stddef.h>
#include <stdint.h>
/* hex: 65 bytes (64 lower-case hex digits and a NUL) */
void capstan_sha256_hex(const void *data, size_t len, char hex[65]);
#endif
