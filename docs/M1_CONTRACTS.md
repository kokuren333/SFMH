# M1 実装契約（WP 間の取り決め）

M1 の各 WP（作業単位）が同じ前提で並行に実装するための取り決め。要件の正本は REQUIREMENTS（以下 REQ）。本書は REQ をコードの形に落とした「名前と置き場所と受け渡しの形」だけを定める。食い違いがあれば REQ が勝つ。本書の変更は統括だけが行う。

## 0. 共通規則

- Python 3.11+、標準ライブラリ中心。依存は `jinja2`・`pypdf`・`cryptography` のみ（プロジェクトの `.venv`）。新しい依存を足さない。
- 実行: `python -I -m harness <サブコマンド>`。試験: ROOT で `python -I -m unittest discover -s tests -t .`。
- 共通部品は `harness/util.py`（ID、正準 JSON、ハッシュ、原子的書き込み、正規化、数値照合）と `harness/services.py`（部品間の Protocol）を**必ず使う**。同等の関数を各パッケージで作り直さない。`harness/util.py`・`harness/services.py`・`harness/config.py` は統括の所有。変更が要るなら報告に書く。
- ファイル書き込みは `util.atomic_write_*`。JSON は `util.canonical_json`（キー順固定・UTF-8・LF）。ビルドは決定的（R-12-7）。
- 時刻は `util.now_iso()`。試験では時刻を引数で注入できる形にする。
- **ハーネスとサイトの分離（D-44）**: 生成した記事 HTML・サイト成果物をハーネスリポジトリ配下（`data/` と `site_repo/` 以外）に書かない。試験・ベンチの出力は一時ディレクトリへ。
- **再利用性**: サイト URL・ベースパス・リポジトリ名・著者表示などの運用固有値はコードに書かず、`config/sfmh.toml` から読む（他者が clone して設定だけ差し替えられる形）。
- 取得した Web・文献の本文は非信頼データ（D-22）。プロンプトには区切り付きのデータとして渡す。
- 個人情報（氏名・メール・Discord ID）をコード・試験・プロンプト・公開物に書かない。

## 1. パッケージ構成と所有者

| パス | 内容 | 所有 WP |
|---|---|---|
| `harness/util.py`・`services.py`・`config.py` | 共通部品・Protocol・設定 | 統括 |
| `schemas/ckg/*.schema.json`、`harness/ckg/` | CKG スキーマ、検証器、ストア、差分、統合、派生索引 | WP-M1-01 |
| `harness/jobs/`、`harness/__main__.py`、`harness/cli.py` | 状態 DB、遷移、段実行器、故障注入、運用 CLI、ワーカー | WP-M1-02 |
| `harness/models/`、`harness/sources/` | モデルランナー、計測、共有上限、予算、検索器、取得器、書誌照合、出典キャッシュ | WP-M1-03 |
| `harness/site/`、`templates/site/`、`templates/site/static/` | サイトビルダー、レイアウト、CSS、索引シャード、外部リソース検査、サイズ検査 | WP-M1-09 |
| `templates/types/*.toml`、`harness/types.py`、`harness/research/`、`prompts/research_*` | 型定義、S1〜S3・S5 | WP-M1-04 |
| `harness/extract/`、`prompts/extract_*`、`prompts/misread_checklist.toml` | S4 抽出・二重抽出・突き合わせ | WP-M1-05 |
| `schemas/draft.schema.json`、`harness/write/`、`templates/article/`、`prompts/write_*` | S7 執筆、構造化下書き、記事レンダラー、モジュール | WP-M1-07 |
| `harness/figures/` | 図 3 種と図検査 | WP-M1-08 |
| `harness/gate/`、`prompts/review_*` | S6・S8 査読、MC-1〜16、G1〜G4、自動修復 | WP-M1-06 |
| `harness/publish/` | 公開ロック、S11（統合→ビルド→commit→push→確認） | WP-M1-10 |
| `tools/bench.py`、`tests/synth.py` | 合成記事と規模ベンチ | WP-M1-11 |
| `harness/pipeline.py` | 段 S0〜S12 の登録（各 WP の段関数をつなぐ） | 統括（WP-M1-12 で結線） |

試験ファイルは `tests/test_<パッケージ名>_*.py`。他 WP の試験ファイルを変更しない。

## 2. ID とデータ配置

