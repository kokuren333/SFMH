---
name: contract-writing
description: SFSH・SFMH の書き方を writing_skills の writing スキルにつなぐ接続の契約。従う版と適用する部分、優先順位、各条の拘束力（遵守事項か推奨か）、ハーネス共通の具体 CW-1〜CW-4、両ハーネスに共通する値、旧条番号（W-n）と新しい名前の対応を定める。SFSH・SFMH で読者に見える本文を書く・直す・査読するとき、また執筆・査読プロンプトやレンダラ（ページの構成・表・引用表示）を変える前に読む。書き方の方法の本文は writing スキルにあるので、必ず writing スキルとセットで読む。
---

# ライティングの接続の契約（共通）

本書は、SFSH と SFMH が書き方について何に従うかを定める接続の契約である。書き方の方法の本文は持たない。方法は writing_skills の `writing` スキルにあり、本書はその条を名前で参照する。

- 適用対象: SFSH と SFMH の全エージェント（統括・実働・執筆・査読）。読者に見える文章と、その文章を生む仕組み（執筆・査読プロンプト、テンプレート、レンダラ）の両方に適用する。
- 併読: 事実の扱いは `contract-facts`、査読と公開停止の線は `contract-review-gate`、ハーネス固有の具体値は `contract-sfsh`／`contract-sfmh`。
- 各条の末尾の〔 〕は根拠。「SFSH A10」は `sfsh/BRIEF.md` の AMENDMENT 10、「SFMH D-68」は `sfmh/LEDGER.md` の決定を指す。「G2 の n」「G3 の n」は `harness_contracts/G2_G3_ANSWERS.md` の項（本人指示 2026-11-28 03:09「fableのおすすめで」による確定）を指す。

## 1. 位置づけと読み方

1. 本書と writing_skills の `writing` スキル（版 0.2.0）をセットで読む。どちらか一方だけでは足りない。本書は「どの条に、どの強さで、どの値で従うか」を、`writing` スキルは「どう書くか」を持つ。
2. `writing` スキルの置き場所:
   - 各プロジェクトの写し: `.claude/skills/writing/SKILL.md`（参照ファイルは同じフォルダの `references/`）。
   - 正本: `kokuren_future/writing_skills/`（スキル本体は `writing_skills/skills/writing/`）。写しを直接直してはならない。誤りに気づいたら台帳に「契約の修正要望」として書く（DESIGN.md §4.5 の 4）。
3. 読む順: 本書の 2〜4 節（版・優先順位・拘束力）→ `writing` スキルの SKILL.md（共通核）→ 種別と言語に応じた参照ファイル → 本書の 5〜6 節（CW-1〜CW-4、共通の値）→ 固有契約の「値の受け口に渡す値（writing_skills v0.2.0 向け）」の節。
4. 旧条番号（`contract-writing` W-n、P-Wn）は、9 節の対応表で新しい名前に読み替える。0.2.0 で、他の契約 4 本の本文の旧番号は新しい名前に直した。旧番号が残るのは、〔 〕の中の根拠の写し、「旧」と明記した引用、および DESIGN.md などの記録である。

## 2. 従う writing_skills の版と、適用する部分

- 版: writing_skills **0.2.0**（0.1.0 で移した条の文面は変えず、G2 の 1 で採った調査知見の条と、G2 の 5・6 の本人決定の条を足した版）。条の本文（`skills/writing/`）は 0.2.0 のまま変わっていない。0.3.0 で実行時の断片と小さな試験を足し、0.3.1 で断片の文言を直し、0.3.2 で `core-hedge-levels` の例（受け身で確からしさや出どころをぼかす形）と、それを受ける断片の文言を足した（10 節。条の本文は変えていない）。0.4.0 で英語の作法の 6 条（`references/lang-en.md`）、値の受け口の英語の 1 行、`core-hedge-levels` の英語の例、英語の断片 3 枚を足した（WS-8。共通核・種別・日本語の条の本文と日本語の断片は変えていない）。日本語の断片は SFSH（WS-5）と SFMH（WS-6）に配線済みである。版の正本は `writing_skills/VERSION.json`。読んだ版は台帳の最初のチェックポイントに書く（DESIGN.md §4.3）。
- 適用する部分:

