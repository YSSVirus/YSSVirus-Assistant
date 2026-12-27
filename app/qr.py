"""A small QR code encoder (standard library only), for `ai share` and the web app's phone QR.

Byte mode, error correction level M, versions 1-10 (up to 213 bytes: plenty for a URL with a token).
Follows ISO/IEC 18004; the structure mirrors the well-known reference algorithm (function patterns,
Reed-Solomon over GF(256) with 0x11D, zigzag placement, 8 masks scored by the standard penalties).
"""
from __future__ import annotations

ECC_M = [10, 16, 26, 18, 24, 16, 18, 22, 22, 26]   # error-correction codewords per block, versions 1-10
BLOCKS_M = [1, 1, 1, 2, 2, 4, 4, 4, 5, 5]          # number of blocks, versions 1-10
FORMAT_M = 0                                        # the 2-bit format code of level M


def _raw_modules(ver: int) -> int:
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        a = ver // 7 + 2
        n -= (25 * a - 10) * a - 55
        if ver >= 7:
            n -= 36
    return n


def capacity(ver: int) -> int:
    """Data bytes available in a version (level M), before mode/length headers."""
    return _raw_modules(ver) // 8 - ECC_M[ver - 1] * BLOCKS_M[ver - 1]


def _alignment(ver: int, size: int) -> list[int]:
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
    return [6] + sorted(size - 7 - i * step for i in range(n - 1))


# ---------------------------------------------------------------- Reed-Solomon over GF(256)

def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z & 0xFF


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---------------------------------------------------------------- bits