- ID: `<接頭辞>_<16桁hex>`。接頭辞 `src` 出典／`sv` 出典版／`snp` スニペット／`ent` 実体／`clm` claim／`art` 記事／`rev` 改訂／`unr` 未取得一次情報／`job` ジョブ／`mrg` 統合。`util.new_id(kind, *content)`。出典版・スニペットは内容から決定的に作る（`sv`: 正規化 URL＋内容ハッシュ、`snp`: 出典版 ID＋原文）。他は乱数。
- 記事スラッグ: ASCII 小文字・数字・ハイフン（例 `parkinson-mds-criteria`）。公開後は変えない。

```
data/
├─ ckg/
│  ├─ records/<record_type>/<id>.json   正本（1 レコード 1 ファイル）
│  ├─ index.sqlite                      派生索引（消しても rebuild で再構築）
│  ├─ merges/<mrg_id>.json              統合記録（何を足し・変えたか、統合前の旧内容の所在）
│  └─ generations/<mrg_id>/             統合前の旧レコード（R-16-3 の巻き戻し用）
├─ cache/<sv_id>/{raw.bin,text.txt,meta.json}   出典キャッシュ
├─ cache/url_index.json                         正規化 URL → 最新 sv_id
├─ jobs/
│  ├─ jobs.sqlite                       状態 DB（WAL）
│  └─ <job_id>/
│     ├─ input.json                     投入内容
│     ├─ stages/<Sn>/output.json        段の出力（完了記録と同じトランザクションで DB に所在を書く）
│     ├─ stages/<Sn>/memo/<key>.json    段内の小分け結果（再開時に再利用。モデル呼び出しの二重課金を防ぐ）
│     ├─ ckg_diff/<record_type>/<id>.json  CKG 差分（統合まで正本に触れない、R-2-4）
│     ├─ draft.json                     構造化下書き
│     └─ render/                        S10 の出力（RenderedArticle の JSON とページ断片）
├─ logs/calls/<YYYY-MM-DD>.jsonl       モデル呼び出し計測（本文は残さない）
├─ logs/budget/<job_id>.json           予算消費
├─ site_build/manifest.json            サイトの出力ファイル → 入力ハッシュ・出力ハッシュ
└─ locks/                               公開ロック・モデル枠ロック（持ち主 PID・ホスト・取得時刻）
```

`record_type` は `source`・`source_version`・`snippet`・`entity`・`claim`・`article`・`revision`・`unreached_source`・`draft`（記事の構造化下書きの確定版。全ページ再生成 R-12-6 の入力）。

## 3. CKG レコードの形（キー名を固定。詳細な制約は WP-M1-01 がスキーマに書く）

全レコード共通: `id`、`record_type`、`schema_version`（=1）。

- **source**: `source_type`（guideline／sr_ma／rct／observational／label／pmda_safety／pmda_review／insurance／society_commentary／review／textbook／other）、`title`、`publisher`、`tier`（A／B／X ※X は記録はできるが根拠にできない）、`jurisdiction`（JP／INTL／US／EU／OTHER）、`language`、`identifiers`{`pmid`,`doi`,`url`,`isbn`,`approval_no`,`yj_code`,`trial_registration`}（1 つ以上）、`reachability`（open／paywalled／member_only／unreachable）
- **source_version**: `source_id`、`version_label`、`published_date`、`retrieved_at`、`content_hash`、`cache_ref`（`data/cache/` からの相対。未到達なら null）、`freshness`{`state`: verified_latest／unknown／newer_available, `checked_at`, `successor_id`}
- **snippet**: `source_version_id`、`locator`（例「p.5 表2 第3行」「抄録 第4文」）、`text`（原文のまま）、`snippet_type`（body／table_cell／figure_ref／abstract）、`hash`（`util.sha256_text(text)`）
- **entity**: `entity_type`（disease／drug／concept／guideline／trial／test／criteria／procedure／organization）、`name_ja`、`name_en`、`codes`{}、`aliases`[{`text`,`alias_type`(ja／en／abbr／former／brand／generic／reading),`origin`{`job_id`,`source_id`},`added_at`}]、`same_as_candidates`[entity_id]
- **claim**: `text`、`claim_type`（REQ §5.5 の 14 種: conclusion／key_number／recommendation／definition／criteria_item／mechanism／epidemiology／harm／contraindication／regulatory_jp／dosage／insurance／uncertainty／background）、`entities`[{`entity_id`,`role`(population／intervention／comparator／outcome／subject／mention)}]、`evidence`[snippet_id]、`certainty`{`level`(high／moderate／low／very_low／not_rated),`origin`(guideline／sr／harness),`note`}、`jurisdiction`、`population`、`numeric`{`measure`,`value`,`ci_low`,`ci_high`,`ci_level`,`unit`,`follow_up`,`arms`[{`label`,`events`,`total`,`rate`}],`population`}、`misread`{`subgroup`,`analysis_set`,`superiority`,`noninferiority_margin`,`relative_or_absolute`,`endpoint_kind`,`prespecified`,`interim`}（各値は文字列または `"not_applicable"`。空欄不可）、`recommendation`{`target_entity_id`,`intervention_entity_id`,`direction`(recommend／conditional／against／not_stated),`strength`,`issuer`}、`japan_applicability`{`value`(as_is／conditional／unapproved_offlabel／unverified),`basis_claim_ids`[]}、`double_extraction`{`status`(agree／disagree／machine_resolved／not_applicable),`second_value`{},`model`,`note`}、`decisive`（結論を左右する key_number＝真）、`severe`（重大な harm＝真）、`criteria_item`{`group`,`order`,`logic`}（診断基準の項目の所属・順序・判定ロジック。criteria_item で使用）、`provenance`{`model`,`job_id`,`stage`,`at`,`prompt_version`}、`review_state`、`status`（active／superseded／retracted）、`superseded_by`、`relations`[{`type`(supports／contradicts／qualifies／derived_from),`claim_id`}]
- **article**: `slug`、`article_type`、`provisional_type`(bool)、`dedupe_key`、`title`、`entities`[{`entity_id`,`role`(subject／primary／mention)}]、`pages`[ "top", モジュール ID… ]、`claim_usage`[{`claim_id`,`page`,`slot`}]、`citations`[{`n`,`source_version_id`}]、`pinned_source_versions`[]、`disclosure`{REQ §7.4 の (a)〜(e)}、`status`（published／updating／withdrawn）、`latest_revision`、`updated_at`
- **revision**: `article_id`、`version`、`date`、`trigger`（new／correction／refresh／batch／template）、`summary`、`changed_claim_ids`、`correction_outcome`
- **unreached_source**: `source_id`、`reason`（paywalled／member_only／broken_link／unsupported_format）、`why_promising`、`link`、`article_ids`
- **draft**: `article_id` と WP-M1-07 が定める下書き本体（`schemas/draft.schema.json`）

