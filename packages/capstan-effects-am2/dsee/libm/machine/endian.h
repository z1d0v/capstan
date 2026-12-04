#pragma once
/* SPDX-License-Identifier: MIT
 * Capstan: lets the upstream msun sources build against glibc headers. */
#include <endian.h>
#define _LITTLE_ENDIAN __LITTLE_ENDIAN
#define _BIG_ENDIAN __BIG_ENDIAN
#define _BYTE_ORDER __BYTE_ORDER
