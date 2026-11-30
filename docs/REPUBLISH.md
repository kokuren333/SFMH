# 公開済みの記事を出し直す手順（再公開）と、公開待ちの束の解除

決定: LEDGER D-107（S11 の束の再発防止）・D-108（束の解除ツール）・D-109（調査の載せ直し）・D-116（導出の欄だけの食い違いは正本の版）。判断の経緯は `harness_contracts/THINFIX_DECISION.md` §1・§2 と `harness_contracts/COLLISION_DECISION.md` §1・§2。
Python はすべて `.venv\Scripts\python -I`。どの道具もモデルを呼ばない（`publish_rewritten.py --review` の査読だけが呼ぶ）。

## 1. どの道具を使うか

| やりたいこと | 道具 |
|---|---|
| テンプレート・CSS を直したので、公開中の記事を描き直す | `tools/rerender_published.py` |
| 公開中の記事の本文だけを書き直した（`redo --from S7`。claim・出典は正本のまま） | `tools/publish_rewritten.py` |
| 公開中の記事を調べ直した（`redo --from S2`〜`S4`。新しい出典・claim がある） | `tools/publish_rewritten.py --with-research` |
| `data/site_build/publish_pending.json` が残って公開が止まっている | `tools/release_pending.py`（下の 2） |

公開中の記事を `redo` したジョブは、通常の S11 では出せない。S11 は初回の公開の `stages/S11/progress.json` の `render_hash` と S10 の出力を照らし、違えば `S10 output changed after publication began; use a new job` で止める（D-66 の保護、変えない）。D-107 から、この失敗では束を残さない（後続の公開を止めない）。

## 2. 公開待ちの束の解除 `tools/release_pending.py`

束（`publish_pending.json`）は「始めた公開を必ず最後までやり切る」ための記録で、S11 は次の公開の前に必ず残った束から片づける。束が副作用を起こさずに止まったと示せるときだけ、この道具で退ける。手で消さない。

```
.venv\Scripts\python -I tools\release_pending.py            # 既定は dry run。満たさない条件を表示
.venv\Scripts\python -I tools\release_pending.py --apply    # すべて満たすときだけ退ける
```

公開ロックの下で次をすべて確かめる。1 つでも満たさなければ何もしない（終了コード 1、満たさなかった条件を表示）。

1. 束に `push_intent` が無い。**push_intent がある束は push の再開待ち**（例: 非対話のセッションで資格情報が無く push が落ちた）なので、決して退けない。S11 をもう一度流すか、本人のログオンで push する。
2. 束の `repo_dir` が設定のサイトのチェックアウトで、作業ツリーが clean、HEAD がリモートの main の先頭と一致する。
3. `CKGStore.recover()` が仕上げた統合が無く（仕上げたときはその回は退けない。中身を見てから実行し直す）、committed・rolled_back 以外の状態の統合の記録が無い。束の各ジョブの progress に束の `at` 以降の merge・build・commit・push の記録が無く、そのジョブの merge ID の統合の記録も束の `at` より前。
4. 束の各ジョブがジョブ DB にあり、終端（FAILED・GATE_BLOCKED・DONE）で、所有者がいない。

退けた束は `data/site_build/pending_released/<束の id>_<時刻>.json` へ改名（削除しない）し、各ジョブに event `publish_pending_released` を残す。

## 3. 調べ直した記事の再公開

前提: 対象のジョブが BUILT・GATE_BLOCKED（`--review` が要る）・**S9 合格の後に S11 で FAILED**（作り直した公開済みのジョブが S11 の保護で止まったもの）のどれかで、所有者がいない。束が無い。worker を動かしていない（BUILT に戻したジョブを worker が S11 へ持っていかないように）。