| 部分 | 適用 | 条の名前 |
|---|---|---|
| 共通核（SKILL.md） | 19 条すべて。種別・言語によらない | 0.1.0 からの 6 条: `core-subject`、`core-interpretation`、`core-entry`、`core-prose`、`core-citation-display`、`core-no-process`。0.2.0 で新設の 13 条: `core-plan`、`core-grading`、`core-cut`、`core-headings`、`core-connect`、`core-details-later`、`core-maker-info-after`、`core-weight`、`core-reader`、`core-hedge-levels`、`core-numbers`、`core-lead-count`、`core-paragraph` |
| 種別: ストーリー仕立て（`references/story.md`） | 種別が物語のとき。8 条 | `story-style`、`story-shape`、`story-event-reaction`、`story-characters`、`story-time-markers`、`story-turning-points`、`story-breaks`、`story-plain` |
| 種別: 教科書仕立て（`references/textbook.md`） | 種別が物語以外のとき。9 条 | `textbook-style`、`textbook-chapter-lead`、`textbook-lead-first`、`textbook-one-thread`、`textbook-misconception`、`textbook-examples`、`textbook-recall`、`textbook-close`、`textbook-self-reference` |
| 視覚的構造化（`references/visual.md`） | 種別によらない。6 条 | `visual-tables`、`visual-emphasis`、`visual-alternatives`、`visual-mobile-width`、`visual-callouts`、`visual-figures-support` |
| 言語: 日本語（`references/lang-ja.md`） | 出力言語が日本語のとき。4 条 | `ja-sentence-ending`、`ja-one-point`、`ja-headings`、`ja-emphasis-marks` |
| 例（`references/examples.md`） | 共通核の条の理解のため。単独の条ではない | `ex-subject` と、共通核の各条の例（見出しは `ex-` に条の名前から `core-` を除いた部分を続けたもの。例: `core-plan` の例は `ex-plan`） |

- 種別の値は固有契約が渡す（SFSH は `contract-sfsh` S-1・S-2、SFMH は `contract-sfmh` M-3）。SFSH の mixed は `contract-sfsh` S-2 の 3 に従い、両系統を併記する。
- 言語: 当面は日本語（ja）だけを適用する。英語の作法（`references/lang-en.md` の `en-tense`、`en-names`、`en-terms`、`en-numbers`、`en-headings`、`en-paragraph`）と英語の断片は writing_skills 0.4.0 にあるが、両ハーネスには適用しない。英語で書く仕様（英語の読み手の想定、数字の書き方と F-4 の関係、人名の順、時制と見出しの大文字の使い方の値）は、WS-8 の試作（`harness_contracts/WS8_STATE.md`）を材料に本人が決める（G3 の 6）。

## 3. 優先順位

1. 指示が食い違うときは、次の順で上のものに従う。

   **本人の新しい指示 ＞ ハーネスの契約 ＞ writing_skills の方法 ＞ 既存プロンプトの文言**

   - 「ハーネスの契約」は、事実の扱い・権利・領域の制約を定める契約である。`contract-facts`、`contract-review-gate`、`contract-sfsh`／`contract-sfmh`、および本書（CW-1〜CW-4、拘束力、共通の値）を含む。
   - 「writing_skills の方法」は、`writing` スキルの SKILL.md と参照ファイルの条である。
2. **契約の値が writing_skills の既定に優先する。** `writing` スキルが値の受け口に既定を書いていても、本書 6 節または固有契約の「値の受け口に渡す値」の節に値があれば、その値に従う。
3. **事実の規則が書き方に優先する。** 書き方の条（分かりやすさ、体験感、文の流れ）と `contract-facts` の条（素材にないことを足さない、数字は原文どおり、表現を写さない）が衝突しうるときは、事実の規則に従い、書き方はその範囲の中で工夫する。
4. ハーネスの契約どうしの食い違い（本書と固有契約など）を見つけたら、勝手にどちらかを選ばず、台帳に記録して統括に報告する（`contract-review-gate` G-9）。
5. 本書または `writing` スキルと既存のプロンプト・テンプレートが食い違う場合は、プロンプトの側を直す対象として統括に報告する。統括は成果物ではなく仕組みの側を直す（例: `contract-sfsh` S-4 の 2）。

〔1 の順は `RESEARCH_PLAN.md` §6.2 と `WRITING_SKILLS_DESIGN.md` §2.2。2・3 は同 §2.1 の 1（設計側の提案、G3 の 3 で採用）。5 は旧ドラフトの優先順位の節の後段〕

## 4. 拘束力

本人（発注者）の決定と差し戻しから切り出した条は遵守事項であり、努力目標ではない。本人の採否が出ていない条は推奨として扱う。`writing` スキルには条の文面だけがあり、拘束力は本書が定める（WS12_STATE の CP-0「統括が先に決めたこと」5）。

調査知見の条は G2 の 1（2026-11-28）で採られた。違反は修復の対象で、公開は止めない（`contract-review-gate` G-1）。例外として `textbook-recall` は推奨とする（表の当該行）。共通項の番号（C-nn）の 1 行要約は `writing_skills/EVIDENCE.md` にある（WS3_STATE の CP-0「統括が先に決めたこと」4）。

