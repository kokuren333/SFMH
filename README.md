# SFMH

医学に関する問いを調査し、出典と根拠（原文スニペット）つきの claim 単位の知識グラフに整理して、静的サイトへ公開するための Python ハーネスです。調査・抽出・執筆・査読をモデルに分担させ、数値・引用・害の留保などを機械チェックで検査してから公開します。公開するサイトは、診療ガイドライン・論文・公的機関の公開資料など、公開された資料から分かることだけを、出典を示して整理したものです。

## 現状

稼働中です。Discord の #医学要約 からの受付で運用しています。公開サイトは https://kokuren333.github.io/sfmh-site/ で、公開記事は 13 件です（2026-12-01 時点）。デザイン（Circuit White のピクセルアート・スキン）と記事トップの読み上げ（TTS: 再生・一時停止・速度変更・停止、文ごとのハイライト）を全記事に適用済みです。全件試験は 1,483 件合格（2026-12-01）。開発は一旦フリーズ中です。

## 留保（未実装）

以下の機能は計画はありますが未実装で、保留中です。

- M3: 出典キャッシュの鮮度管理・訂正の仕組み
- M4: 関連グラフと検索
- M5: 一括取込
- M6: 適合性確認と運用マニュアル

## 構成

- `harness/`: ハーネス本体
  - `jobs/`（状態 DB・段実行器・ワーカー・運用 CLI）、`research/`（分類・計画・収集・十分性）、`extract/`（claim・スニペット抽出と二重抽出）、`write/`（構造化下書き・記事レンダラー）、`figures/`（SVG 図）、`gate/`（査読・機械チェック・ゲート）、`site/`（静的サイトの差分ビルド）、`publish/`（サイトリポジトリへの公開）、`ckg/`（正本データのスキーマ・統合・派生索引）、`models/`・`sources/`（モデル呼び出し・検索・取得・出典キャッシュ）
  - `pipeline.py`（段 S0〜S12 の登録）、`wiring.py`（実サービスの組み立て）
- `config/sfmh.toml`: モデル割当・調査予算・サイズ予算・サイト URL などの設定（運用固有値はここに集約）
- `templates/`・`prompts/`・`schemas/`: 型定義・ページテンプレート・役割別プロンプト・JSON スキーマ
- `tests/`: 単体・結合試験（モデルとネットワークを呼ばない）
- `tools/`: 公開前検査、規模ベンチ、公開記事の根拠照合、出典キャッシュの再抽出など
- `docs/M1_CONTRACTS.md`: 部品間の取り決め

生成されるサイトは別リポジトリ（`config/sfmh.toml` の `site.build.repo_dir`）に出力され、このリポジトリには含めません。実行時データ（正本データ・出典キャッシュ・ジョブ・ログ・鍵）は `data/` に置き、公開対象外です。

## 使い方

Python 3.11 以上。依存は `pyproject.toml`（jinja2・pypdf・cryptography・pdfminer.six）。モデル呼び出しには Claude Code CLI と Codex CLI を使います。

```console
python -I -m unittest discover -s tests -t .          # 試験
python -I -m harness submit "<問い>" --type criteria    # ジョブ投入（cq / criteria）
python -I -m harness worker --until-idle --json         # ワーカー（調査→公開まで）
python -I -m harness status <job_id> --json             # 状態
python -I tools/verify_published.py                     # 公開記事の根拠照合
python -I tools/rerender_published.py --dry-run         # テンプレート・CSS 変更後の公開記事の再描画（--dry-run なしで再公開）
python -I tools/apply_glossary_rule.py --dry-run        # 用語集の選定規則（記事特有の専門語・上限 15 語）を公開済み記事へ機械適用
python -I tools/apply_number_presentation.py --scan     # 数字の提示（量ごとのラベル・途中経過）を公開済み記事で走査。--spec で書き換えを検証・適用
python -I tools/bench.py --counts 100                   # 規模ベンチ（出力は一時ディレクトリ）
python -I tools/check_public_files.py                   # 公開前検査
```

公開前検査は git の追跡・未追跡ファイルを一覧表示し、除外対象・生成物（サイト出力）・ローカルの非公開語リスト（任意の `data/secrets/public_denylist.txt`）の混入を検査します。

ライセンスは [Apache-2.0](LICENSE) です。
