# staging 皮の機械検査（生成物）

`design/staging/check_staging.py` が `design/staging/site/` を検査した結果。再実行で上書きされる。

| 項目 | 内容 | 判定 | 失敗数 |
|---|---|---|---|
| (a) | コントラストと警告色の白リスト（R-13-2, R-13-10） | PASS | 0 |
| (b) | 本文領域・図領域にピクセルアートがない（R-13-4、描画後の DOM と計算スタイル） | PASS | 0 |
| (c) | 整数倍・pixelated（R-13-5） | PASS | 0 |
| (d) | バッジは文字ラベルと併記（R-13-7） | PASS | 0 |
| (e) | assets/pixel の合計 ≤ 300KB（R-13-8） | PASS | 0 |
| (f) | 外部 URL なし・HTML 変更なし（R-13-3, D-18, WP-M6-01） | PASS | 0 |

## (a) コントラストと警告色の白リスト（R-13-2, R-13-10）

```
text        pairs= 46 fail=0 min=4.92 (--color-warning / --color-warning-surface)
ui          pairs= 23 fail=0 min=3.90 (--color-border-strong / --color-soft-surface)
decorative  pairs=  5 fail=0 min=1.20 (--color-accent-soft / --color-bg)
scan C:\Users\nekom\Desktop\kokuren_future\sfmh\design\staging\site\assets\sfmh.css: OK
RESULT: PASS
harness check_warning_colors (production gate): OK
badge-warning-* (red PNG) rules outside the warning whitelist: 0
raw color literals in pixel.css: 0
```

## (b) 本文領域・図領域にピクセルアートがない（R-13-4、描画後の DOM と計算スタイル）

```
pages: 44 x widths (1440, 390) = 88 renders; pixel images found: 2088 (on 88 renders); inside forbidden region: 0
forbidden region selectors: `.synopsis-chapter`, `.chapter`, `.module-page`, `.text-block.prose`, `[data-block]`, `.claim`, `.claim-tags`, `.glossary-item > dd`, `q`, `blockquote`, `.item-list`, `.harm`, `.harm-insufficient`, `.caveat-disagree`, `.number-record`, `figure`, `.fig`, `.fig-svg`, `svg`, `table`, `.table-frame`, `.data-table`, `.key-numbers`, `.key-number`, `.fig-alt`, `.fig-note`, `.dx-items`, `canvas`
```

## (c) 整数倍・pixelated（R-13-5）

```
images checked: 2088; non-integer / non-pixelated: 0
```

## (d) バッジは文字ラベルと併記（R-13-7）

```
badge placements checked: 8; without visible text: 0
```

## (e) assets/pixel の合計 ≤ 300KB（R-13-8）

```
assets/pixel: 60 files, 11,085 bytes (budget 300,000)
```

## (f) 外部 URL なし・HTML 変更なし（R-13-3, D-18, WP-M6-01）

```
url() in pixel.css: 44, all `pixel/<name>.png`: True; external resources in CSS/HTML: 0
HTML files: 44, differing from site_repo: 0
```

## 使われたピクセル画像（要素 → アセット → 表示寸法 → 出たページ数）