| 条の名前 | 拘束力 | 根拠 |
|---|---|---|
| `story-style` | 遵守事項 | 旧 W-1 の 1 と「ストーリー仕立て」の定義。原文どおり |
| `textbook-style` | 遵守事項 | 旧 W-1 の 2 と「教科書仕立て」の定義。原文どおり |
| `core-subject` | 遵守事項 | 旧 W-2 の 1〜3。原文どおり。範囲は現行条文のまま〔G2 の 6（2026-11-28）〕 |
| `core-interpretation` | 遵守事項 | 旧 W-3。原文どおり |
| `core-entry` | 遵守事項 | 旧 W-4。原文どおり |
| `core-prose` | 遵守事項 | 旧 W-5。原文どおり |
| `visual-tables` | 遵守事項 | 旧 W-6。原文どおり |
| `core-citation-display` | 遵守事項 | 旧 W-7 の 1。原文どおり |
| `CW-1`〜`CW-4` | 遵守事項 | 旧 W-1 の 3、W-2 の 4・5、W-7 の 2。原文どおり（CW-2・CW-3 の根拠の扱いは 5 節の注記） |
| `core-no-process` | 遵守事項 | 旧 P-W1（設計側の提案）を本人が採った〔G2 の 6（2026-11-28）「P-W1（制作過程を書かない）は採る」〕 |
| `ja-sentence-ending` | 遵守事項 | 旧 P-W2。そろえる値＝です・ます を本人が決めた〔G2 の 9（2026-11-28）「文末：です・ます を基調とする」〕。値は 6 節 |
| `textbook-chapter-lead` | 推奨 | 旧 P-W3。G2 で明示の採否がない〔SFMH D-68 (6) の統括判断〕 |
| `core-plan` | 遵守事項 | 新設。調査知見 C-02・C-11〔G2 の 1〕 |
| `core-grading` | 遵守事項 | 新設。調査知見 C-03〔G2 の 1〕 |
| `core-cut` | 遵守事項 | 新設。調査知見 C-04〔G2 の 1〕 |
| `core-headings` | 遵守事項 | 新設。調査知見 C-06〔G2 の 1〕 |
| `core-connect` | 遵守事項 | 新設。調査知見 C-07〔G2 の 1〕。つながりの明示を既定とする向きは〔G2 の 2（X-05）〕 |
| `core-details-later` | 遵守事項 | 新設。調査知見 C-08〔G2 の 1〕 |
| `core-maker-info-after` | 遵守事項 | 新設。調査知見 C-09〔G2 の 1〕 |
| `core-weight` | 遵守事項 | 新設。調査知見 C-10〔G2 の 1〕 |
| `core-reader` | 遵守事項 | 新設。調査知見 C-12〔G2 の 1〕 |
| `core-hedge-levels` | 遵守事項 | 新設。調査知見 C-13〔G2 の 1〕 |
| `core-numbers` | 遵守事項 | 新設。調査知見 C-14〔G2 の 1〕 |
| `core-lead-count` | 遵守事項 | 新設。調査知見 C-43〔G2 の 1〕 |
| `core-paragraph` | 遵守事項 | 新設。調査知見 C-45〔G2 の 1〕 |
| `story-shape` | 遵守事項 | 新設。調査知見 C-20（C-27 は理由に使う）〔G2 の 1〕 |
| `story-event-reaction` | 遵守事項 | 新設。調査知見 C-21〔G2 の 1〕 |
| `story-characters` | 遵守事項 | 新設。調査知見 C-22〔G2 の 1〕 |
| `story-time-markers` | 遵守事項 | 新設。調査知見 C-23〔G2 の 1〕 |
| `story-turning-points` | 遵守事項 | 新設。調査知見 C-24〔G2 の 1〕 |
| `story-breaks` | 遵守事項 | 新設。調査知見 C-25〔G2 の 1〕 |
| `story-plain` | 遵守事項 | 新設。調査知見 C-26〔G2 の 1〕 |
| `textbook-lead-first` | 遵守事項 | 新設。調査知見 C-01・C-32（C-50 は理由に使う）〔G2 の 1〕 |
| `textbook-one-thread` | 遵守事項 | 新設。本人決定〔G2 の 5（2026-11-28）〕 |
| `textbook-misconception` | 遵守事項 | 新設。調査知見 C-30〔G2 の 1〕 |
| `textbook-examples` | 遵守事項 | 新設。調査知見 C-31〔G2 の 1〕 |
| `textbook-recall` | 推奨 | 新設。調査知見 C-34〔G2 の 1〕。新しい部品を要する場合は見た目の刷新に回す〔G3 の 8〕 |
| `textbook-close` | 遵守事項 | 新設。調査知見 C-35〔G2 の 1〕 |
| `textbook-self-reference` | 遵守事項 | 新設。本人決定〔G2 の 6 の後段（2026-11-28）〕。許す範囲は調査知見 C-35 と `textbook-chapter-lead` |
| `visual-emphasis` | 遵守事項 | 新設。調査知見 C-05〔G2 の 1〕 |
| `visual-alternatives` | 遵守事項 | 新設。調査知見 C-40〔G2 の 1〕 |
| `visual-mobile-width` | 遵守事項 | 新設。調査知見 C-41〔G2 の 1〕 |
| `visual-callouts` | 遵守事項 | 新設。調査知見 C-42〔G2 の 1〕。G2 の 10 の一般形 |
| `visual-figures-support` | 遵守事項 | 新設。調査知見 C-44〔G2 の 1〕 |
| `ja-one-point` | 遵守事項 | 新設。調査知見 C-47〔G2 の 1〕 |
| `ja-headings` | 遵守事項 | 新設。調査知見 C-51〔G2 の 1〕 |
| `ja-emphasis-marks` | 遵守事項 | 新設。調査知見 C-51〔G2 の 1〕 |
| `ex-subject` | （例） | `core-subject` の書き換えの例。単独の条ではない |
| 共通核の新しい条の例（`ex-plan` など） | （例） | 各条の書き換えの例。単独の条ではない。拘束力は例の対象の条に従う |