1. **控え**: 正本に書く前に `data/ckg` と `data/site_build` を丸ごと複写し、場所を台帳に書く。
2. **計画**（何も書かない）:
   ```
   .venv\Scripts\python -I tools\publish_rewritten.py --with-research --dry-run --job JOB1 --job JOB2 --report PATH
   ```
   ジョブごとに、載せ直しの計画（add・update・飛ばす・除外・拒否の件数と ID、D-66 の付け替え）、検査の結果（S8 の機械検査、S9、S10 のビルドの検査）、新しい版の番号を出す。CKG の統合の検査（`merge.plan_merge`）も合成した差分全体に流す（`merge_check`）。
   - 正本と同じレコードは飛ばす。新しい出典・出典の版・スニペット・claim・実体は add。実体の別名（と同一候補）は和集合で update。
   - claim・スニペット・出典の版・出典など、正本で不変のレコードが同じ ID で中身が違えば**全体を拒否**する（ジョブの側の問題として調べる）。実体が別名以外で違うときも拒否。
   - 出典の重複は D-66 の付け替え（`harness/publish/source_identity.py`）をそのまま使う。D-66 が拒否する場合（2 つの引用が 1 つの文書になる等）は拒否。
   - **導出の欄だけが違うレコードは正本の版を使う（D-116）**。claim の ID は乱数だが、S4 の世代をまたぐ memo（`stages/S4/persist/`）が生の抽出を ID ごと再利用するので、公開済みのジョブを S4 から redo すると同じ claim が同じ ID のまま、後処理の付ける分類だけ違って出てくる。snippet は ID が出典版と本文から決まるので、別のジョブが同じ文を先に正本へ入れていれば同じ ID になる。正本に同じ ID のレコードがあり、違う欄が `harness/ckg/derived.py` の `DERIVED_FIELDS`（claim の `entities`・`claim_type`・推奨の中の `target_entity_id`・`intervention_entity_id`、snippet の `locator`）だけなら、ジョブの版は統合せず、検査も統合も正本の版で行う。報告の `research.canonical` に種類・ID・違う欄が出る。比べた相手が同じ実行の他のジョブの差分にだけあるレコードなら拒否。一覧の外の欄が 1 つでも違えば上のとおり全体を拒否する。一覧は記事を通すために広げない。種別（`claim_type`）が正本の版に戻ると、MC-6 の必須（記事トップに置く claim）が変わることがある。そのときは検査で落ちるので、書き直しはせず、S4 が初めから正本の版を使う作り（ジョブ 3）でやり直す。報告の `gate.render_vs_s10` で、合成の描画とジョブ自身の S10 の描画を頁ごとに比べる。違いが最終改訂の日付・版履歴の行・D-66 の付け替え・出典の所在の表示を超えて読者に見える本文に及ぶときは、`--review` を付けて 1 回だけ流す（S8 の査読）。
3. **除外**（任意）: 誤りと分かっている claim は `--exclude-claim CLM_ID`（繰り返し可）で統合しない。下書きがその claim を使っていれば拒否、統合する claim がそれを参照していれば拒否、どのジョブの差分にも無い ID は誤りとして拒否。
4. **統合**: `--dry-run` を外して同じ指定で流す。公開ロックの下で、全ジョブの載せ直しと article（update）・draft（update）・revision（add、版は前の最大＋1、trigger `refresh`、要約「調査のやり直しによる改訂」）を **1 つの差分で統合**する（全部通るか、何も統合しないか）。統合の後、各ジョブをジョブ DB で DONE に閉じる（FAILED・GATE_BLOCKED は `redo S11,S12` で BUILT に戻し、印の S11 と通常の S12）。event `publish_rewritten` に `with_research` と件数が残る。差分は `data/logs/publish_rewritten/diff_<時刻>/`、計画の作業は `research_<時刻>/`。
5. **描画と公開**:
   ```
   .venv\Scripts\python -I tools\rerender_published.py --slug SLUG1 --slug SLUG2 --stage DIR   # 変わるページを確かめる（git なし）
   .venv\Scripts\python -I tools\rerender_published.py --slug SLUG1 --slug SLUG2 --message "Republish SLUG1 v2, SLUG2 v2 (research redone)"
   ```
   commit・push・リモートの照合までする。`--slug` を付けると他の記事は描き直さない（共通のページ＝トップ・一覧・検索の索引は作り直される）。
6. **照合**: 公開ページが HTTP 200、出典一覧の数、最終改訂の日付、版履歴に新しい版があること。他の記事のページが変わっていないこと（commit の差分のファイル一覧）。`tools/verify_published.py` で根拠を照合する。

## 4. 戻し方

統合を取り消すときは、`CKGStore.rollback(merge_id)`（最後の統合に限る）か、手順 1 の控えに戻す。サイトは `git revert` の commit を push する。ジョブの状態は戻らない（DONE のまま）ので、台帳に書く。
