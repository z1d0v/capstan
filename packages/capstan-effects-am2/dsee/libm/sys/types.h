#pragma once
/* SPDX-License-Identifier: MIT
 * Capstan: lets the upstream msun sources build against glibc headers. */
#include <stdint.h>
#include_next <sys/types.h>
typedef double __double_t;
typedef float __float_t;
