## 着手時に読む契約（harness_contracts / writing_skills）

このプロジェクト（SFMH）で作業する統括・実働・PM は、着手前に次の 5 本のスキルを読む。Codex は `.claude/skills/` を自動では探さないので、ここに書いたパスを直接開くこと。Claude Code でも自動発見を当てにせず、同じパスを読む。

### 読む順とパス（このフォルダからの相対パス）

1. `.claude/skills/contract-facts/SKILL.md` — 事実の扱い（出典、数字、権利、対応づけ）
2. `.claude/skills/contract-review-gate/SKILL.md` — 査読と公開停止の線
3. `.claude/skills/contract-writing/SKILL.md` — 書き方の接続の契約（従う writing の版、優先順位、拘束力、CW-1〜CW-4）
4. `.claude/skills/contract-sfmh/SKILL.md` — SFMH 固有の契約（結論の物差し、記事トップの構成、表と引用の表示、用語集、数字、公開を止める条件など）
5. `.claude/skills/writing/SKILL.md` — 書き方の方法。SKILL.md を読んだあと、「種別と言語の選び方」の表に従って `.claude/skills/writing/references/` から 1〜2 本だけ読む（例: 日本語の記事なら `textbook.md` と `lang-ja.md`。表や引用表示、レンダラを扱うなら `visual.md`）。

- 書き方に関わる作業（記事の執筆や書き直し、査読、執筆・査読プロンプト、テンプレート、レンダラの変更）では、作業の素材（台帳、要件書、対象の記事やコード）と 1〜4 を読んでから、**writing を最後に読む**。素材を読んでから書き方のスキルを読む順のほうがよかったという評価がある（`harness_contracts/WRITING_SKILLS_DESIGN.md` §4.3）。
- 各スキルの中に読み方の指示（例: `contract-writing` の「読む順」、`contract-sfmh` の「共通契約を先に読むこと」）があるときは、その指示に従って行き来してよい。全体として 5 本すべてを読み終えてから作業に入る。
- 発注文（JOB 文）が関係する契約を名指ししていれば、その契約を特に丁寧に読む。

### 版の確かめ方

1. 着手時に、このフォルダで次を実行する。終了コードが 1（NG が 1 つでもある）なら作業を止めて報告する。写しを直したり `sync` を実行したりして先へ進まない。
   ```
   python -I ..\harness_contracts\tools\sync_skills.py verify --project sfmh
   ```
   （`--project` を付けなければ sfsh と sfmh の両方を照合する。）
2. 読んだ契約の名前と版を、台帳（`LEDGER.md` の §6 進捗ログ）の最初のチェックポイントに書く。版は `version` と `tree_sha256` の先頭 12 桁（`verify` の表の `version` と `expected` の列）で書く。書式:
   ```
   - 読んだ契約: contract-sfmh 0.1.0 (xxxxxxxxxxxx), contract-facts 0.1.0 (xxxxxxxxxxxx), contract-review-gate 0.1.0 (xxxxxxxxxxxx), contract-writing 0.1.0 (xxxxxxxxxxxx), writing 0.1.0 (xxxxxxxxxxxx)（verify OK）
   ```
3. 版の正本は `../harness_contracts/VERSION.json`（contract-* の 4 本）と `../writing_skills/VERSION.json`（writing）である。写しの中の SKILL.md には版を書かない。

### 写しを直接直さない

- `.claude/skills/` の上の 5 本のフォルダは写しである。直接編集しない（次の同期で上書きされ、それまで `verify` が NG になる）。
- 契約の誤り、台帳・要件書との食い違いを見つけたら、写しを直さず、台帳に「契約の修正要望」として書く（どのスキルのどの条か、何が食い違うか、根拠）。正本を直して配り直すのは PM の仕事である（`harness_contracts/DESIGN.md` §4.5 の 4）。
- 完了報告には「契約との食い違いを見つけたか。見つけた場合どちらを直したか（または修正要望を出したか）」を 1 行書く。

### 正本の場所

- 契約スキル: `kokuren_future/harness_contracts/skills/`（版は `harness_contracts/VERSION.json`）
- 書き方のスキル: `kokuren_future/writing_skills/`（スキル本体は `writing_skills/skills/writing/`、版は `writing_skills/VERSION.json`）
- 同期と照合の手順: `kokuren_future/harness_contracts/SYNC.md`
