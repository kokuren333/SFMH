"""SFMH "Circuit White" pixel asset definitions.

Every asset is a grid of palette symbols (see canvas.py). Grids are either hand-drawn
text blocks or composed with Canvas primitives. build.py paints each grid into a
CyberSprite project (draw_rows), validates it and exports the PNG with CyberSprite.

Asset entry: name -> dict(rows=[...], use=str, scales=[ints], group=str)
"""
from __future__ import annotations

from canvas import Canvas, grid

ASSETS: dict[str, dict] = {}


def add(name, rows, group, use, scales):
    if isinstance(rows, Canvas):
        rows = rows.rows()
    if name in ASSETS:
        raise ValueError(f"duplicate asset {name}")
    ASSETS[name] = {"rows": rows, "group": group, "use": use, "scales": scales}


# =============================================================================
# Shared motifs: chip mark + wordmark letters (reused by SFSH: change MOTIF only)
# =============================================================================

def chip(c: Canvas, x0, y0, size, pin_offsets, pin_len, pin_w=1, cross_w=2, cross_len=None,
         corner=1):
    """Circuit chip with a white medical cross. Body = deep teal, lit from top-left."""
    x1, y1 = x0 + size - 1, y0 + size - 1
    c.rect(x0, y0, x1, y1, "T")
    # lighting: top/left inner edge brighter, bottom/right edge ink
    for x in range(x0, x1 + 1):
        c.set(x, y0, "d")
        c.set(x, y1, "K")
    for y in range(y0, y1 + 1):
        c.set(x0, y, "d")
        c.set(x1, y, "K")
    # rounded corners
    for k in range(corner):
        for (cx, cy, sx, sy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            for i in range(corner - k):
                c.set(cx + sx * i, cy + sy * k, ".")
    # pins on four sides
    for off in pin_offsets:
        for w in range(pin_w):
            p = off + w
            for L in range(1, pin_len + 1):
                col = "t" if L == pin_len else "d"
                c.set(x0 + p, y0 - L, col)
                c.set(x0 + p, y1 + L, col)
                c.set(x0 - L, y0 + p, col)
                c.set(x1 + L, y0 + p, col)
    # cross
    cl = cross_len if cross_len is not None else size - 4
    mid0 = x0 + (size - cross_w) // 2
    my0 = y0 + (size - cross_w) // 2
    s0 = (size - cl) // 2
    c.rect(mid0, y0 + s0, mid0 + cross_w - 1, y0 + s0 + cl - 1, "W")
    c.rect(x0 + s0, my0, x0 + s0 + cl - 1, my0 + cross_w - 1, "W")


def via(c: Canvas, cx, cy, ring="d", hole="W"):
    """3x3 via pad centred at (cx, cy)."""
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            c.set(cx + dx, cy + dy, ring)
    c.set(cx, cy, hole)


GLYPHS = {
    "S": """
        .KKKKKK.
        KKKKKKKK
        KK....KK
        KK......
        KK......
        KKKKKKK.
        .KKKKKKK
        ......KK
        ......KK
        KK....KK
        KKKKKKKK
        .KKKKKK.
    """,
    "F": """
        KKKKKKKK
        KKKKKKKK
        KK......
        KK......
        KK......
        KKKKKK..
        KKKKKK..
        KK......
        KK......
        KK......
        KK......
        KK......
    """,
    "M": """
        KK......KK
        KKK....KKK
        KKKK..KKKK
        KK.KKKK.KK
        KK..KK..KK
        KK......KK
        KK......KK
        KK......KK
        KK......KK
        KK......KK
        KK......KK
        KK......KK
    """,
    "H": """
        KK....KK
        KK....KK
        KK....KK
        KK....KK
        KK....KK
        KKKKKKKK
        KKKKKKKK
        KK....KK
        KK....KK
        KK....KK
        KK....KK
        KK....KK
    """,
}


def wordmark(c: Canvas, text: str, x: int, y: int, gap=2, shadow="s") -> int:
    """Draw pixel letters with a 1px soft-aqua drop shadow. Returns the end x."""
    for ch in text:
        g = grid(GLYPHS[ch])
        if shadow:
            c.blit([r.replace("K", shadow) for r in g], x + 1, y + 1)
        c.blit(g, x, y)
        x += len(g[0]) + gap
    return x - gap


# ---------------------------------------------------------------- logos ------
def logo_header():
    c = Canvas(72, 20)
    chip(c, 4, 4, 12, [2, 4, 7, 9], 3)
    end = wordmark(c, "SFMH", 22, 4)
    # trace from the chip's lower-right pin, under the wordmark, to a via
    c.line(19, 13, 23, 17, "t")
    c.line(23, 17, end + 1, 17, "t")
    via(c, end + 3, 17)
    c.set(end + 2, 17, "t")
    return c


def logo_mark_20():
    c = Canvas(20, 20)
    chip(c, 4, 4, 12, [2, 4, 7, 9], 3)
    return c


def logo_square_48():
    c = Canvas(48, 48)
    # board plate behind the chip
    c.panel(1, 1, 46, 46, "B", "p")
    # traces leaving pins toward edge vias (circuit look)
    chip(c, 12, 12, 24, [3, 4, 8, 9, 14, 15, 19, 20], 4, pin_w=1, cross_w=4, cross_len=14, corner=2)
    # outer traces + vias from the outermost pins on each side
    for (ax, ay, bx, by) in [(15, 7, 15, 4), (32, 7, 32, 4), (15, 40, 15, 43), (32, 40, 32, 43)]:
        c.line(ax, ay, bx, by, "t")
    for (ax, ay, bx, by) in [(7, 15, 4, 15), (7, 32, 4, 32), (40, 15, 43, 15), (40, 32, 43, 32)]:
        c.line(ax, ay, bx, by, "t")
    for (vx, vy) in [(15, 4), (32, 4), (15, 43), (32, 43), (4, 15), (4, 32), (43, 15), (43, 32)]:
        via(c, vx, vy)
    return c


def favicon_16():
    c = Canvas(16, 16)
    chip(c, 3, 3, 10, [1, 3, 6, 8], 2)
    return c


def favicon_32():
    c = Canvas(32, 32)
    chip(c, 6, 6, 20, [2, 3, 6, 7, 12, 13, 16, 17], 4, cross_w=4, cross_len=12, corner=2)
    return c


add("logo-header", logo_header(), "logo", "ヘッダーの横長ロゴ（チップ＋SFMH 文字）。alt にサイト名を入れる", [1, 2])
add("logo-mark", logo_mark_20(), "logo", "ロゴのチップ部分のみ（狭い画面のヘッダー、フッター）", [1, 2])
add("logo-square-48", logo_square_48(), "logo", "正方形ロゴ（about ページ、OGP 素材の元、apple-touch 用に拡大）", [1, 2, 4])
add("favicon-16", favicon_16(), "favicon", "ファビコン 16×16（favicon.ico にも同梱）", [1])
add("favicon-32", favicon_32(), "favicon", "ファビコン 32×32 / 正方形ロゴ小（favicon.ico にも同梱）", [1, 2])


# =============================================================================
# UI icons 16x16 — 1px ink outline, white/aqua fill, teal accents
# =============================================================================
ICONS = {
    "search": ("検索（ヘッダー検索、検索ページ見出し）", """
        ................
        ................
        ....KKKKK.......
        ...KWWWWWK......
        ..KWssWWWWK.....
        ..KWsWWWWWK.....
        ..KWWWWWWWK.....
        ..KWWWWWWWK.....
        ..KWWWWWWAK.....
        ...KWWWWAK......
        ....KKKKKTT.....
        .........TTT....
        ..........TTT...
        ...........TTT..
        ............TT..
        ................
    """),
    "related": ("関連記事（関連カード群の見出し）", """
        ................
        .......KKK......
        ......KtttK.....
        ......KtWtK.....
        ......KtttK.....
        .......KKK......
        ........d.......
        ...ddddddddddd..
        ...d.........d..
        ...d.........d..
        ..KKK.......KKK.
        .KtttK.....KtttK
        .KtWtK.....KtWtK
        .KtttK.....KtttK
        ..KKK.......KKK.
        ................
    """),
    "source": ("出典・引用（出典一覧、section-cites）", """
        ................
        ................
        ...KKKKKKKK.....
        ...KWWWWWWKK....
        ...KWTTTTWKsK...
        ...KWWWWWWKKKK..
        ...KWkkkkkkWWK..
        ...KWWWWWWWWWK..
        ...KWkkkkkkkWK..
        ...KWWWWWWWWWK..
        ...KWkkkkkkWWK..
        ...KWWWWWWWWWK..
        ...KWkkkkWWWWK..
        ...KWWWWWWWWWK..
        ...KKKKKKKKKKK..
        ................
    """),
    "glossary": ("用語集", """
        ................
        ................
        ..KKKKK..KKKKK..
        .KWWWWWKKWWWWWK.
        .KWkkkWKKWkkkWK.
        .KWWWWWKKWWWWWK.
        .KWkkWWKKWkkkWK.
        .KWWWWWKKWWWWWK.
        .KWkkkWKKWkkWWK.
        .KWWWWWKKWWWWWK.
        .KWWWWWKKWWWWWK.
        .KKKKKKKKKKKKKK.
        .KTTTTTKKTTTTTK.
        ..KKKKK..KKKKK..
        ................
        ................
    """),
    "version": ("版・改訂（版の後継、改訂番号）", """
        ................
        ................
        ......KKKKKKKK..
        ......KppppppK..
        ....KKKKKKKKpK..
        ....KAAAAAAKpK..
        ..KKKKKKKKAKpK..
        ..KWWWWWWKAKKK..
        ..KWTTTTWKAK....
        ..KWWWWWWKKK....
        ..KWkkkkWK......
        ..KWWWWWWK......
        ..KWkkkWWK......
        ..KWWWWWWK......
        ..KKKKKKKK......
        ................
    """),
    "history": ("版履歴・最近の改訂", """
        ................
        ................
        .....KKKKK......
        ...KKWWWWWKK....
        ..KWWWWkWWWWK...
        ..KWWWWTWWWWK...
        .KWWWWWTWWWWWK..
        .KWWWWWTWWWWWK..
        .KkWWWWTTTTWkK..
        .KWWWWWWWWWWWK..
        .KWWWWWWWWWWWK..
        ..KWWWWWWWWWK...
        ..KWWWWkWWWWK...
        ...KKWWWWWKK....
        .....KKKKK......
        ................
    """),
    "back-to-top": ("ページ先頭へ戻る", """
        ................
        ................
        ..KKKKKKKKKKKK..
        ..KTTTTTTTTTTK..
        ..KKKKKKKKKKKK..
        ................
        .......KK.......
        ......KTTK......
        .....KTTTTK.....
        ....KTTTTTTK....
        ...KKKKTTKKKK...
        ......KTTK......
        ......KTTK......
        ......KTTK......
        ......KKKK......
        ................
    """),
    "external": ("外部リンク（出典の外部 URL）", """
        ................
        ................
        .........TTTTTT.
        .........TTTTTT.
        ..KKKKK....TTTT.
        ..K.......TT.TT.
        ..K......TT..TT.
        ..K.....TT...TT.
        ..K....TT.......
        ..K...TT....K...
        ..K.........K...
        ..K.........K...
        ..K.........K...
        ..K.........K...
        ..KKKKKKKKKKK...
        ................
    """),
    "list": ("記事一覧・目次", """
        ................
        ................
        ................
        .KKK............
        .KtK.KKKKKKKKKK.
        .KKK............
        ................
        .KKK............
        .KtK.KKKKKKKK...
        .KKK............
        ................
        .KKK............
        .KtK.KKKKKKKKK..
        .KKK............
        ................
        ................
    """),
    "home": ("トップ（サイトホーム）", """
        ................
        ................
        .......KK.......
        ......KTTK......
        .....KTTTTK.....
        ....KTTTTTTK....
        ...KTTTTTTTTK...
        ..KKKKKKKKKKKK..
        ...KWWWWWWWWK...
        ...KWWWWWWWWK...
        ...KWWWKKKWWK...
        ...KWWWKtKWWK...
        ...KWWWKtKWWK...
        ...KKKKKKKKKK...
        ................
        ................
    """),
    "japan": ("日本の扱い（日本適用・管轄の見出し）。旗の形＋円（赤は使わない）", """
        ................
        .K..............
        .KKKKKKKKKKKKKK.
        .KWWWWWWWWWWWWK.
        .KWWWWTTTTWWWWK.
        .KWWWTTTTTTWWWK.
        .KWWWTTTTTTWWWK.
        .KWWWTTTTTTWWWK.
        .KWWWTTTTTTWWWK.
        .KWWWWTTTTWWWWK.
        .KWWWWWWWWWWWWK.
        .KKKKKKKKKKKKKK.
        .K..............
        .K..............
        .K..............
        ................
    """),
    "about": ("このサイトについて", """
        ................
        ................
        .....KKKKK......
        ...KKWWWWWKK....
        ..KWWWWTWWWWK...
        ..KWWWWWWWWWK...
        .KWWWWTTWWWWWK..
        .KWWWWWTWWWWWK..
        .KWWWWWTWWWWWK..
        .KWWWWWTWWWWWK..
        .KWWWWWTWWWWWK..
        ..KWWWTTTWWWK...
        ..KWWWWWWWWWK...
        ...KKWWWWWKK....
        .....KKKKK......
        ................
    """),
    "menu": ("メニュー（モバイルの開閉）", """
        ................
        ................
        ................
        ..KKKKKKKKKKKK..
        ..KKKKKKKKKKKK..
        ................
        ................
        ..KKKKKKKKKKKK..
        ..KKKKKKKKKKKK..
        ................
        ................
        ..KKKKKKKKKKKK..
        ..KKKKKKKKKKKK..
        ................
        ................
        ................
    """),
    "external-none": None,  # placeholder removed below
    "backlink": ("バックリンク（この記事を参照している記事）", """
        ................
        ................
        .......KKKKKKK..
        .......KWWWWWKK.
        .......KWkkkWWK.
        .......KWWWWWWK.
        ....T..KWkkkkWK.
        ....TT.KWWWWWWK.
        TTTTTTTKWkkkWWK.
        ....TT.KWWWWWWK.
        ....T..KWkkkkWK.
        .......KWWWWWWK.
        .......KKKKKKKK.
        ................
        ................
        ................
    """),
    "calendar": ("日付（最終改訂日・取得日）", """
        ................
        ................
        ....K....K......
        ..KKKKKKKKKKKK..
        ..KTKTTTTKTTTK..
        ..KTTTTTTTTTTK..
        ..KKKKKKKKKKKK..
        ..KWWWWWWWWWWK..
        ..KWkWWkWWkWWK..
        ..KWWWWWWWWWWK..
        ..KWkWWkWWtWWK..
        ..KWWWWWWWWWWK..
        ..KWkWWkWWWWWK..
        ..KKKKKKKKKKKK..
        ................
        ................
    """),
    "chevron-right": ("カード導線の矢印（詳しく読む）", """
        ................
        ................
        ................
        .....TT.........
        .....TTT........
        ......TTT.......
        .......TTT......
        ........TTT.....
        ........TTT.....
        .......TTT......
        ......TTT.......
        .....TTT........
        .....TT.........
        ................
        ................
        ................
    """),
}
ICONS.pop("external-none")


def icon_new():
    c = Canvas(16, 16)
    f = [5, 2, 1, 1, 0, 0]
    cx, cy = 6, 7
    for dy in range(-5, 6):
        for dx in range(-5, 6):
            if abs(dx) <= f[abs(dy)] or abs(dy) <= f[abs(dx)]:
                if abs(dx) + abs(dy) <= 6:
                    c.set(cx + dx, cy + dy, "T")
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        c.set(cx + dx, cy + dy, "t")
    c.set(cx, cy, "W")
    # small sparkle
    for dx, dy in ((0, 0), (0, -1), (0, 1), (-1, 0), (1, 0)):
        c.set(12 + dx, 12 + dy, "t")
    c.set(12, 12, "T")
    return c


def icon_hub2():
    c = Canvas(16, 16)
    c.rect(7, 3, 8, 12, "d")
    c.rect(3, 7, 12, 8, "d")
    c.panel(4, 4, 11, 11, "t", "K")
    c.rect(6, 6, 9, 9, "T")
    c.rect(7, 7, 8, 8, "W")
    for (x, y) in ((6, 0), (6, 13), (0, 6), (13, 6)):
        c.rect(x, y, x + 3, y + 2 if y in (0, 13) else y + 3, "K")
    # satellites: 4x3 / 3x4 pads with trace centres
    c.rect(7, 1, 8, 1, "t")
    c.rect(7, 14, 8, 14, "t")
    for (x, y) in ((0, 6), (13, 6)):
        c.rect(x, y, x + 2, y + 3, "K")
        c.rect(x + 1, y + 1, x + 1, y + 2, "t")
    for (x, y) in ((6, 0), (6, 13)):
        c.rect(x, y, x + 3, y + 2, "K")
        c.rect(x + 1, y + 1, x + 2, y + 1, "t")
    return c


def icon_type():
    c = Canvas(16, 16)
    for i, (x, y) in enumerate(((1, 1), (9, 1), (1, 9), (9, 9))):
        if i == 0:
            c.panel(x, y, x + 5, y + 5, "T", "K")
            c.set(x + 1, y + 1, "d")
        else:
            c.panel(x, y, x + 5, y + 5, "A", "K")
            c.set(x + 1, y + 1, "W")
    return c


def icon_method():
    """Gear = how this article was made (開示)."""
    import math
    c = Canvas(16, 16)
    cx = cy = 7.5
    for y in range(16):
        for x in range(16):
            r = math.hypot(x - cx, y - cy)
            a = math.degrees(math.atan2(y - cy, x - cx)) % 45
            tooth = a < 11 or a > 34
            if r <= 4.9 or (r <= 7.0 and tooth):
                c.set(x, y, "T")
    for y in range(16):
        for x in range(16):
            if math.hypot(x - cx, y - cy) <= 1.9:
                c.set(x, y, "W")
    c.outline("K", {"T"})
    return c


for key, val in ICONS.items():
    use, art = val
    add(f"icon-{key}", grid(art), "icon", use, [1, 2])
add("icon-new", icon_new(), "icon", "新着・最近の改訂", [1, 2])
add("icon-hub", icon_hub2(), "icon", "ハブから探す（ハブ記事）", [1, 2])
add("icon-type", icon_type(), "icon", "型から探す", [1, 2])
add("icon-method", icon_method(), "icon", "この記事の作り方（開示パネル）", [1, 2])


# =============================================================================
# Article type icons 16x16 — solid teal glyph on a soft aqua tile
# =============================================================================

def tile(dashed=False):
    c = Canvas(16, 16)
    if dashed:
        c.rect(1, 1, 14, 14, "B")
        c.dashed_h(2, 13, 0, "k", 2, 2)
        c.dashed_h(2, 13, 15, "k", 2, 2)
        c.dashed_v(0, 2, 13, "k", 2, 2)
        c.dashed_v(15, 2, 13, "k", 2, 2)
    else:
        c.panel(0, 0, 15, 15, "A", "p")
        c.set(1, 1, "W")
    return c


def type_icon(glyph: str, dashed=False):
    c = tile(dashed)
    c.blit(grid(glyph))
    return c


TYPES = {
    "cq": ("臨床疑問（cq）", """
        ................
        ................
        ................
        ......TTTT......
        .....TTTTTT.....
        .....TT..TT.....
        .........TT.....
        ........TTT.....
        .......TTT......
        .......TT.......
        ................
        .......TT.......
        .......TT.......
        ................
        ................
        ................
    """),
    "paper": ("論文（paper）", """
        ................
        ................
        ....TTTTTT......
        ....TWWWWTT.....
        ....TWWWWTWT....
        ....TWWWWTTTT...
        ....TWkkkkWWT...
        ....TWWWWWWWT...
        ....TWkkkkkWT...
        ....TWWWWWWWT...
        ....TWkkkkkWT...
        ....TWWWWWWWT...
        ....TTTTTTTTT...
        ................
        ................
        ................
    """),
    "term": ("用語（term）", """
        ................
        ................
        ................
        ...TTTTT........
        ...TTTTT........
        ...TT...........
        ...TT......TT...
        ...TT.kkkk.TT...
        ...TT.kkkk.TT...
        ...TT......TT...
        ...........TT...
        ........TTTTT...
        ........TTTTT...
        ................
        ................
        ................
    """),
    "daily": ("日常の疑問（daily）", """
        ................
        ................
        ......TTTT......
        .....TTTTTT.....
        ....TTWTTTTT....
        ....TWTTTTTT....
        ....TTTTTTTT....
        ....TTTTTTTT....
        .....TTTTTT.....
        ......TTTT......
        ......kkkk......
        ......kkkk......
        .......kk.......
        ................
        ................
        ................
    """),
    "criteria": ("診断基準（criteria）", """
        ................
        ................
        ................
        ...TTT..........
        ...TWT.kkkkkkk..
        ...TTT..........
        ................
        ...TTT..........
        ...TWT.kkkkkk...
        ...TTT..........
        ................
        ...TTT..........
        ...TTT.kkkkkkk..
        ...TTT..........
        ................
        ................
    """),
    "drug": ("薬剤（drug）", """
        ................
        ................
        ................
        .........TTT....
        ........TTTTT...
        .......TTTTWT...
        ......TTTTTTT...
        .....TTTTTTT....
        ....TWWTTTT.....
        ...TWWWWTT......
        ...TWWWWT.......
        ...TWWWT........
        ....TTT.........
        ................
        ................
        ................
    """),
    "test": ("検査（test）", """
        ................
        ................
        .....TTTTTT.....
        ......TWWT......
        ......TWWT......
        ......TWWT......
        .....TWWWWT.....
        ....TWWWWWWT....
        ....TTTTTTTT....
        ...TTTWTTTTTT...
        ...TTTTTTWTTT...
        ...TTTTTTTTTT...
        ....TTTTTTTT....
        ................
        ................
        ................
    """),
}
def type_disease():
    import math
    c = tile()
    cx = cy = 7.5
    c.disc(cx, cy, 3.7, "T")
    for k in range(8):
        a = math.radians(k * 45 + 22.5)
        for r in (4.6, 5.4):
            c.set(round(cx + r * math.cos(a) - 0.0), round(cy + r * math.sin(a)), "T")
    c.set(6, 6, "W")
    c.set(7, 6, "W")
    c.set(6, 7, "W")
    return c


for key, (use, art) in TYPES.items():
    add(f"type-{key}", type_icon(art), "type", f"記事の型アイコン: {use}。型ラベル文字と併記", [1, 2])

add("type-disease", type_disease(), "type", "記事の型アイコン: 疾患（disease）。型ラベル文字と併記", [1, 2])
add("type-provisional", type_icon("""
        ................
        ................
        ................
        ................
        .......kk.......
        .......kk.......
        .......kk.......
        ....kkkkkkkk....
        ....kkkkkkkk....
        .......kk.......
        .......kk.......
        .......kk.......
        ................
        ................
        ................
        ................
""", dashed=True), "type", "記事の型アイコン: 仮型（新設された型。点線枠）。型ラベル文字と併記", [1, 2])


# =============================================================================
# Badge marks 12x12 — shape-coded; always paired with an HTML text label
# =============================================================================

def certainty(filled: int):
    c = Canvas(12, 12)
    bars = [(0, 8), (4, 5), (8, 2)]  # (x, top)
    for i, (x, top) in enumerate(bars):
        if i < filled:
            c.rect(x, top, x + 2, 11, "T")
        else:
            # empty slot = 3x2 baseline stub, so each level has its own silhouette (R-13-11)
            c.rect(x, 10, x + 2, 11, "k")
    return c


DASHED_RING = [(5, 0), (6, 0), (8, 1), (9, 1), (10, 2), (11, 5), (11, 6), (10, 9), (9, 10), (8, 10),
               (5, 11), (6, 11), (3, 10), (2, 10), (1, 9), (0, 5), (0, 6), (1, 2), (2, 1), (3, 1)]


def dashed_ring(c, col="k"):
    for x, y in DASHED_RING:
        c.set(x, y, col)


def certainty_none():
    c = Canvas(12, 12)
    dashed_ring(c)
    c.rect(3, 5, 8, 6, "k")
    return c


add("badge-certainty-high", certainty(3), "badge", "確実性: 高（3 本とも塗り）＋文字ラベル", [1, 2])
add("badge-certainty-moderate", certainty(2), "badge", "確実性: 中（2 本＋空の台 1）＋文字ラベル", [1, 2])
add("badge-certainty-low", certainty(1), "badge", "確実性: 低（1 本＋空の台 2）＋文字ラベル", [1, 2])
add("badge-certainty-very-low", certainty(0), "badge", "確実性: 非常に低（3 本とも空＝低い台のみ）＋文字ラベル", [1, 2])
add("badge-certainty-none", certainty_none(), "badge", "確実性: 評価なし（点線の円に横棒）＋文字ラベル", [1, 2])

CHECK = """
    ......WW
    .....WW.
    WW..WW..
    .WWWW...
    ..WW....
"""


def japan_direct():
    c = Canvas(12, 12)
    c.disc(5.5, 5.5, 5.8, "T")
    c.blit(grid(CHECK), 2, 3)
    return c


def japan_conditional():
    c = Canvas(12, 12)
    c.ring(5.5, 5.5, 5.8, "T", 1.3)
    c.blit([r.replace("W", "T") for r in grid(CHECK)], 2, 3)
    return c


def japan_unapproved():
    c = Canvas(12, 12)
    c.ring(5.5, 5.5, 5.8, "k", 1.3)
    for i in range(7):
        c.set(8 - i, 2 + i, "k")
        c.set(9 - i, 2 + i, "k")
    return c


QMARK = """
    .kk.
    k..k
    ...k
    ..k.
    ....
    ..k.
"""


def japan_unknown():
    c = Canvas(12, 12)
    dashed_ring(c)
    c.blit(grid(QMARK), 4, 3)
    return c


add("badge-japan-direct", japan_direct(), "badge", "日本適用: そのまま使える（塗りの円＋チェック）＋文字ラベル", [1, 2])
add("badge-japan-conditional", japan_conditional(), "badge", "日本適用: 条件付き（輪＋チェック）＋文字ラベル", [1, 2])
add("badge-japan-unapproved", japan_unapproved(), "badge", "日本適用: 未承認・適応外（輪＋斜線）＋文字ラベル", [1, 2])
add("badge-japan-unknown", japan_unknown(), "badge", "日本適用: 未確認＝既定（点線の輪＋？）＋文字ラベル", [1, 2])

add("badge-fresh-latest", grid("""
    ............
    ......TTTTT.
    ....TTTTTTT.
    ...TTTTTTWT.
    ..TTTTTTWTT.
    ..TTTTTWTTT.
    ..TTTTWTTTT.
    ..TTTWTTTT..
    ..TTWTTTT...
    ..TWTTTT....
    .T..........
    T...........
"""), "badge", "鮮度: 最新確認済み（若葉）＋文字ラベル（確認日を併記）", [1, 2])
add("badge-fresh-newer", grid("""
    ...TTTTT....
    ..TTTTTTTT..
    .TT....TTTTT
    TT......TTT.
    TT.......T..
    TT..........
    TT..........
    TT.......TT.
    .TT.....TT..
    ..TTTTTTT...
    ...TTTTT....
    ............
"""), "badge", "鮮度: 新版あり（更新の矢印）＋文字ラベル", [1, 2])
add("badge-fresh-unknown", grid("""
    .kkkkkkkkkk.
    ..kWWWWWWk..
    ..kWWWWWWk..
    ...kWWWWk...
    ....kWWk....
    .....kk.....
    .....kk.....
    ....kWWk....
    ...kWWWWk...
    ..kWWssWWk..
    ..kssssssk..
    .kkkkkkkkkk.
"""), "badge", "鮮度: 鮮度不明（砂時計）＋文字ラベル（理由を併記）", [1, 2])

add("badge-edge-contrast", grid("""
    ............
    ........T...
    ........TT..
    .TTTTTTTTTT.
    ........TT..
    ........T...
    ...d........
    ..dd........
    .dddddddddd.
    ..dd........
    ...d........
    ............
"""), "badge", "関連の辺: 対照（逆向きの矢印）＋文字ラベル", [1, 2])
add("badge-edge-successor", grid("""
    ............
    .kk...TT....
    ..kk...TT...
    ...kk...TT..
    ....kk...TT.
    .....kk...TT
    .....kk...TT
    ....kk...TT.
    ...kk...TT..
    ..kk...TT...
    .kk...TT....
    ............
"""), "badge", "関連の辺: 版の後継（二重の山形。旧＝灰、新＝ティール）＋文字ラベル", [1, 2])
add("badge-edge-prerequisite", grid("""
    ............
    ............
    ...dddddd...
    ...dWWWWd...
    ...dWWWWd...
    ...dWWWWd...
    TTTTTTTTTTTT
    TTTTTTTTTTTT
    TTTTTTTTTTTT
    TTTTTTTTTTTT
    ............
    ............
"""), "badge", "関連の辺: 前提→応用（土台の塗りの上に、枠の積み木）＋文字ラベル", [1, 2])
add("badge-edge-shared-evidence", grid("""
    ..kkkkkk....
    ..kWWWWkk...
    ..kWWWWkWk..
    ..kWWWWkkk..
    ..kWTTTTWk..
    ..kWWWWWWk..
    ..kWTTTTWk..
    ..kWWWWWWk..
    ..kWTTTWWk..
    ..kWWWWWWk..
    ..kkkkkkkk..
    ............
"""), "badge", "関連の辺: 根拠の共有（出典の紙）＋文字ラベル", [1, 2])


def edge_shared_entity():
    import math
    c = Canvas(12, 12)
    a, b, r = (3.8, 5.5), (7.2, 5.5), 3.9
    for y in range(12):
        for x in range(12):
            da = math.hypot(x - a[0], y - a[1])
            db = math.hypot(x - b[0], y - b[1])
            if da <= r and db <= r:
                c.set(x, y, "s")
    c.ring(a[0], a[1], r, "T", 1.1)
    c.ring(b[0], b[1], r, "d", 1.1)
    return c


add("badge-edge-shared-entity", edge_shared_entity(), "badge", "関連の辺: 実体の共有（重なる 2 つの輪）＋文字ラベル", [1, 2])

# ---------------------------------------------------------------- warnings ---
add("badge-warning-harm", grid("""
    ............
    .....RR.....
    ....RRRR....
    ....RWWR....
    ...RRWWRR...
    ...RRWWRR...
    ..RRRWWRRR..
    ..RRRRRRRR..
    .RRRRWWRRRR.
    .RRRRWWRRRR.
    RRRRRRRRRRRR
    RRRRRRRRRRRR
"""), "warning", "害・警告（重大な副作用、ゲート関連の注意）。赤は警告専用。文字ラベル必須", [1, 2])
add("badge-warning-gap", grid("""
    ............
    .....RR.....
    ....RrrR....
    ....RrrR....
    ...RrRRrR...
    ...RrRRrR...
    ..RrrRRrrR..
    ..RrrrrrrR..
    .RrrrRRrrrR.
    .RrrrRRrrrR.
    RrrrrrrrrrrR
    RRRRRRRRRRRR
"""), "warning", "害の情報不足（淡色の三角＋！。害は塗りの三角）。赤は警告専用。文字ラベル必須", [1, 2])


def warning_contra():
    c = Canvas(12, 12)
    c.disc(5.5, 5.5, 5.8, "R")
    c.rect(2, 5, 9, 6, "W")
    return c


add("badge-warning-contraindication", warning_contra(), "warning", "禁忌（赤い円に白の横棒）。赤は警告専用。文字ラベル必須", [1, 2])


# =============================================================================
# Decorative motifs
# =============================================================================

def motif_header_strip():
    c = Canvas(32, 8)
    c.line(0, 5, 31, 5, "p")
    c.line(4, 5, 7, 2, "t")
    c.line(7, 2, 13, 2, "t")
    via(c, 15, 2, ring="d")
    c.set(14, 2, "t")
    via(c, 25, 5, ring="t")
    c.line(19, 5, 21, 7, "s")
    c.set(22, 7, "s")
    return c


def motif_divider():
    c = Canvas(64, 7)
    # traces fading outward from a small centre chip
    for x in range(4, 60):
        dist = abs(x - 31.5)
        col = "d" if dist < 10 else ("t" if dist < 20 else "s")
        c.set(x, 3, col)
    via(c, 3, 3, ring="p")
    via(c, 60, 3, ring="p")
    c.rect(28, 1, 35, 5, "T")
    for x in range(28, 36):
        c.set(x, 1, "d")
        c.set(x, 5, "K")
    for x, y in ((28, 1), (35, 1), (28, 5), (35, 5)):
        c.set(x, y, ".")
    c.rect(31, 2, 32, 4, "W")
    c.rect(30, 3, 33, 3, "W")
    return c


def motif_board_tile():
    c = Canvas(16, 16, fill="B")
    # traces in trace-soft (was white: nearly invisible on #FAFCFC at x1)
    c.line(0, 4, 4, 4, "s")
    c.line(5, 5, 7, 7, "s")
    c.line(8, 7, 10, 7, "s")
    c.line(11, 6, 13, 4, "s")
    c.line(14, 4, 15, 4, "s")
    c.line(2, 0, 2, 15, "s")
    c.line(9, 8, 9, 10, "s")
    via(c, 9, 12, ring="p", hole="W")
    c.set(13, 13, "p")
    return c


add("motif-header-strip", motif_header_strip(), "motif", "ヘッダー下の細帯。横方向に繰り返し（background-repeat: repeat-x）", [1, 2])
add("motif-divider", motif_divider(), "motif", "節の区切り飾り（中央配置、本文領域の外）", [1, 2])
add("motif-board-tile", motif_board_tile(), "motif", "基板の地紋タイル（縦横繰り返し。フッター・空状態の背景など、本文の下には敷かない）", [1, 2])


# =============================================================================
# Empty-state illustrations 64x48
# =============================================================================

def board(c: Canvas, x0=3, y0=12, x1=60, y1=45):
    c.panel(x0, y0, x1, y1, "B", "p")
    # faint white traces on the board
    c.line(x0 + 1, y0 + 8, x0 + 12, y0 + 8, "W")
    c.line(x0 + 12, y0 + 8, x0 + 16, y0 + 12, "W")
    c.line(x0 + 16, y0 + 12, x1 - 1, y0 + 12, "W")
    c.line(x0 + 1, y1 - 7, x1 - 18, y1 - 7, "W")
    c.line(x1 - 18, y1 - 7, x1 - 14, y1 - 11, "W")
    c.line(x1 - 14, y1 - 11, x1 - 1, y1 - 11, "W")
    via(c, x0 + 6, y1 - 3, ring="p")
    via(c, x1 - 6, y0 + 4, ring="p")


def empty_search():
    import math
    c = Canvas(64, 48)
    board(c)
    cx, cy = 26, 21
    # lens
    for y in range(48):
        for x in range(64):
            r = math.hypot(x - cx, y - cy)
            if r <= 9.2:
                c.set(x, y, "W")
    for y in range(48):
        for x in range(64):
            r = math.hypot(x - cx, y - cy)
            a = math.degrees(math.atan2(y - cy, x - cx))
            if 6.0 < r <= 7.0 and -170 < a < -100:
                c.set(x, y, "s")
    # empty result rows inside the lens
    c.dashed_h(20, 32, 19, "p", 2, 2)
    c.dashed_h(20, 30, 23, "p", 2, 2)
    c.ring(cx, cy, 11.2, "K", 2.0)
    # handle
    for i in range(12):
        x, y = 34 + i, 29 + i
        c.set(x, y, "T")
        c.set(x + 1, y, "T")
        c.set(x - 1, y, "d")
        c.set(x, y + 1, "T")
        c.set(x + 1, y + 1, "K")
        c.set(x + 2, y + 1, "K")
    return c


def empty_404():
    c = Canvas(64, 48)
    board(c)
    chip(c, 42, 20, 12, [2, 4, 7, 9], 3)
    for x, yy in ((42, 20), (53, 20), (42, 31), (53, 31)):  # refill rounded-corner cuts with board
        c.set(x, yy, "B")
    y = 28
    # right trace from chip pin into the break
    c.line(27, y, 38, y, "t")
    via(c, 25, y, ring="d", hole="B")
    # left trace, broken and knocked askew
    c.line(5, y, 12, y, "t")
    c.line(12, y, 15, y - 3, "t")
    via(c, 17, y - 4, ring="d", hole="B")
    # loose fragment below the gap
    c.line(18, y + 6, 22, y + 4, "k")
    # sparks
    for (x, yy) in ((21, y - 4), (22, y - 6), (19, y - 7), (23, y - 2)):
        c.set(x, yy, "t")
    c.set(20, y - 2, "s")
    return c


def empty_articles():
    c = Canvas(64, 48)
    board(c)
    x0, y0, x1, y1 = 22, 6, 41, 37
    c.rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, "W")
    c.dashed_h(x0, x1, y0, "k", 2, 2)
    c.dashed_h(x0, x1, y1, "k", 2, 2)
    c.dashed_v(x0, y0, y1, "k", 2, 2)
    c.dashed_v(x1, y0, y1, "k", 2, 2)
    for yy, ln in ((12, 12), (16, 10), (20, 12), (24, 8)):
        c.dashed_h(x0 + 4, x0 + 3 + ln, yy, "p", 2, 2)
    # sockets waiting on the board: traces running to the empty page
    c.line(6, 30, x0 - 2, 30, "t")
    via(c, 5, 30, ring="d")
    c.line(x1 + 2, 30, 57, 30, "t")
    via(c, 58, 30, ring="d")
    # plus pad
    c.rect(27, 25, 36, 34, "t")
    c.frame(27, 25, 36, 34, "d", round_=True)
    for x, yy in ((27, 25), (36, 25), (27, 34), (36, 34)):  # refill rounded-corner cuts with board
        c.set(x, yy, "B")
    c.rect(31, 27, 32, 32, "W")
    c.rect(29, 29, 34, 30, "W")
    return c


add("empty-search", empty_search(), "empty", "空状態: 検索 0 件（文言は HTML 側）", [1, 2])
add("empty-404", empty_404(), "empty", "空状態: 404 ページが見つからない（文言は HTML 側）", [1, 2])
add("empty-articles", empty_articles(), "empty", "空状態: 記事なし（ハブ・一覧が空のとき。文言は HTML 側）", [1, 2])