def format_bits(mask: int, ecl: int = FORMAT_M) -> int:
    data = (ecl << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def version_bits(ver: int) -> int:
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (ver << 12) | rem


def _codewords(data: bytes, ver: int) -> list[int]:
    bits: list[int] = []

    def put(val: int, n: int):
        bits.extend((val >> i) & 1 for i in range(n - 1, -1, -1))

    put(0b0100, 4)
    put(len(data), 8 if ver < 10 else 16)
    for b in data:
        put(b, 8)
    cap_bits = capacity(ver) * 8
    put(0, min(4, cap_bits - len(bits)))
    put(0, (-len(bits)) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < capacity(ver):
        words.append(pad)
        pad ^= 0xEC ^ 0x11

    # split into blocks, add error correction, interleave
    nblocks, ecc = BLOCKS_M[ver - 1], ECC_M[ver - 1]
    raw = _raw_modules(ver) // 8
    nshort = nblocks - raw % nblocks
    short_len = raw // nblocks
    div = _rs_divisor(ecc)
    blocks, eccs, k = [], [], 0
    for i in range(nblocks):
        n = short_len - ecc + (0 if i < nshort else 1)
        blk = words[k:k + n]
        k += n
        blocks.append(blk)
        eccs.append(_rs_remainder(blk, div))
    out = []
    for i in range(max(len(b) for b in blocks)):
        out.extend(b[i] for b in blocks if i < len(b))
    for i in range(ecc):
        out.extend(e[i] for e in eccs)
    return out


# ---------------------------------------------------------------- matrix

MASKS = [
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
]


class _Grid:
    def __init__(self, ver: int):
        self.ver = ver
        self.size = ver * 4 + 17
        self.m = [[False] * self.size for _ in range(self.size)]
        self.fn = [[False] * self.size for _ in range(self.size)]

    def set_fn(self, x: int, y: int, dark: bool):
        self.m[y][x] = dark
        self.fn[y][x] = True

    def function_patterns(self):
        s = self.size
        for i in range(s):
            self.set_fn(6, i, i % 2 == 0)
            self.set_fn(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (s - 4, 3), (3, s - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < s and 0 <= y < s:
                        self.set_fn(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _alignment(self.ver, s)
        last = len(pos) - 1
        for i, ax in enumerate(pos):
            for j, ay in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_fn(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.format(0)
        if self.ver >= 7:
            bits = version_bits(self.ver)
            for i in range(18):
                dark = (bits >> i) & 1 == 1
                a, b = s - 11 + i % 3, i // 3
                self.set_fn(a, b, dark)
                self.set_fn(b, a, dark)

    def format(self, mask: int):
        bits, s = format_bits(mask), self.size
        bit = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            self.set_fn(8, i, bit(i))
        self.set_fn(8, 7, bit(6))
        self.set_fn(8, 8, bit(7))
        self.set_fn(7, 8, bit(8))
        for i in range(9, 15):
            self.set_fn(14 - i, 8, bit(i))
        for i in range(8):
            self.set_fn(s - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_fn(8, s - 15 + i, bit(i))
        self.set_fn(8, s - 8, True)

    def place(self, words: list[int]):
        s, i, total = self.size, 0, len(words) * 8
        right = s - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(s):
                for j in range(2):
                    x = right - j
                    up = ((right + 1) & 2) == 0
                    y = s - 1 - vert if up else vert
                    if not self.fn[y][x] and i < total:
                        self.m[y][x] = (words[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask: int):
        f = MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fn[y][x] and f(x, y):
                    self.m[y][x] = not self.m[y][x]


def penalty(m: list[list[bool]]) -> int:
    """The four standard penalty rules (lower is easier to scan)."""
    s, score = len(m), 0
    lines = [row for row in m] + [[m[y][x] for y in range(s)] for x in range(s)]
    finder_a = [True, False, True, True, True, False, True, False, False, False, False]
    finder_b = finder_a[::-1]
    for line in lines:
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += 3 + run - 5
                run, prev = 1, v
        if run >= 5:
            score += 3 + run - 5
        for i in range(s - 10):
            seg = line[i:i + 11]
            if seg == finder_a or seg == finder_b:
                score += 40
    for y in range(s - 1):
        for x in range(s - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(sum(row) for row in m)
    total = s * s
    score += 10 * (abs(dark * 20 - total * 10) // total)
    return score


def qr_matrix(text: str, mask: int | None = None, version: int | None = None) -> list[list[bool]]:
    """The module matrix (True = dark), without the quiet zone."""
    data = text.encode("utf-8")
    ver = version
    if ver is None:
        for v in range(1, 11):
            if 4 + (8 if v < 10 else 16) + len(data) * 8 <= capacity(v) * 8:
                ver = v
                break
        else:
            raise ValueError(f"text too long for a QR code here ({len(data)} bytes, max {capacity(10) - 3})")
    words = _codewords(data, ver)
    best, best_score = None, None
    for mk in ([mask] if mask is not None else range(8)):
        g = _Grid(ver)
        g.function_patterns()
        g.place(words)
        g.apply_mask(mk)
        g.format(mk)
        sc = penalty(g.m) if mask is None else 0
        if best is None or sc < best_score:
            best, best_score = g.m, sc
    return best


def to_terminal(m: list[list[bool]], quiet: int = 2) -> str:
    """Half-block text: two module rows per line, black on white (set with ANSI colours)."""
    s = len(m)
    rows = [[False] * (s + 2 * quiet) for _ in range(quiet)]
    rows += [[False] * quiet + r + [False] * quiet for r in m]
    rows += [[False] * (s + 2 * quiet) for _ in range(quiet + (s + 2 * quiet) % 2)]
    out = []
    for y in range(0, len(rows) - 1, 2):
        top, bot = rows[y], rows[y + 1]
        line = "".join("█" if t and b else "▀" if t else "▄" if b else " " for t, b in zip(top, bot))
        out.append("\x1b[30;47m" + line + "\x1b[0m")
    return "\n".join(out)


def to_svg(m: list[list[bool]], quiet: int = 4, scale: int = 1) -> str:
    """A crisp SVG with a white background (scannable in dark mode too)."""
    s = len(m) + 2 * quiet
    path = "".join(f"M{x + quiet} {y + quiet}h1v1h-1z" for y, row in enumerate(m) for x, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}" width="{s * scale}" height="{s * scale}" '
            f'shape-rendering="crispEdges"><rect width="{s}" height="{s}" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')