## 5. ハーネス共通の具体（CW-1〜CW-4）

方法ではなく、両ハーネスの仕組み（種別の判定、節ラベルによる区分、データ側の根拠の対応づけ）に依存する具体である。`writing` スキルには置かず、本書が本文を持つ。

### CW-1 種別が決まる前に物語として書かない

種別が決まっていない対象を、物語とみなして書き始めてはならない（種別の判定は `contract-sfsh` S-1）。

〔本人指示 2026-11-27 23:31 の 1。「最初期の分け方」〕

### CW-2 区分は節ラベルで示す

区分（その節が「本の主張」なのか「確かめられた事実」なのか）は、文ごとの帰属表現ではなく、節の見出し・ラベルで示す。主張を事実として断定してはならない点は `contract-facts` F-5 に従う。

〔4 は根拠なし（設計側の提案）。A17 条項 5 の分離提示と本人指示 3 を両立させるための具体化。DESIGN.md「要本人判断」1〕

### CW-3 出どころ自体が事実である場合の例外

「誰が言ったか」自体が伝えるべき事実である場合（批評家の批判の帰属、どの国・どの版のガイドラインの推奨か）は、その出どころを書いてよい。その場合も、出どころの解説ではなく内容を中心に書く。

〔5 は根拠なし（設計側の提案）。SFSH A17 条項 2-⑦・SFMH BRIEF §4「日本基準」と本人指示 3 の境界。DESIGN.md「要本人判断」2〕

### CW-4 引用番号を手で書かない

執筆者は、機械が付ける引用番号や管轄タグを本文に手で書いてはならない。どの文がどの根拠に基づくかは、データ側の対応づけで正確に渡さなければならない（`contract-facts` F-8）。

〔SFMH `FEEDBACK_STYLE_20261127.md`（本人の言葉「引用マーカーも振りすぎで、逆に見づらい」、確定仕様 3）、SFSH `AMENDMENT_18_REQUEST.md`（「ソースリンク逐一表示形式は重いのでやめてほしい」）、SFMH D-54・D-68〕

注記:
- 各条の文面と〔 〕は旧ドラフトの該当項の写しである。〔 〕の中の「4」「5」は旧番号（W-2 の 4・5）を指す。
- CW-2・CW-3 は、旧ドラフトで W-2 の項として置かれていたとおり遵守事項として扱う。根拠は〔 〕のとおり設計側の提案で、DESIGN.md「要本人判断」1・2 への本人の個別の回答は記録されていない。G2 の 6 は W-2 の範囲を「現行条文のまま」とした。

## 6. 両ハーネスに共通する値

`writing` スキルの値の受け口のうち、両ハーネスで同じ値を渡すもの。

| 受け口 | 値 | 根拠 |
|---|---|---|
| 文末（`ja-sentence-ending` がそろえる先） | です・ます を基調とする | 〔G2 の 9（2026-11-28）。旧 P-W2 の現行実装値（SFSH 要件書 3.2、SFMH `write_article.v4`）と同じ〕 |
| 出力言語 | 既定は日本語。1 回の執筆に 1 つの出力言語を渡す（日英同時の出力は前提にしない） | 〔G3 の 6（2026-11-28）。`WRITING_SKILLS_DESIGN.md` §5.3 の 1〕 |

