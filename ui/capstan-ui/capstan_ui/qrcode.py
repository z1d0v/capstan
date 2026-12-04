"""Minimal pure-Python ISO 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1–6).

Zero external dependencies: returns a square list[list[bool]] module matrix
(True = dark, False = light) and paints crisp Cairo rectangles with a standard
4-module quiet zone on a white card. Used by Settings for TIDAL device-code
sign-in so users can scan the verification URL directly with a phone camera.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Sequence

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D).
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]

# ISO 18004 Table 9 for ECC Level M, Versions 1..6:
# (version, size, data_codewords, ec_per_block, num_blocks, align_centers)
_VERSIONS: tuple[tuple[int, int, int, int, int, tuple[int, ...]], ...] = (
    (1, 21, 16, 10, 1, ()),
    (2, 25, 28, 16, 1, (6, 18)),
    (3, 29, 44, 26, 1, (6, 22)),
    (4, 33, 64, 18, 2, (6, 26)),
    (5, 37, 86, 24, 2, (6, 30)),
    (6, 41, 108, 16, 4, (6, 34)),
)


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: Sequence[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for j in range(ec_len):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _format_bits(mask: int) -> int:
    # ECC Level M = 0b00; 5-bit payload = (0b00 << 3) | mask.
    data = mask & 7
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(grid: list[list[bool]]) -> int:
    n = len(grid)
    score = 0
    # N1: runs of 5+ same-color modules
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # N2: 2x2 same-color blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # N3: finder-like 1:1:3:1:1 patterns with 4-module light quiet on either side
    p1 = [True, False, True, True, True, False, True, False, False, False, False]
    p2 = list(reversed(p1))
    for r in range(n):
        row = grid[r]
        for c in range(n - 10):
            seg = row[c : c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        col = [grid[r][c] for r in range(n)]
        for r in range(n - 10):
            seg = col[r : r + 11]
            if seg == p1 or seg == p2:
                score += 40
    # N4: dark/light balance
    dark = sum(1 for row in grid for v in row if v)
    pct = (dark * 100) / (n * n)
    score += int(abs(pct - 50) // 5) * 10
    return score


def _place_format(grid: list[list[bool]], mask: int) -> None:
    n = len(grid)
    bits = _format_bits(mask)
    # Copy 1: around top-left finder
    for i in range(6):
        grid[8][i] = bool((bits >> (14 - i)) & 1)
    grid[8][7] = bool((bits >> 8) & 1)
    grid[8][8] = bool((bits >> 7) & 1)
    grid[7][8] = bool((bits >> 6) & 1)
    for i in range(6):
        grid[5 - i][8] = bool((bits >> (5 - i)) & 1)
    # Copy 2: bottom-left vertical + top-right horizontal
    for i in range(7):
        grid[n - 1 - i][8] = bool((bits >> (14 - i)) & 1)
    for i in range(8):
        grid[8][n - 8 + i] = bool((bits >> (7 - i)) & 1)


@lru_cache(maxsize=16)
def encode_qr(text: str) -> tuple[tuple[bool, ...], ...] | None:
    """Encode `text` as a cached QR Code module matrix (ECC Level M, Byte mode, V1–V6).

    Returns None if `text` is empty or exceeds V6-M capacity (106 UTF-8 bytes).
    """
    payload = (text or "").encode("utf-8")
    if not payload:
        return None
    spec = None
    for row in _VERSIONS:
        # Byte mode overhead: 4-bit mode + 8-bit char count = 12 bits -> max bytes = data_cw - 2
        if len(payload) <= row[2] - 2:
            spec = row
            break
    if spec is None:
        return None

    _ver, n, data_cw, ec_len, num_blocks, align = spec

    # Build bitstream: mode=0100 (byte), length (8 bits), payload bytes, terminator, pad bytes
    bits: list[int] = [0, 1, 0, 0]
    for shift in range(7, -1, -1):
        bits.append((len(payload) >> shift) & 1)
    for b in payload:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)
    cap_bits = data_cw * 8
    term = min(4, cap_bits - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8:
        bits.append(0)
    codewords = [0] * (len(bits) // 8)
    for i in range(len(codewords)):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i * 8 + j]
        codewords[i] = v
    pad = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pad[pi & 1])
        pi += 1

    # Split into equal blocks (all V1..V6 Level M blocks are equal size) & interleave
    blk_sz = data_cw // num_blocks
    data_blocks = [codewords[i * blk_sz : (i + 1) * blk_sz] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(b, ec_len) for b in data_blocks]

    interleaved: list[int] = []
    for i in range(blk_sz):
        for b in data_blocks:
            interleaved.append(b[i])
    for i in range(ec_len):
        for b in ec_blocks:
            interleaved.append(b[i])

    # Reserve function patterns
    base = [[False] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    def set_fn(r: int, c: int, val: bool) -> None:
        base[r][c] = val
        func[r][c] = True

    # Three 7x7 finder patterns + 1-module light separators
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < n and 0 <= c < n:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_core))

    # Alignment patterns (V2..V6)
    for ar in align:
        for ac in align:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_fn(ar + dr, ac + dc, val)

    # Timing patterns
    for i in range(8, n - 8):
        val = (i % 2) == 0
        if not func[6][i]:
            set_fn(6, i, val)
        if not func[i][6]:
            set_fn(i, 6, val)

    # Dark module + format info reservation
    set_fn(n - 8, 8, True)
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][n - 1 - i] = True
        func[n - 1 - i][8] = True

    # Place data bits in upward/downward 2-column zig-zag
    bit_idx = 0
    total_bits = len(interleaved) * 8
    up = True
    c = n - 1
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for dc in (0, -1):
                cc = c + dc
                if not func[r][cc]:
                    bit = False
                    if bit_idx < total_bits:
                        bit = bool((interleaved[bit_idx >> 3] >> (7 - (bit_idx & 7))) & 1)
                        bit_idx += 1
                    base[r][cc] = bit
        up = not up
        c -= 2

    # Choose mask 0..7 with lowest ISO 18004 penalty
    best_grid: list[list[bool]] | None = None
    best_score = 1 << 30
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(n):
            for cc in range(n):
                if not func[r][cc] and _mask_fn(mask, r, cc):
                    cand[r][cc] = not cand[r][cc]
        _place_format(cand, mask)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    return tuple(tuple(row) for row in best_grid) if best_grid is not None else None


def paint_qr(cr, x: float, y: float, size: float, text: str, *, quiet: int = 4) -> bool:
    """Paint a crisp, scannable QR code centered inside (x, y, size, size).

    Always paints a pure white card background and near-black modules so phone
    cameras read it reliably on every dark or light Capstan theme.
    """
    matrix = encode_qr(text)
    if matrix is None:
        return False
    n = len(matrix)
    total = n + 2 * quiet
    cell = max(1, int(size // total))
    draw_sz = cell * total
    ox = round(x + (size - draw_sz) / 2.0)
    oy = round(y + (size - draw_sz) / 2.0)

    # White quiet-zone card (rounded corners outside the quiet zone)
    cr.save()
    cr.set_source_rgb(1.0, 1.0, 1.0)
    cr.rectangle(ox, oy, draw_sz, draw_sz)
    cr.fill()
    cr.set_source_rgb(0.05, 0.05, 0.05)
    for r, row in enumerate(matrix):
        py = oy + (r + quiet) * cell
        for c, dark in enumerate(row):
            if dark:
                cr.rectangle(ox + (c + quiet) * cell, py, cell, cell)
    cr.fill()
    cr.restore()
    return True