| 要素 | アセット | 原寸 | background-size | 描画数 |
|---|---|---|---|---|
| `dd::before` | badge-certainty-low.png | 12x12 | 24px 24px | 4 |
| `dd::before` | badge-certainty-moderate.png | 12x12 | 24px 24px | 4 |
| `li` | empty-articles.png | 64x48 | 64px 48px | 2 |
| `a[href$="about/"]::before` | icon-about.png | 16x16 | 16px 16px | 88 |
| `span::before` | icon-calendar.png | 16x16 | 16px 16px | 8 |
| `a.nav-card[href$="dx/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 2 |
| `a.nav-card[href$="effect/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 6 |
| `a.nav-card[href$="gl-compare/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 8 |
| `a.nav-card[href$="harm/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 6 |
| `a.nav-card[href$="history/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 2 |
| `a.nav-card[href$="japan/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 8 |
| `a.nav-card[href$="pico/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 6 |
| `a.nav-card[href$="revisions/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 8 |
| `a.nav-card[href$="sources/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 8 |
| `a.nav-card[href$="test-char/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 2 |
| `a.nav-card[href$="trials/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 6 |
| `a.nav-card[href$="unreached/"]::after` | icon-chevron-right.png | 16x16 | 16px 16px | 8 |
| `li.work-row::after` | icon-chevron-right.png | 16x16 | 16px 16px | 4 |
| `a[href^="http"]::after` | icon-external.png | 16x16 | 16px 16px | 50 |
| `h2::before` | icon-glossary.png | 16x16 | 32px 32px | 8 |
| `span.nav-card__title::before` | icon-history.png | 16x16 | 16px 16px | 2 |
| `a[href=root]::before` | icon-home.png | 16x16 | 16px 16px | 86 |
| `h2::before` | icon-hub.png | 16x16 | 32px 32px | 2 |
| `dt::before` | icon-japan.png | 16x16 | 16px 16px | 8 |
| `span.nav-card__title::before` | icon-japan.png | 16x16 | 16px 16px | 8 |
| `span.ref-jurisdiction::before` | icon-japan.png | 16x16 | 16px 16px | 50 |
| `a[href$="list/1/"]::before` | icon-list.png | 16x16 | 16px 16px | 88 |
| `summary::before` | icon-list.png | 16x16 | 16px 16px | 8 |
| `summary::before` | icon-menu.png | 16x16 | 16px 16px | 88 |
| `h2::before` | icon-method.png | 16x16 | 32px 32px | 8 |
| `h2::before` | icon-new.png | 16x16 | 32px 32px | 2 |
| `h2#sib-h::before` | icon-related.png | 16x16 | 16px 16px | 70 |
| `h2::before` | icon-related.png | 16x16 | 32px 32px | 8 |
| `a[href$="search/"]::before` | icon-search.png | 16x16 | 16px 16px | 88 |
| `input#header-q` | icon-search.png | 16x16 | 16px 16px | 88 |
| `input#search-q` | icon-search.png | 16x16 | 16px 16px | 2 |
| `h2::before` | icon-source.png | 16x16 | 32px 32px | 50 |
| `p::before` | icon-source.png | 16x16 | 16px 16px | 8 |
| `span.nav-card__title::before` | icon-source.png | 16x16 | 16px 16px | 8 |
| `h2::before` | icon-type.png | 16x16 | 32px 32px | 2 |
| `span.nav-card__title::before` | icon-version.png | 16x16 | 16px 16px | 8 |
| `a.site-name[href=root]::before` | logo-header.png | 72x20 | 144px 40px | 88 |
| `footer.site-footer::before` | motif-divider.png | 64x7 | 128px 14px | 88 |
| `section#cards.essence::before` | motif-divider.png | 64x7 | 128px 14px | 8 |
| `section.sibling-pages::before` | motif-divider.png | 64x7 | 128px 14px | 70 |
| `section::before` | motif-divider.png | 64x7 | 128px 14px | 2 |
| `header.site-header` | motif-header-strip.png | 32x8 | 64px 16px | 88 |
| `a[href$="search/?type=cq"]::before` | type-cq.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=criteria"]::before` | type-criteria.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=daily"]::before` | type-daily.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=disease"]::before` | type-disease.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=drug"]::before` | type-drug.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=paper"]::before` | type-paper.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=term"]::before` | type-term.png | 16x16 | 16px 16px | 2 |
| `a[href$="search/?type=test"]::before` | type-test.png | 16x16 | 16px 16px | 2 |

未使用のアセット（28）: badge-certainty-high.png, badge-certainty-none.png, badge-certainty-very-low.png, badge-edge-contrast.png, badge-edge-prerequisite.png, badge-edge-shared-entity.png, badge-edge-shared-evidence.png, badge-edge-successor.png, badge-fresh-latest.png, badge-fresh-newer.png, badge-fresh-unknown.png, badge-japan-conditional.png, badge-japan-direct.png, badge-japan-unapproved.png, badge-japan-unknown.png, badge-warning-contraindication.png, badge-warning-gap.png, badge-warning-harm.png, empty-404.png, empty-search.png, favicon-16.png, favicon-32.png, icon-back-to-top.png, icon-backlink.png, logo-mark.png, logo-square-48.png, motif-board-tile.png, type-provisional.png