それ以外の受け口（読み手の水準と目的、種別、用語の説明の置き方と語数の上限、数字の書き方、格下げできないものの一覧、核の数・強調の量・字数の目安、入口のページの範囲、出典表示の集約の単位）の値は、各固有契約の「値の受け口に渡す値（writing_skills v0.2.0 向け）」の節を見よ。数字の書き方は `contract-facts` F-4 が正本である。固有契約で「未設定」とされた受け口に、エージェントが値を作ってはならない（`contract-review-gate` G-9）。

`writing` スキル 0.2.0 の受け口の既定は、文末の行が「既定を持たない。接続の契約が共通の値として渡す」、ほかの行が「未設定」（値を作らず、呼び出し側に確かめることを指す。表の前書きで 1 回だけ定義している）である。文末の値は上の表が渡す。

## 7. 違反時の扱い

- 執筆者は、提出前に次の条を自分で点検する。
  - 共通核: `core-subject`、`core-interpretation`、`core-entry`、`core-prose`、`core-citation-display`、`core-no-process`、`core-plan`、`core-grading`、`core-cut`、`core-headings`、`core-connect`、`core-details-later`、`core-maker-info-after`、`core-weight`、`core-reader`、`core-hedge-levels`、`core-numbers`、`core-lead-count`、`core-paragraph`。
  - 種別: 物語なら `story-style`、`story-shape`、`story-event-reaction`、`story-characters`、`story-time-markers`、`story-turning-points`、`story-breaks`、`story-plain`。物語以外なら `textbook-style`、`textbook-lead-first`、`textbook-one-thread`、`textbook-misconception`、`textbook-examples`、`textbook-close`、`textbook-self-reference`（`textbook-chapter-lead`・`textbook-recall` は推奨として点検してよい）。
  - 視覚的構造化: `visual-tables`、`visual-emphasis`、`visual-alternatives`、`visual-mobile-width`、`visual-callouts`、`visual-figures-support`。
  - 言語（日本語）: `ja-sentence-ending`（値は 6 節）、`ja-one-point`、`ja-headings`、`ja-emphasis-marks`。
  - 本書の具体: `CW-1`〜`CW-4`。
- 査読者は違反を指摘する。文体・構成の違反は修復の対象であり、それだけで公開を止める理由にはしない（`contract-review-gate` G-1・G-2）。
- 統括は、契約と食い違うプロンプト・テンプレートを見つけたら、成果物ではなく仕組みの側を直す。

〔旧ドラフトの「違反時の扱い」の節。点検の対象を新しい名前に読み替え、本人が採った `core-no-process`・`ja-sentence-ending` を加えた。0.2.0 で、G2 の 1・5・6 による新しい条を加えた〕

## 8. 台帳の決定と writing_skills の条の対応

各条の根拠は旧ドラフトの〔 〕の写しである。〔 〕の後ろに、本書で加えた本人決定を記す。0.2.0 で新設した条は旧条がないので旧条の欄を「新設」とし、根拠に本人決定と、採った調査知見の共通項の番号（C-nn）を記す。反映しなかった共通項（C-27・C-33・C-36・C-46・C-50・C-52。うち C-27・C-50 は理由にだけ使う）とその理由は `writing_skills/EVIDENCE.md` にある。

