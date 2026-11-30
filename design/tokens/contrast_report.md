# コントラスト検査の結果（生成物）

`check_contrast.py` が `tokens.json`（sfmh-skin-circuit-white v1.0.0）から生成。WCAG 2.x の相対輝度で比を計算し、基準は本文 4.5:1、大きな文字 3:1、UI 部品 3:1。装飾は値だけ載せ、合否を付けない。比は切り捨てずに基準と比べる（表示は小数 2 桁）。

## 要約

| 種別 | 組の数 | 不合格 | 最小の比 | 最小の組 |
|---|---|---|---|---|
| text | 52 | 0 | 4.53 | `--color-warning` / `--color-accent-soft`（読み上げ中のハイライトの中の .num--error） |
| ui | 23 | 0 | 3.90 | `--color-border-strong` / `--color-soft-surface`（淡色面の上のチップ枠） |
| decorative | 5 | 0 | 1.20 | `--color-accent-soft` / `--color-bg`（ホバー面の区別） |

余裕が小さい組（基準との差が text 0.5、large-text 0.3、ui 0.3 未満）:

- `--color-warning` #C62828 / `--color-accent-soft` #BFEFF9 = 4.53（基準 4.5、読み上げ中のハイライトの中の .num--error）
- `--color-accent` #0F6E73 / `--color-accent-soft` #BFEFF9 = 4.84（基準 4.5、読み上げ中のハイライトの中のリンク・引用番号）
- `--color-warning` #C62828 / `--color-warning-surface` #FDECEC = 4.92（基準 4.5、.num--error（警告ボックス内））
- `--color-warning-text` #C62828 / `--color-warning-surface` #FDECEC = 4.92（基準 4.5、警告ボックスの赤い見出し・ラベル）
- `--color-warning` #C62828 / `--color-soft-surface` #E6F4F5 = 4.99（基準 4.5、.num--error（結論ボックス内））

## 全組

