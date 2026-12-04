#pragma once
/* SPDX-License-Identifier: MIT
 * Capstan: lets the upstream msun sources build against glibc headers. */
#include_next <sys/cdefs.h>
#ifndef __FBSDID
#define __FBSDID(x)
#endif
#undef __CONCAT
#define __CONCAT1(x,y) x ## y
#define __CONCAT(x,y) __CONCAT1(x,y)
