"""Tiny pixel canvas used to author grids that are then painted by CyberSprite.

Symbols (fixed "Circuit White" palette; '.' = transparent):
  W #FFFFFF white        B #EEF6F8 board        A #E6F4F5 aqua surface
  s #BFEFF9 trace-soft   p #B9DDE6 pad-shade    t #19C3E6 trace
  d #0A86A8 trace-deep   T #0F6E73 deep teal    k #43606E ink-soft
  K #0B2A3A ink          R #C62828 warning red  r #FDECEC warning pale
"""
from __future__ import annotations

import math

PALETTE = [
    (".", "#00000000", "transparent"),
    ("W", "#FFFFFF", "white"),
    ("B", "#EEF6F8", "board"),
    ("A", "#E6F4F5", "aqua-surface"),
    ("s", "#BFEFF9", "trace-soft"),
    ("p", "#B9DDE6", "pad-shade"),
    ("t", "#19C3E6", "trace"),
    ("d", "#0A86A8", "trace-deep"),
    ("T", "#0F6E73", "deep-teal"),
    ("k", "#43606E", "ink-soft"),
    ("K", "#0B2A3A", "ink"),
    ("R", "#C62828", "warning-red"),
    ("r", "#FDECEC", "warning-pale"),
]
SYMBOLS = {sym: i for i, (sym, _, _) in enumerate(PALETTE)}
WARNING_SYMBOLS = {"R", "r"}


def grid(text: str) -> list[str]:
    """Parse a hand-drawn block (one row per line, surrounding blank lines ignored)."""
    rows = [ln.strip() for ln in text.strip("\n").splitlines()]
    rows = [r for r in rows if r]
    w = len(rows[0])
    for r in rows:
        if len(r) != w:
            raise ValueError(f"ragged grid row {r!r} (expected {w})")
    return rows


class Canvas:
    def __init__(self, w: int, h: int, fill: str = "."):
        self.w, self.h = w, h
        self.g = [[fill] * w for _ in range(h)]

    # -- primitives -------------------------------------------------------
    def set(self, x: int, y: int, c: str) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            self.g[y][x] = c

    def get(self, x: int, y: int) -> str:
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.g[y][x]
        return "."

    def rect(self, x0, y0, x1, y1, c):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.set(x, y, c)

    def frame(self, x0, y0, x1, y1, c, round_=False):
        for x in range(x0, x1 + 1):
            self.set(x, y0, c)
            self.set(x, y1, c)
        for y in range(y0, y1 + 1):
            self.set(x0, y, c)
            self.set(x1, y, c)
        if round_:
            for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                self.set(x, y, ".")

    def panel(self, x0, y0, x1, y1, fill, border):
        """Rounded panel: 1px border, corner pixels cut."""
        self.rect(x0, y0, x1, y1, fill)
        self.frame(x0, y0, x1, y1, border, round_=True)

    def line(self, x0, y0, x1, y1, c):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.set(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def dashed_h(self, x0, x1, y, c, on=2, off=2):
        for i, x in enumerate(range(x0, x1 + 1)):
            if i % (on + off) < on:
                self.set(x, y, c)

    def dashed_v(self, x, y0, y1, c, on=2, off=2):
        for i, y in enumerate(range(y0, y1 + 1)):
            if i % (on + off) < on:
                self.set(x, y, c)

    def disc(self, cx, cy, r, c):
        for y in range(self.h):
            for x in range(self.w):
                if math.hypot(x - cx, y - cy) <= r:
                    self.set(x, y, c)

    def ring(self, cx, cy, r, c, width=1.0, dashed: int = 0):
        for y in range(self.h):
            for x in range(self.w):
                d = math.hypot(x - cx, y - cy)
                if r - width < d <= r:
                    if dashed:
                        a = math.degrees(math.atan2(y - cy, x - cx)) % 360
                        if int(a // dashed) % 2:
                            continue
                    self.set(x, y, c)

    def blit(self, rows, x=0, y=0, skip="."):
        if isinstance(rows, str):
            rows = grid(rows)
        for j, row in enumerate(rows):
            for i, ch in enumerate(row):
                if ch != skip:
                    self.set(x + i, y + j, ch)

    def outline(self, c, of: set[str], into: str = "."):
        """Draw a 1px outline of color c on `into` pixels 4-adjacent to colors in `of`."""
        hits = []
        for y in range(self.h):
            for x in range(self.w):
                if self.g[y][x] != into:
                    continue
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if self.get(x + dx, y + dy) in of:
                        hits.append((x, y))
                        break
        for x, y in hits:
            self.set(x, y, c)

    def replace(self, a, b):
        for row in self.g:
            for i, ch in enumerate(row):
                if ch == a:
                    row[i] = b

    def rows(self) -> list[str]:
        return ["".join(r) for r in self.g]


def from_rows(rows: list[str]) -> Canvas:
    c = Canvas(len(rows[0]), len(rows))
    c.blit(rows)
    return c