| 種別 | 前景 | 背景 | 比 | 基準 | 判定 | 使われる所 |
|---|---|---|---|---|---|---|
| text | `--color-text` #0B2A3A | `--color-bg` #FAFCFC | 14.50 | 4.5:1 | OK | 本文（ページ地） |
| text | `--color-text` #0B2A3A | `--color-surface` #FFFFFF | 14.93 | 4.5:1 | OK | カード・パネル・表の本文 |
| text | `--color-text` #0B2A3A | `--color-soft-surface` #E6F4F5 | 13.24 | 4.5:1 | OK | 結論ボックス・チップ |
| text | `--color-text` #0B2A3A | `--color-surface-raised` #EEF6F8 | 13.63 | 4.5:1 | OK | ボード面の文字 |
| text | `--color-text` #0B2A3A | `--color-accent-soft` #BFEFF9 | 12.04 | 4.5:1 | OK | ホバー中のチップ・カード |
| text | `--color-text` #0B2A3A | `--color-table-head-bg` #E6F4F5 | 13.24 | 4.5:1 | OK | 表の見出しセル |
| text | `--color-text` #0B2A3A | `--color-warning-surface` #FDECEC | 13.07 | 4.5:1 | OK | 警告ボックスの本文 |
| text | `--color-sub` #43606E | `--color-bg` #FAFCFC | 6.50 | 4.5:1 | OK | メタ情報・パンくず |
| text | `--color-sub` #43606E | `--color-surface` #FFFFFF | 6.69 | 4.5:1 | OK | パネル内の補助文字（開示パネル・数値の記録） |
| text | `--color-sub` #43606E | `--color-soft-surface` #E6F4F5 | 5.94 | 4.5:1 | OK | チップの補助文字 |
| text | `--color-sub` #43606E | `--color-surface-raised` #EEF6F8 | 6.11 | 4.5:1 | OK | ボード面の補助文字 |
| text | `--color-sub` #43606E | `--color-warning-surface` #FDECEC | 5.86 | 4.5:1 | OK | 警告ボックス内の出典欄 |
| text | `--color-accent` #0F6E73 | `--color-bg` #FAFCFC | 5.83 | 4.5:1 | OK | 本文リンク |
| text | `--color-accent` #0F6E73 | `--color-surface` #FFFFFF | 6.00 | 4.5:1 | OK | カード内リンク |
| text | `--color-accent` #0F6E73 | `--color-soft-surface` #E6F4F5 | 5.32 | 4.5:1 | OK | 結論ボックス内リンク |
| text | `--color-accent` #0F6E73 | `--color-surface-raised` #EEF6F8 | 5.48 | 4.5:1 | OK | ボード面のリンク |
| text | `--color-accent` #0F6E73 | `--color-table-head-bg` #E6F4F5 | 5.32 | 4.5:1 | OK | 表見出し内リンク |
| text | `--color-accent` #0F6E73 | `--color-warning-surface` #FDECEC | 5.26 | 4.5:1 | OK | 警告ボックス内の出典リンク |
| text | `--color-accent-hover` #0A5559 | `--color-bg` #FAFCFC | 8.30 | 4.5:1 | OK | リンクのホバー |
| text | `--color-accent-hover` #0A5559 | `--color-surface` #FFFFFF | 8.55 | 4.5:1 | OK | リンクのホバー（面） |
| text | `--color-accent-hover` #0A5559 | `--color-soft-surface` #E6F4F5 | 7.58 | 4.5:1 | OK | リンクのホバー（淡色面） |
| text | `--color-accent-hover` #0A5559 | `--color-warning-surface` #FDECEC | 7.48 | 4.5:1 | OK | リンクのホバー（警告面） |
| text | `--color-link-visited` #2B5F78 | `--color-bg` #FAFCFC | 6.77 | 4.5:1 | OK | 訪問済みリンク |
| text | `--color-link-visited` #2B5F78 | `--color-surface` #FFFFFF | 6.97 | 4.5:1 | OK | 訪問済みリンク（面） |
| text | `--color-link-visited` #2B5F78 | `--color-soft-surface` #E6F4F5 | 6.19 | 4.5:1 | OK | 訪問済みリンク（淡色面） |
| text | `--color-link-visited` #2B5F78 | `--color-warning-surface` #FDECEC | 6.11 | 4.5:1 | OK | 訪問済みリンク（警告面） |
| text | `--color-header-text` #0B2A3A | `--color-header-bg` #EEF6F8 | 13.63 | 4.5:1 | OK | ヘッダーのサイト名・ナビ |
| text | `--color-header-text` #0B2A3A | `--color-accent-soft` #BFEFF9 | 12.04 | 4.5:1 | OK | ヘッダーナビのホバー |
| text | `--color-text` #0B2A3A | `--color-surface` #FFFFFF | 14.93 | 4.5:1 | OK | ヘッダー検索欄の入力文字（再掲） |
| text | `--color-footer-text` #43606E | `--color-footer-bg` #EEF6F8 | 6.11 | 4.5:1 | OK | フッター文字・リンク |
| text | `--color-button-text` #FFFFFF | `--color-button-bg` #0F6E73 | 6.00 | 4.5:1 | OK | 主ボタン（検索） |
| text | `--color-button-text` #FFFFFF | `--color-button-hover-bg` #0A5559 | 8.55 | 4.5:1 | OK | 主ボタンのホバー |
| text | `--color-on-accent` #FFFFFF | `--color-accent` #0F6E73 | 6.00 | 4.5:1 | OK | 主色の塗りの上の文字 |
| text | `--color-selection-text` #0B2A3A | `--color-selection-bg` #BFEFF9 | 12.04 | 4.5:1 | OK | 文字選択 |
| text | `--color-text` #0B2A3A | `--color-accent-soft` #BFEFF9 | 12.04 | 4.5:1 | OK | 読み上げ中のハイライト（.tts-current、--tts-highlight-bg）の本文 |
| text | `--color-sub` #43606E | `--color-accent-soft` #BFEFF9 | 5.40 | 4.5:1 | OK | 読み上げ中のハイライトの補助文字 |
| text | `--color-accent` #0F6E73 | `--color-accent-soft` #BFEFF9 | 4.84 | 4.5:1 | OK | 読み上げ中のハイライトの中のリンク・引用番号 |
| text | `--color-accent-hover` #0A5559 | `--color-accent-soft` #BFEFF9 | 6.89 | 4.5:1 | OK | 読み上げ中のハイライトの中のリンクのホバー |
| text | `--color-link-visited` #2B5F78 | `--color-accent-soft` #BFEFF9 | 5.62 | 4.5:1 | OK | 読み上げ中のハイライトの中の訪問済みリンク |
| text | `--color-warning` #C62828 | `--color-accent-soft` #BFEFF9 | 4.53 | 4.5:1 | OK | 読み上げ中のハイライトの中の .num--error |
| text | `--color-warning` #C62828 | `--color-bg` #FAFCFC | 5.46 | 4.5:1 | OK | .num--error（誤り数値） |
| text | `--color-warning` #C62828 | `--color-surface` #FFFFFF | 5.62 | 4.5:1 | OK | .num--error（面の上） |
| text | `--color-warning` #C62828 | `--color-soft-surface` #E6F4F5 | 4.99 | 4.5:1 | OK | .num--error（結論ボックス内） |
| text | `--color-warning` #C62828 | `--color-warning-surface` #FDECEC | 4.92 | 4.5:1 | OK | .num--error（警告ボックス内） |
| text | `--color-warning-text` #C62828 | `--color-warning-surface` #FDECEC | 4.92 | 4.5:1 | OK | 警告ボックスの赤い見出し・ラベル |
| text | `--badge-cert-high-fg` #FFFFFF | `--badge-cert-high-bg` #0F6E73 | 6.00 | 4.5:1 | OK | 確実性『高』 |
| text | `--badge-cert-moderate-fg` #0B2A3A | `--badge-cert-moderate-bg` #BFEFF9 | 12.04 | 4.5:1 | OK | 確実性『中』 |
| text | `--badge-cert-low-fg` #0B2A3A | `--badge-cert-low-bg` #E6F4F5 | 13.24 | 4.5:1 | OK | 確実性『低』 |
| text | `--badge-cert-verylow-fg` #43606E | `--badge-cert-verylow-bg` #FFFFFF | 6.69 | 4.5:1 | OK | 確実性『非常に低』 |
| text | `--badge-cert-unrated-fg` #43606E | `--badge-cert-unrated-bg` #EEF6F8 | 6.11 | 4.5:1 | OK | 確実性『評価なし』 |
| text | `--badge-japan-fg` #0B2A3A | `--badge-japan-bg` #E6F4F5 | 13.24 | 4.5:1 | OK | 日本適用 |
| text | `--badge-fresh-fg` #0B2A3A | `--badge-fresh-bg` #EEF6F8 | 13.63 | 4.5:1 | OK | 鮮度 |
| ui | `--color-border-strong` #5E7D8A | `--color-bg` #FAFCFC | 4.27 | 3.0:1 | OK | ボタン・入力欄の枠（ページ地） |
| ui | `--color-border-strong` #5E7D8A | `--color-surface` #FFFFFF | 4.40 | 3.0:1 | OK | 入力欄の枠（面） |
| ui | `--color-border-strong` #5E7D8A | `--color-header-bg` #EEF6F8 | 4.01 | 3.0:1 | OK | ヘッダーの検索欄・メニューの枠 |
| ui | `--color-border-strong` #5E7D8A | `--color-soft-surface` #E6F4F5 | 3.90 | 3.0:1 | OK | 淡色面の上のチップ枠 |
| ui | `--color-accent` #0F6E73 | `--color-bg` #FAFCFC | 5.83 | 3.0:1 | OK | 結論ボックス・日本適用ボックスの枠、チェックボックス |
| ui | `--color-accent` #0F6E73 | `--color-soft-surface` #E6F4F5 | 5.32 | 3.0:1 | OK | 結論ボックスの枠（内側） |
| ui | `--color-focus` #0F6E73 | `--color-bg` #FAFCFC | 5.83 | 3.0:1 | OK | フォーカスリング（ページ地） |
| ui | `--color-focus` #0F6E73 | `--color-surface` #FFFFFF | 6.00 | 3.0:1 | OK | フォーカスリング（面） |
| ui | `--color-focus` #0F6E73 | `--color-soft-surface` #E6F4F5 | 5.32 | 3.0:1 | OK | フォーカスリング（淡色面） |
| ui | `--color-focus` #0F6E73 | `--color-header-bg` #EEF6F8 | 5.48 | 3.0:1 | OK | フォーカスリング（ヘッダー） |
| ui | `--color-focus` #0F6E73 | `--color-footer-bg` #EEF6F8 | 5.48 | 3.0:1 | OK | フォーカスリング（フッター） |
| ui | `--color-focus` #0F6E73 | `--color-accent-soft` #BFEFF9 | 4.84 | 3.0:1 | OK | フォーカスリング（ホバー面） |
| ui | `--color-focus` #0F6E73 | `--color-warning-surface` #FDECEC | 5.26 | 3.0:1 | OK | フォーカスリング（警告面） |
| ui | `--color-warning` #C62828 | `--color-bg` #FAFCFC | 5.46 | 3.0:1 | OK | 警告部品の左罫（ページ地側） |
| ui | `--color-warning` #C62828 | `--color-surface` #FFFFFF | 5.62 | 3.0:1 | OK | 警告部品の左罫（面） |
| ui | `--color-warning` #C62828 | `--color-warning-surface` #FDECEC | 4.92 | 3.0:1 | OK | 警告部品の左罫（淡色面側） |
| ui | `--badge-cert-moderate-line` #0A86A8 | `--color-bg` #FAFCFC | 4.09 | 3.0:1 | OK | 確実性『中』の枠（ページ地） |
| ui | `--badge-cert-moderate-line` #0A86A8 | `--color-surface` #FFFFFF | 4.21 | 3.0:1 | OK | 確実性『中』の枠（面） |
| ui | `--badge-line` #5E7D8A | `--color-bg` #FAFCFC | 4.27 | 3.0:1 | OK | バッジ枠（ページ地） |
| ui | `--badge-line` #5E7D8A | `--color-surface` #FFFFFF | 4.40 | 3.0:1 | OK | バッジ枠（面） |
| ui | `--badge-line` #5E7D8A | `--color-soft-surface` #E6F4F5 | 3.90 | 3.0:1 | OK | バッジ枠（結論ボックス内） |
| ui | `--badge-japan-line` #0F6E73 | `--color-bg` #FAFCFC | 5.83 | 3.0:1 | OK | 日本適用バッジの枠 |
| ui | `--badge-cert-high-bg` #0F6E73 | `--color-bg` #FAFCFC | 5.83 | 3.0:1 | OK | 確実性『高』の塗りの輪郭 |
| decorative | `--color-border` #B9DDE6 | `--color-bg` #FAFCFC | 1.40 | — | 参考 | カード枠・章の区切り |
| decorative | `--color-border` #B9DDE6 | `--color-surface` #FFFFFF | 1.44 | — | 参考 | 表の罫・パネル枠 |
| decorative | `--color-accent-bright` #19C3E6 | `--color-header-bg` #EEF6F8 | 1.92 | — | 参考 | ヘッダー下の配線 |
| decorative | `--color-header-line` #19C3E6 | `--color-bg` #FAFCFC | 2.04 | — | 参考 | ヘッダー下の配線（ページ地側） |
| decorative | `--color-accent-soft` #BFEFF9 | `--color-bg` #FAFCFC | 1.20 | — | 参考 | ホバー面の区別 |

## トークン定義の検査

- OK（全値が #RRGGBB、パレットまたは記録済みの追加色、警告色は固定値のまま）

## 警告色の白リスト検査

白リスト: `.warning`、`.harm`、`.harm-box`、`.contraindication`、`.severe-harm`、`.harm-insufficient`、`.gate-warning`、`.safety-warning`、`.num--error`

- `skin.css`: OK
- `pixel.css`: OK

## 結論

合格（不合格 0 件）
