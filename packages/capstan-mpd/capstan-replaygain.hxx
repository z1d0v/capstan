// SPDX-License-Identifier: GPL-2.0-or-later
// Capstan: ReplayGain from a ".capstan-replaygain" sidecar file, for MPD's decoder thread.
// Copied into mpd's src/decoder/ by the capstan-mpd PKGBUILD; host-tested by tests/test_capstan_replaygain.cxx.
//
// Format (UTF-8, written atomically by the library tools):
//   #capstan-rg 1
//   filename<TAB>track_gain_db<TAB>track_peak<TAB>album_gain_db<TAB>album_peak
// filename is the basename, matched byte for byte. Gains have 2 decimals, peaks 6 (linear); the decimal point
// is always '.', parsed locale-independently; a leading '+' is accepted. An empty field is unset. A file whose first line isn't exactly
// the header is ignored; a line without exactly 5 tab-separated fields, or with a malformed number, is ignored.
#pragma once

#include <charconv>
#include <istream>
#include <string>
#include <string_view>
#include <system_error>

namespace capstan_rg {

struct Gains {
	// gain <= -100 means unset, as in MPD's ReplayGainTuple
	float track_gain = -200, track_peak = 0, album_gain = -200, album_peak = 0;

	bool IsDefined() const noexcept { return track_gain > -100 || album_gain > -100; }
};

inline bool
ParseField(std::string_view s, float &value) noexcept
{
	if (s.empty())
		return true;
	if (s.front() == '+')
		s.remove_prefix(1);  // from_chars has no leading '+'
	float v;
	const auto [ptr, ec] = std::from_chars(s.data(), s.data() + s.size(), v, std::chars_format::fixed);
	if (ec != std::errc{} || ptr != s.data() + s.size())
		return false;
	value = v;
	return true;
}

enum class Result { NO_FILE_OR_HEADER, NOT_FOUND, FOUND };

// Look up `base` in the sidecar stream. On FOUND, `out` holds the row (possibly with every field unset).
inline Result
Find(std::istream &in, std::string_view base, Gains &out)
{
	std::string line;
	if (!std::getline(in, line) || line != "#capstan-rg 1")
		return Result::NO_FILE_OR_HEADER;

	while (std::getline(in, line)) {
		std::string_view f[5];
		std::size_t n = 0, start = 0;
		bool too_many = false;
		for (;;) {
			const std::size_t tab = line.find('\t', start);
			if (n == 5) {
				too_many = true;
				break;
			}
			f[n++] = std::string_view(line).substr(start, tab == std::string::npos ? std::string::npos : tab - start);
			if (tab == std::string::npos)
				break;
			start = tab + 1;
		}
		if (too_many || n != 5 || f[0] != base)
			continue;

		Gains g;
		if (!ParseField(f[1], g.track_gain) || !ParseField(f[2], g.track_peak) ||
		    !ParseField(f[3], g.album_gain) || !ParseField(f[4], g.album_peak))
			continue;
		out = g;
		return Result::FOUND;
	}
	return Result::NOT_FOUND;
}

} // namespace capstan_rg