| 条の名前 | 旧条 | 根拠 |
|---|---|---|
| `story-style` | W-1 の 1、「ストーリー仕立て」の定義 | 〔本人指示 2026-11-27 23:31 の 1。「最初期の分け方」〕〔SFSH A11（参照構成と仕様 1〜4）〕 |
| `textbook-style` | W-1 の 2、「教科書仕立て」の定義 | 〔本人指示 2026-11-27 23:31 の 1。「最初期の分け方」〕〔SFMH `FEEDBACK_STYLE_20261127.md` 本人の言葉「教科書調にしてほしい」と確定仕様 1、SFSH `AMENDMENT_18_REQUEST.md`〕 |
| `core-subject` | W-2 の 1〜3 | 〔本人指示 2026-11-27 23:31 の 3〕。範囲は現行条文のまま〔G2 の 6〕 |
| `ex-subject` | W-2 の書き換えの例 | 〔本人指示 2026-11-27 23:31 の 3〕 |
| `core-interpretation` | W-3 の 1〜3 | 〔本人指示 2026-11-27 23:31 の 3（例外規定）、SFSH A11 仕様 4、SFSH A17 条項 5、SFSH BRIEF §3.5「確定した設定、一般的な解釈、ファンの考察を明確に分離する」〕 |
| `core-entry` | W-4 の 1〜3 の原則 | 〔SFMH `FEEDBACK_STYLE_20261127.md` 確定仕様 1、SFMH BRIEF §5「トップページ完結」、SFSH A11（「これを読むだけで物語全体が分かるページがない」）、SFSH A10-3、SFSH `AMENDMENT_18_REQUEST.md`〕 |
| `core-prose` | W-5 の 1〜3 | 〔SFSH A10-3（執筆仕様 v2）、SFSH A11 仕様 3、SFSH A15 実施後の本人判断「目標はあくまで目標」〕 |
| `visual-tables` | W-6 の 1〜3 | 〔SFMH `FEEDBACK_STYLE_20261127.md`（本人の言葉「表形式は見にくい」、確定仕様 2）、SFSH A11、SFSH A09「スマホから見やすいことは必須」〕 |
| `core-citation-display` | W-7 の 1 | 〔SFMH `FEEDBACK_STYLE_20261127.md`（本人の言葉「引用マーカーも振りすぎで、逆に見づらい」、確定仕様 3）、SFSH `AMENDMENT_18_REQUEST.md`（「ソースリンク逐一表示形式は重いのでやめてほしい」）、SFMH D-54・D-68〕 |
| `core-no-process` | P-W1 | 〔出どころは SFSH A17 実装時の規則（台帳の A17 の修正記録）で、本人の直接の指示ではない。本人指示 3 の趣旨には沿う〕。本人が採った〔G2 の 6（2026-11-28）〕 |
| `ja-sentence-ending` | P-W2 の原則 | 〔現行の実装値。SFSH 要件書 3.2、SFMH `write_article.v4` は統括・PM の判断で、本人は文末を指定していない。DESIGN.md「要本人判断」3〕。値＝です・ます を本人が決めた〔G2 の 9（2026-11-28）〕 |
| `textbook-chapter-lead` | P-W3 | 〔SFMH D-68 (6) の統括判断〕。G2 で明示の採否なし |
| `CW-1` | W-1 の 3 | 〔本人指示 2026-11-27 23:31 の 1。「最初期の分け方」〕 |
| `CW-2` | W-2 の 4 | 〔4 は根拠なし（設計側の提案）。A17 条項 5 の分離提示と本人指示 3 を両立させるための具体化。DESIGN.md「要本人判断」1〕 |
| `CW-3` | W-2 の 5 | 〔5 は根拠なし（設計側の提案）。SFSH A17 条項 2-⑦・SFMH BRIEF §4「日本基準」と本人指示 3 の境界。DESIGN.md「要本人判断」2〕 |
| `CW-4` | W-7 の 2 | 〔SFMH `FEEDBACK_STYLE_20261127.md`（本人の言葉「引用マーカーも振りすぎで、逆に見づらい」、確定仕様 3）、SFSH `AMENDMENT_18_REQUEST.md`（「ソースリンク逐一表示形式は重いのでやめてほしい」）、SFMH D-54・D-68〕 |
| `core-plan` | 新設 | 〔G2 の 1（調査知見 C-02・C-11 の採択）〕 |
| `core-grading` | 新設 | 〔G2 の 1（調査知見 C-03 の採択）〕 |
| `core-cut` | 新設 | 〔G2 の 1（調査知見 C-04 の採択）〕 |
| `core-headings` | 新設 | 〔G2 の 1（調査知見 C-06 の採択）〕 |
| `core-connect` | 新設 | 〔G2 の 1（調査知見 C-07 の採択）〕〔G2 の 2（X-05 はつながりの明示を既定とする）〕 |
| `core-details-later` | 新設 | 〔G2 の 1（調査知見 C-08 の採択）〕 |
| `core-maker-info-after` | 新設 | 〔G2 の 1（調査知見 C-09 の採択）〕 |
| `core-weight` | 新設 | 〔G2 の 1（調査知見 C-10 の採択）〕 |
| `core-reader` | 新設 | 〔G2 の 1（調査知見 C-12 の採択）〕 |
| `core-hedge-levels` | 新設 | 〔G2 の 1（調査知見 C-13 の採択）〕 |
| `core-numbers` | 新設 | 〔G2 の 1（調査知見 C-14 の採択）〕 |
| `core-lead-count` | 新設 | 〔G2 の 1（調査知見 C-43 の採択）〕 |
| `core-paragraph` | 新設 | 〔G2 の 1（調査知見 C-45 の採択）〕 |
| `story-shape` | 新設 | 〔G2 の 1（調査知見 C-20 の採択。C-27 は理由）〕 |
| `story-event-reaction` | 新設 | 〔G2 の 1（調査知見 C-21 の採択）〕 |
| `story-characters` | 新設 | 〔G2 の 1（調査知見 C-22 の採択）〕 |
| `story-time-markers` | 新設 | 〔G2 の 1（調査知見 C-23 の採択）〕 |
| `story-turning-points` | 新設 | 〔G2 の 1（調査知見 C-24 の採択）〕 |
| `story-breaks` | 新設 | 〔G2 の 1（調査知見 C-25 の採択）〕 |
| `story-plain` | 新設 | 〔G2 の 1（調査知見 C-26 の採択）〕 |
| `textbook-lead-first` | 新設 | 〔G2 の 1（調査知見 C-01・C-32 の採択。C-50 は理由）〕 |
| `textbook-one-thread` | 新設 | 〔G2 の 5（2026-11-28）〕 |
| `textbook-misconception` | 新設 | 〔G2 の 1（調査知見 C-30 の採択）〕 |
| `textbook-examples` | 新設 | 〔G2 の 1（調査知見 C-31 の採択）〕 |
| `textbook-recall` | 新設 | 〔G2 の 1（調査知見 C-34 の採択）〕〔G3 の 8（新しい部品は見た目の刷新に回す）〕 |
| `textbook-close` | 新設 | 〔G2 の 1（調査知見 C-35 の採択）〕 |
| `textbook-self-reference` | 新設 | 〔G2 の 6 の後段（2026-11-28）。調査知見 C-35〕 |
| `visual-emphasis` | 新設 | 〔G2 の 1（調査知見 C-05 の採択）〕〔G2 の 2（X-03 は条文にしない）〕 |
| `visual-alternatives` | 新設 | 〔G2 の 1（調査知見 C-40 の採択）〕 |
| `visual-mobile-width` | 新設 | 〔G2 の 1（調査知見 C-41 の採択）〕 |
| `visual-callouts` | 新設 | 〔G2 の 1（調査知見 C-42 の採択）〕〔G2 の 10 の一般形〕 |
| `visual-figures-support` | 新設 | 〔G2 の 1（調査知見 C-44 の採択）〕 |
| `ja-one-point` | 新設 | 〔G2 の 1（調査知見 C-47 の採択）〕 |
| `ja-headings` | 新設 | 〔G2 の 1（調査知見 C-51 の採択）〕 |
| `ja-emphasis-marks` | 新設 | 〔G2 の 1（調査知見 C-51 の採択）〕 |
| 共通核の新しい条の例（`ex-plan` など） | 新設 | 例の対象の条と同じ |

