# SFMH

医学に関する問いを調査し、出典と根拠を整理して静的サイトへ公開するための Python ハーネスです。現在は設定と検証の骨組みを提供しています。

- `harness/`: Python パッケージと設定検証
- `config/sfmh.toml`: モデル割当・調査予算・各種上限の設定
- `templates/`・`prompts/`・`schemas/`: テンプレート・プロンプト・スキーマ用の領域
- `tests/`: 標準ライブラリによる単体試験
- `tools/check_public_files.py`: 公開対象ファイルの検査

Python 3.11 以上が必要です。ルートで次を実行すると、追加依存なしで試験できます。

```console
python -I -m unittest discover -s tests -t .
```

公開前検査はルートで実行します。

```console
python -I tools/check_public_files.py
```

git の追跡ファイルと未追跡・非除外ファイルを一覧表示し、除外対象の混入とローカルの非公開語リストを検査します。git リポジトリでない場合は全ファイルを列挙し、検査未完了として非0終了します。非公開語リストは任意の `data/secrets/public_denylist.txt`（UTF-8、1行1語）です。検出時に語そのものは表示しません。

秘密情報と実行時データは公開リポジトリの対象外です。サイズの KB・MB 換算、関連度の閾値、利用枠の絶対上限、警告用の淡色面は今後の仕様確定が必要です。

ライセンスは [Apache-2.0](LICENSE) です。依存として宣言している Jinja2 は BSD-3-Clause です。
