// SPDX-License-Identifier: GPL-2.0-or-later
// Host test for capstan-replaygain.hxx (synthetic rows only). Run by ci/test.sh.
#include "../capstan-replaygain.hxx"

#include <clocale>
#include <cstdio>
#include <cstdlib>
#include <sstream>

static int failures = 0;
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); ++failures; } } while (0)

static capstan_rg::Result find(const char *text, const char *base, capstan_rg::Gains &g)
{
	std::istringstream in(text);
	return capstan_rg::Find(in, base, g);
}

int main()
{
	using capstan_rg::Result;
	// A locale with a decimal comma must not change parsing (from_chars ignores the locale).
	std::setlocale(LC_ALL, "de_DE.UTF-8");

	const char *good =
		"#capstan-rg 1\n"
		"01 Intro.flac\t-6.50\t0.988212\t-7.25\t0.999969\n"
		"02 Só.flac\t-3.10\t0.500000\t\t\n"
		"03 three fields.flac\t-1.00\t0.5\n"
		"04 comma.flac\t-6,50\t0,988212\t\t\n"
		"05 extra.flac\t-1.00\t0.5\t-1.00\t0.5\textra\n"
		"06 empty.flac\t\t\t\t\n"
		"07 four.flac\t-2.00\t0.5\t-2.00\n"
		"08 plus.flac\t+1.25\t0.400000\t\t\n"
		"08 plus.flac\t-3.00\t0.400000\t\t\n";  // duplicate: the first line wins
	capstan_rg::Gains g;

	CHECK(find(good, "01 Intro.flac", g) == Result::FOUND);
	CHECK(g.track_gain == -6.5f && g.track_peak > 0.98821f && g.track_peak < 0.98822f);
	CHECK(g.album_gain == -7.25f && g.IsDefined());

	CHECK(find(good, "02 Só.flac", g) == Result::FOUND);          // raw UTF-8, byte-exact
	CHECK(g.track_gain == -3.1f && g.album_gain <= -100 && g.IsDefined());
	CHECK(find(good, "02 so.flac", g) == Result::NOT_FOUND);
	CHECK(find(good, "Intro.flac", g) == Result::NOT_FOUND);      // basename must match whole

	CHECK(find(good, "03 three fields.flac", g) == Result::NOT_FOUND);
	CHECK(find(good, "07 four.flac", g) == Result::NOT_FOUND);    // 4 fields: ignored
	CHECK(find(good, "04 comma.flac", g) == Result::NOT_FOUND);   // decimal comma: ignored
	CHECK(find(good, "05 extra.flac", g) == Result::NOT_FOUND);   // 6 fields: ignored

	CHECK(find(good, "08 plus.flac", g) == Result::FOUND && g.track_gain == 1.25f);

	CHECK(find(good, "06 empty.flac", g) == Result::FOUND);
	CHECK(!g.IsDefined());

	CHECK(find("#capstan-rg 2\n01 Intro.flac\t-6.50\t0.9\t\t\n", "01 Intro.flac", g) == Result::NO_FILE_OR_HEADER);
	CHECK(find("#capstan-rg 1 \n01 Intro.flac\t-6.50\t0.9\t\t\n", "01 Intro.flac", g) == Result::NO_FILE_OR_HEADER);
	CHECK(find("01 Intro.flac\t-6.50\t0.9\t\t\n", "01 Intro.flac", g) == Result::NO_FILE_OR_HEADER);
	CHECK(find("", "x", g) == Result::NO_FILE_OR_HEADER);
	CHECK(find("#capstan-rg 1\nx\tabc\t\t\t\n", "x", g) == Result::NOT_FOUND);

	if (failures) return 1;
	std::puts("capstan-replaygain: all checks passed");
	return 0;
}