## 9. 旧条番号と新しい名前の対応

`contract-sfsh`、`contract-sfmh`、`contract-facts`、`contract-review-gate` の本文、および DESIGN.md に残っている旧番号（`contract-writing` W-n、P-Wn）は、この表で読み替える。旧番号を条の中身として引用している箇所は、対応する新しい名前の条を読む。0.2.0 で、4 本の本文の旧番号は新しい名前に直した（例: `contract-sfsh` S-2 の「ストーリー仕立て（`contract-writing` W-1）」は「ストーリー仕立て（`writing` の `story-style`。`contract-writing` 2 節）」にした）。4 本に旧番号が残るのは、「旧」と明記して新しい名前を併記した引用（`contract-sfsh`・`contract-sfmh` の値の受け口の節の、入口のページの行）だけである。

| 旧条 | 新しい名前 | 置き場所 |
|---|---|---|
| W-1 の 1 と「ストーリー仕立て」の定義 | `story-style` | `writing`：`references/story.md` |
| W-1 の 2 と「教科書仕立て」の定義 | `textbook-style` | `writing`：`references/textbook.md` |
| W-1 の 3 | `CW-1` | 本書 5 節 |
| W-2 の 1〜3 | `core-subject` | `writing`：SKILL.md 共通核 |
| W-2 の書き換えの例 | `ex-subject` | `writing`：`references/examples.md` |
| W-2 の 4 | `CW-2` | 本書 5 節 |
| W-2 の 5 | `CW-3` | 本書 5 節 |
| W-3 の 1〜3 | `core-interpretation` | `writing`：SKILL.md 共通核 |
| W-4 の 1〜3 の原則 | `core-entry` | `writing`：SKILL.md 共通核 |
| W-4 の「トップページ（SFSH の作品ページ、SFMH の記事トップ）」の指す先 | 入口のページの範囲（値） | `contract-sfsh`／`contract-sfmh` の「値の受け口に渡す値」の節 |
| W-5 の 1〜3 | `core-prose` | `writing`：SKILL.md 共通核 |
| W-6 の 1〜3 | `visual-tables` | `writing`：`references/visual.md` |
| W-7 の 1 | `core-citation-display` | `writing`：SKILL.md 共通核 |
| W-7 の 1 の「集約の単位」 | 出典表示の集約の単位（値） | `contract-sfsh`／`contract-sfmh` の「値の受け口に渡す値」の節 |
| W-7 の 2 | `CW-4` | 本書 5 節 |
| P-W1 | `core-no-process` | `writing`：SKILL.md 共通核 |
| P-W2 の原則（文末をそろえる） | `ja-sentence-ending` | `writing`：`references/lang-ja.md` |
| P-W2 の値（です・ます） | 文末（値） | 本書 6 節 |
| P-W3 | `textbook-chapter-lead` | `writing`：`references/textbook.md` |
| 「W-1〜W-7」（一括の言及） | 7 節の点検の対象一覧 | 本書 7 節 |
| 「W-1〜W-3」など範囲での言及 | 範囲に含まれる旧条ごとに、上の行の新しい名前をすべて読む（例: 「W-1〜W-3」は `story-style`、`textbook-style`、`CW-1`、`core-subject`、`ex-subject`、`CW-2`、`CW-3`、`core-interpretation`） | 上の各行の置き場所 |