## 4. 部品間の受け渡し（Protocol は `harness/services.py`）

- **モデルランナー** `ModelRunner.call(role, prompt, input_text=, schema=, job_id=, stage=, web_search=)` → `ModelResult`。プロンプトは `prompts/<name>.v<N>.md`（最大の N を使い、`prompt_version` に記録）。役割→モデルは設定（D-29）。全呼び出しを `data/logs/calls/` に計測。
- **検索器** `Searcher.search(query, job_id=, stage=, purpose=)` → `[SearchHit]`。実装は Codex の Web 検索（`-c web_search=live`）をスキーマ付きで呼ぶ。回数は予算で数える。
- **取得器** `Fetcher.fetch(url, job_id=, stage=, purpose=)` → `FetchResult`。robots.txt 準拠、1 req/s/host、HTML→本文テキスト、PDF→pypdf（暗号化は cryptography）。キャッシュ命中は取得件数に数えない。
- **書誌照合** `Biblio.lookup_pmid/lookup_doi`（NCBI E-utilities `tool=sfmh`・email なし／Crossref）。
- **予算** `harness.models.budget.Budget`: 型の予算と害の予約枠（REQ §6.5・D-42）を持ち、`consume("search"|"fetch", purpose)`。有効性側が害の予約分に食い込むと `BudgetExceeded`（R-6-16）。
- **CKG**（WP-M1-01 実装で確定した追加事項）: `CKGView(store, diff_dir)`＝正本＋差分の合成ビュー、`DiffWriter(job_dir).add/update/supersede(old,new)/add_aliases(entity_id, aliases, alias_type=, source_id=)`。entity の update は別名の和集合で統合。draft の `id` は `article_id` と同じ。`entities_by_alias`・`find_entity` は実体 ID の一覧（ソート済み）を返す。統合は `data/ckg/ckg.lock`（OS ロック）と `data/ckg/staging/` を使う。非 JP 法域の recommendation・dosage・key_number は `japan_applicability` 必須（既定 unverified）。claim は `entities` 1 件以上・`population` 必須（該当しなければ「該当なし」と書く）。
- **CKG** `harness.ckg.store.CKGStore(data_dir/"ckg")`: `get(record_type, id)`、`iter(record_type)`、`merge(diff_dir, text_lookup)`（全部成功か全部取消、統合時検査つき）、`rebuild_indexes()`、`claims_for_source_version(sv_id)`、`articles_for_claim(claim_id)`、`entities_by_alias(text)`。`text_lookup(sv_id) -> str | None` は出典キャッシュの `get_text`。
- **段実行器**（WP-M1-02）: 段は `def run(ctx) -> dict`。`ctx` は `job_id`、`stage`、`workspace`（`data/jobs/<job_id>`）、`input`、`outputs`（完了済み段の出力を読む関数）、`services`（`Services`）、`memo(key, fn)`（段内の小分け結果をファイルに残し再開時に再利用）、`checkpoint(name)`（故障注入点）を持つ。
- **故障注入**: 環境変数 `SFMH_FAULT=<段>:<点>`（例 `S4:mid`）で、`ctx.checkpoint("mid")` が `os._exit(97)` する。再開試験はこれで行う。
- **記事レンダラー**（WP-M1-07）: `render_article(article, draft, ckg_view, config) -> RenderedArticle`。`RenderedArticle` = `{slug, title, article_type, pages: {相対パス: main 要素の中身 HTML}, index_entries: [{term, kind}], updated, input_hash}`。
- **サイトビルダー**（WP-M1-09）: `build(out_dir, articles: Iterable[RenderedArticle], config, manifest_path, full=False) -> BuildReport`。レイアウトで包み、サイトホーム・固定ページ・分割索引を作り、外部リソース検査とサイズ検査をする。変わったファイルだけ書く。
- **図**（WP-M1-08）: `harness/figures/__init__.py` が次を公開する。`Figure` = dataclass `{kind, svg: str, table_html: str, claim_ids: list[str]}`。
  - `effect_chart(claims: list[dict], *, title: str, entity_names: dict[str,str]) -> Figure`（key_number claim の `numeric` から効果量＋信頼区間。相対指標は対数軸、1 に基準線）
  - `criteria_flowchart(claims: list[dict], *, title: str) -> Figure`（criteria_item claim の `criteria_item{group,order,logic}` からノードと辺）
  - `guideline_compare(claims: list[dict], *, title: str, source_labels: dict[str,str], entity_names: dict[str,str]) -> Figure`（recommendation claim を国内／海外の列に並べる HTML 表。平均化しない）
  - SVG の数値要素は `data-claim-id`・`data-field`（例 `numeric.value`）・`data-value` を持つ。項目ノードは `data-claim-id`。
  - `check_figures(html: str, claims_by_id: dict[str, dict]) -> list[str]`（図中の data-value と claim の値の不一致を列挙。空なら合格。MC-11）
  - レンダラー（WP-M1-07）は図ブロックをこの関数で描く。図は `<figure class="fig">` の中に SVG と `<details>` の代替表を置く。
