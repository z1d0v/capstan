/* SPDX-License-Identifier: MIT
 * Test helper: the DSEE track rules (dsee_gate.c). One case per input line:
 *   RATE SOURCE_RATE SOURCE_BITS CHANNELS DSD SUFFIX BITRATE MULT     (SUFFIX "-" = none)
 * prints: REASON CODEC BITRATE OUT_RATE */
#include "dsee/dsee_gate.h"
#include <stdio.h>
#include <string.h>

int main(void)
{
	unsigned rate, sr, ch, mult;
	int bits, dsd, br;
	char suffix[64];
	while (scanf("%u %u %d %u %d %63s %d %u", &rate, &sr, &bits, &ch, &dsd, suffix, &br, &mult) == 8) {
		dsee_track_info t = {rate, sr, bits, ch, dsd, strcmp(suffix, "-") ? suffix : "", br};
		dsee_params p = {0, 0, 0, 0};
		dsee_gate_result r = dsee_gate(&t, mult, &p);
		printf("%s %d %d %d\n", dsee_gate_reason(r), p.codec, p.bitrate_kbps, p.out_rate);
	}
	return 0;
}