旧ドラフト（`harness_contracts/drafts/contract-writing/SKILL.md`）は移設の記録として残っている。条の内容が移設の前後で変わっていないことの対照は `harness_contracts/WS1_MAPPING.md` にある。

## 10. 実行時プロンプトへ埋め込む断片

執筆・査読のモデル呼び出しはスキルを読めない（DESIGN.md §4.1）。断片の本文は本書に持たない。

1. 書き方の断片の正本は `writing_skills/fragments/`（種別×言語×役割。日本語の `write.story.ja.md`・`write.textbook.ja.md`・`review.ja.md` と、英語の `write.story.en.md`・`write.textbook.en.md`・`review.en.md`。writing_skills 0.4.0）である。英語の 3 枚は試作（WS-8）にだけ使い、両ハーネスには配線していない（2 節の言語の行）。断片は `.claude/skills/` の写しには含まれない。各ハーネスの呼び出し側は、正本のフォルダから実行時に読み込み、行の札（`<!-- … -->`）を取り除いてから差し込む。正本の場所は各ハーネスの 1 か所の設定に置く。
2. 配線の状態:
   - SFSH（WS-5、2026-11-28）: あらすじ（ストーリー仕立て）の計画・章・修正に `write.story.ja.md`、物語以外（nonfiction・mixed）の本のページの執筆・修正に `write.textbook.ja.md`、その両方の査読に `review.ja.md` を差し込む。正本の場所は `sfsh/harness/config/writing_skills.json`（環境変数 `SFSH_WRITING_SKILLS_DIR` で上書き）。fiction の解釈・分析のページ（作品ページの論考、本のページの fiction の扱い）には、合う断片がまだないので差し込んでいない。これらのページは現行プロンプトの書き方の指示に従い、`core-subject` に反する帰属の指示は撤回した。
   - SFMH（WS-6、2026-11-28）: 記事トップの執筆（`write_article.v5`）と修復（`write_repair.v4`）に `write.textbook.ja.md`、査読（`review_write.v4`）に `review.ja.md` を差し込む。正本の場所は `sfmh/config/sfmh.toml` の `[writing_skills] dir`（環境変数 `SFMH_WRITING_SKILLS_DIR` で上書き）。詳細ページ（`write_module`）と用語集（`write_glossary`）には差し込んでいない（詳細ページはデータ寄り。`contract-sfmh` M-4 の 3）。CW-2・CW-3 と `contract-facts` F-5・F-6 の両立の SFMH での具体は `contract-sfmh` M-3 の 3 にある。査読の断片による指摘は `advice` として扱い、客観的な誤り（`defects`）と分ける。
   - どちらも、本書や `writing` スキルと食い違う現行の文言は、3 節の 5 により直す対象である。
3. 合成の順は、**事実の断片を先、書き方の断片を後、固有の値を最後** とする〔G3 の 4（2026-11-28）。`WRITING_SKILLS_DESIGN.md` §3.2〕。ここでの「事実の断片」は、ハーネスの契約の規則（事実の扱い・権利・領域の制約。3 節の 1 の「ハーネスの契約」）を実行時の文面にしたものを指す。固有の値には、本書 6 節と固有契約が値を持つ受け口だけを渡し、「未設定」の受け口は渡さない。
4. 査読の断片による指摘は書き直しの提案であり、公開を止める理由にしない（`contract-review-gate` G-1）。指摘が未解決のまま残っても、要素の信頼度を下げる・削除するといった事実の規則の指摘と同じ扱いにしない。
5. WS-4 より前の暫定の文面は、記録として `harness_contracts/drafts/contract-writing/SKILL.md` の「実行時プロンプトへ埋め込む断片」の節に残っている。配線には使わない。