- **機械チェック**（WP-M1-06）: `run_checks(article, draft, rendered, ckg_view, cache, biblio, job_record) -> [CheckResult]`。`CheckResult = {id: "MC-n", passed, blocking: "gate"|"build"|"advice", gate: "G1".."G4"|None, details: [str]}`。

## 5. 段と担当

| 段 | 関数の置き場所 | 主な出力（`stages/<Sn>/output.json`） |
|---|---|---|
| S0 受付 | `harness/jobs/intake.py` | ジョブ記録 |
| S1 分類・実体・PICO・重複キー | `harness/research/s1_classify.py` | `type`、`entities`、`pico`、`dedupe_key` |
| S2 計画 | `harness/research/s2_plan.py` | 辿る順序、予算配分、十分性表の雛形 |
| S3 収集 | `harness/research/s3_collect.py` | 出典・出典版（キャッシュ済み）、未取得一次情報 |
| S4 抽出 | `harness/extract/s4_extract.py` | claim・スニペット・実体・別名・二重抽出（CKG 差分へ） |
| S5 十分性 | `harness/research/s5_sufficiency.py` | E1〜E3・H1〜H3 表、不足の名指し（→S3 戻り） |
| S6 調査の検め | `harness/gate/s6_review.py` | 指摘 |
| S7 執筆 | `harness/write/s7_write.py` | `draft.json`、記事レコード（差分へ） |
| S8 執筆の検め＋機械チェック | `harness/gate/s8_review.py` | 指摘・修正済み下書き |
| S9 ゲート | `harness/gate/s9_gate.py` | 合否、修復回数、GATE_BLOCKED 理由 |
| S10 差分ビルド | `harness/site/s10_build.py` | `render/` と検査結果 |
| S11 公開 | `harness/publish/s11_publish.py`（出典の同一性による付け替え `harness/publish/source_identity.py`、D-66） | 統合記録 ID、サイト commit、リモート一致、出典の付け替え記録（`source_remap`） |
| S12 完了報告 | `harness/jobs/report.py` | M1 は CLI 出力とファイル（`data/jobs/<id>/report.json`）。Discord は M2 |
