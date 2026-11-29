# SFMH 入口の搬送仕様（WP-M2-07）

ハブ bot（VM 上の kokuren --clone）の #医学要約（チャンネル ID `1569863514401673361`）と、PC 上の SFMH ハーネスをつなぐ搬送の取り決め。要件の正本は `REQUIREMENTS.md` §3.1・§3.2、決定は D-33（聞き返しは 3 場面）と Q-14 の回答（SFSH の搬送を土台にする）。

**SFSH の経路と設定は変えない（R-3-9）。** SFSH 用の `sfsh_dispatch.py`・`sfsh/_handoff/discord/runner.ps1`・`SFSHWORKER` はそのまま残し、SFMH は別のフォルダ・別の runner・別の予定タスクを使う。

## 1. 全体の流れ

1. 本人が #医学要約 で bot をメンションしてクエリを投稿する。
2. ハブは #医学要約 の投稿を（bot 自身の発言を除いて）すべて受信イベントの JSON にし、`submit` 要求として PC に送る。**メンションの有無・白リスト・症例相談・添付の判定はハーネスが行う**ので、ハブで絞り込まなくてよい。
3. 応答の `notices` を、元の投稿への返信として送り、結果を `outbox_ack` で返す。
4. 応答に `job_id` があれば `start_worker` を送る。
5. ハブは一定の間隔で `outbox_pull` を送り、返ってきた通知を送り、`outbox_ack` で結果を返す。完了報告・失敗報告・聞き返し・取り下げの通知はこの巡回で届く。

bot が送るのは、受付返信（拒否・未対応・重複を含む）、完了報告、失敗報告、聞き返し、見積もりだけである。進捗の途中の通知はハーネスが作らない（R-3-2、D-33）。

## 2. ファイルの置き場所と命名

| もの | 場所 |
|---|---|
| 要求 | `<sfmh>\data\entry\calls\req-<call_id>.json` |
| 応答 | `<sfmh>\data\entry\calls\res-<call_id>.json` |
| PC 側 runner | `<sfmh>\tools\entry\runner.ps1 <call_id>` |
| Python の入口 | `.venv\Scripts\python.exe -I -m harness.entry.runner --call-id <call_id>` |
| 状態（通知・対応表・聞き返し） | `<sfmh>\data\entry\entry.sqlite` |
| runner の記録 | `<sfmh>\data\entry\runner.log.jsonl`（action・call_id・判定・時刻だけ。本文は残さない） |

- `data\` は公開リポジトリに入らない（`tools/check_public_files.py` の `PRIVATE_DIRS`）。
- `call_id` は `[A-Za-z0-9_-]{1,64}`。呼び出しごとに一意にする（例: `<UNIX 秒>-<乱数 8 桁>`）。違反は runner が `RUNNER_BAD_ID` を出して終了コード 2 で拒否する。
- 環境変数 `SFMH_DATA_DIR` があれば `data\` の代わりにそこを使う。

## 3. 原子的な書き込み

- ハブ: 要求は一時名で書いてから `req-<call_id>.json` へ改名する（または完成したファイルを scp で置く）。
- PC: 応答は同じフォルダの一時名に書いてから `res-<call_id>.json` へ改名する。runner は Python が応答を書けなかったときも、エラーの応答を同じ方法で必ず書く。ハブは `res-<call_id>.json` が現れるまでポーリングし、読んだら消してよい。
- 応答は UTF-8（BOM なし）の JSON。ハブは BOM があっても読めるようにしておく（`utf-8-sig`）。
- `submit` の要求は投稿の本文を含むので、runner が読んだ直後に消す。それ以外の要求と読み残しの応答は 2 日後に runner が消す。
- 複数の呼び出しは同時に走ってよい（要求・応答は呼び出しごとの別ファイル。状態は SQLite のトランザクションで守る）。

## 4. 要求と応答（`protocol: "sfmh-entry/1"`）

すべての要求は `{"protocol": "sfmh-entry/1", "action": "<action>", ...}`。`protocol` を省くと `sfmh-entry/1` とみなす。応答は `{"protocol": "sfmh-entry/1", "ok": true|false, "action": "<action>", ...}`。失敗は `ok: false` と `error: {type: "bad_request"|"internal", message}`。応答が投稿の本文を返すことはない。

### 4.1 `submit`（受信イベントを渡す）

```json
{"protocol": "sfmh-entry/1", "action": "submit",
 "event": {"message_id": "1234567890123456789", "channel_id": "1569863514401673361",
           "author_id": "<投稿者の ID>", "text": "<@bot> パーキンソン病のレッドフラッグは",
           "mentioned": true, "reply_to": null,
           "attachments": [{"filename": "list.csv", "content_type": "text/csv", "size": 120, "url": "https://cdn..."}],
           "received_at": "2026-11-29T10:00:00+09:00"}}
```

- ID は文字列で送る（Discord の ID は浮動小数で丸まるため）。
- `mentioned`: bot がメッセージのユーザーメンションに含まれるとき真。返信で bot に通知が飛ぶ場合（Discord の返信の既定）も真になる。
- `text`: 投稿のまま。メンションの記号（`<@id>`・`<@!id>`・`<@&id>`）はハーネスが取り除く。
- `reply_to`: 返信先のメッセージ ID（返信でなければ null）。聞き返しへの返答はこれで判定する（4.7）。
- `attachments`: メタ情報だけ。中身はハブが取りに行かない。

応答:

```json
{"ok": true, "action": "submit", "message_id": "1234567890123456789",
 "decision": "accepted", "reason": "kind:question", "kind": "question",
 "job_id": "job_0123456789abcdef",
 "notices": [{"id": "1234567890123456789.receipt", "kind": "receipt",
              "reply_to": "1234567890123456789", "channel_id": "1569863514401673361",
              "text": "受け付けました（質問クエリ）。型: 分類中／ジョブ: job_…／レーン: L2",
              "job_id": "job_…", "attempt": 1, "lease_until": "2026-11-29T10:05:00+09:00"}]}
```

| decision | 意味 | notices |
|---|---|---|
| `ignored` | メンションなし・白リスト外の投稿者・別チャンネル | なし（何も送らない） |
| `already_processed` | 同じメッセージ ID を処理済み（R-3-6） | なし |
| `rejected` | 症例相談（R-3-12）。本文はどこにも残さない | 拒否の返信 1 通 |
| `unsupported` | 画像・PDF などの添付、本文なし（R-3-11） | 未対応の返信 1 通 |
| `accepted` | 受理。ジョブを作った／重複で既存 URL を返した／聞き返した | 受付返信、重複の返信、聞き返し、見積もりのどれか 1 通 |
| `answer` | 聞き返しへの返答として扱った（4.7） | 返答の受領、または読み取れない旨 |

`notices` は応答の時点で呼び出し側に貸し出してある（4.4）。ハブはすぐ送り、`outbox_ack` で結果を返す。

### 4.2 `outbox_pull`（送るべき通知を受け取る）

```json
{"protocol": "sfmh-entry/1", "action": "outbox_pull", "limit": 20}
```

応答: `{"ok": true, "notices": [<通知>...], "swept": {"completed": n, "failed": n, "clarify": n, "withdrawn": n}}`。返す前にハーネスは sweep を行う。入口から来たジョブの状態をジョブ DB から読み、公開済み（DONE）・失敗（GATE_BLOCKED・FAILED）・取消（CANCELLED）に達したものについて、そのジョブの報告先（10.2）の各投稿に完了報告・失敗報告を 1 度だけ作り、聞き返しを待つジョブ（WAITING_USER）の聞き返しを作り、期限切れの聞き返しを取り下げる。`limit` の上限は `config/entry.toml` の `pull_limit`。

### 4.3 `outbox_ack`（送信結果を返す）

```json
{"protocol": "sfmh-entry/1", "action": "outbox_ack",
 "results": [{"id": "1234567890123456789.receipt", "ok": true, "discord_message_id": "1300000000000000001", "attempt": 1},
             {"id": "job_….completed.1234567890123456789", "ok": false, "error": "HTTP 503", "attempt": 2}]}
```

応答: `{"ok": true, "results": [{"id": ..., "result": "sent"|"already_sent"|"retry"|"undeliverable"|"stale"|"unknown"}]}`。

- 成功は送信済みになり、二度と返らない。同じ成功の ack を 2 回送っても害はない（`already_sent`）。期限切れの後に届いた成功も送信済みとして記録する。
- **聞き返し・見積もりの通知の `discord_message_id` は必ず返す。** 本人の返答（返信先＝この ID）を聞き返しに結びつけるのに使う。
- 失敗は試行回数を数えたまま再送の対象に残り、`retry_backoff_seconds` の待ちの後の `outbox_pull` で同じ通知（同じ `id`・同じ本文）が返る。
- `attempt` を付けると、その後に貸し出し直された通知への古い失敗の ack を無視する（`stale`）。

### 4.4 通知の冪等キーと貸し出し・再送・上限

通知の `id` は送信の冪等キーで、決定的に作る。同じキーの通知は 1 度しか作られない（SQLite の主キー。SFSH の O_EXCL と同じ考え）。

| 通知 | id | kind |
|---|---|---|
| 受付返信・拒否・未対応・重複 | `<message_id>.receipt` | receipt |
| 完了報告 | `<job_id>.completed.<message_id>` | completed |
| 失敗報告 | `<job_id>.failed.<message_id>` | failed |
| 取消の報告 | `<job_id>.cancelled.<message_id>` | failed |
| 実体の候補割れの聞き返し | `<job_id>.clarify.<request_id>` | clarify |
| 訂正対象の聞き返し | `<message_id>.clarify` | clarify |
| バッチの見積もり | `<message_id>.estimate` | estimate |
| 聞き返しの取り下げ | `<聞き返しの id>.withdrawn` | clarify／estimate |
| 返答への返信 | `<返答の message_id>.answer` | clarify／estimate |

完了報告と失敗報告の id に投稿のメッセージ ID が入るのは、同じジョブに相乗りした投稿（R-10-13）それぞれに報告を返すため。

- `outbox_pull`（と `submit` の応答）で返した通知は貸し出し中になる（期限 `lease_seconds`、既定 300 秒）。期限内に ack がなければ、次の `outbox_pull` で再び返る。
- 貸し出しの回数が `max_attempts`（既定 5）に達した通知は、失敗の ack か期限切れの時点で「送信不能」として残る。**送信できなくても記事の公開は取り消さない（R-3-7）。**
- 送信は「少なくとも 1 回」である。ハブが送った直後に ack の前で落ちると、期限切れの後に同じ通知がもう一度返る。ハブは同じ `id` を短い間に二度送らないように手元で覚えておくとよい（任意）。
- 本文は Discord の上限（2000 字）に収めてある。超える内容は先頭を残して要約し、末尾に記事の URL を置く（R-3-5）。分割送信はしない。

### 4.5 `status`

```json
{"protocol": "sfmh-entry/1", "action": "status", "job_id": "job_…"}
{"protocol": "sfmh-entry/1", "action": "status", "message_id": "1234567890123456789"}
```

応答: `{"found": true, "message": {...}, "job": {"id", "kind", "state", "type", "lane", "current_stage", "created_at", "updated_at"}, "messages": [...], "clarifications": [...]}`。見つからなければ `found: false`。

### 4.6 `ping`・`start_worker`

- `ping`: `{"pong": "<PC の時刻>"}`。疎通の確認に使う。
- `start_worker`: 予定タスク `SFMHWORKER` を起動する。応答の `worker` は `started`・`already_running`・`missing`（タスク未登録）。SFSH と同じく、VM からの SSH セッションが切れると子プロセスが消えるので、worker は予定タスクで走らせる。

### 4.7 聞き返しと返答（D-33 の 3 場面だけ）

| 場面 | いつ | 本人の返答 | 無応答 |
|---|---|---|---|
| 実体が複数候補に割れた | S1 が主題の割れを見つけてジョブが WAITING_USER になったとき（sweep で通知。10.3） | 候補の番号（`1`、`２番` など） | 24 時間で取り下げ、ジョブを取消 |
| 訂正対象が特定できない | 受付の段（訂正クエリに自サイトの記事 URL がない） | 対象の記事の URL を含む返信 | 24 時間で取り下げ（ジョブは作らない） |
| バッチの見積もりの承認 | 一括投入の受付 | 「承認」など（やめるときは「取り下げ」） | 24 時間で取り下げ（ジョブは作らない） |

- 返答は、聞き返し（見積もり）のメッセージへの **Discord の返信** として運ぶ。ハブは返信先のメッセージ ID を `reply_to` に入れて `submit` する。ハーネスは `reply_to` が自分の出した聞き返しの Discord メッセージ ID（`outbox_ack` で受け取ったもの）に当たれば、新しいクエリではなく返答として扱う。
- 返答も白リストの投稿者・#医学要約・メンションありに限る（R-3-1）。Discord の返信は既定で bot に通知が飛ぶので、`mentioned` は真になる。
- 期限の 24 時間は暫定（Q-05、`config/entry.toml` の `[clarify] timeout_hours`）。
- それ以外の場面では聞き返さない（鮮度巡回の範囲が読めないときは、受付返信に注記を付けてそのまま進める）。

## 5. 巡回の間隔の目安

- `outbox_pull`: 30〜60 秒ごと。完了報告の遅れはこの間隔だけで、ジョブの所要時間（数十分）に比べて小さい。
- 応答ファイルのポーリング: 0.5〜1 秒ごと、上限 120 秒。`submit` は通常 1 秒前後で返る。
- 429 などで送れなかったときは ack で失敗を返すだけでよい。再送の間隔はハーネス側で伸ばす。

## 6. VM 側（ハブ）がやること

参照実装は `tools/entry/hub_reference/sfmh_dispatch.py`（標準ライブラリだけ。搬送は差し替え可能で、試験ではローカルのフォルダと runner の直接呼び出しに差し替えている）。

1. #医学要約（`1569863514401673361`）の投稿を受け取ったら、bot 自身の発言を除いて 4.1 の受信イベントにし、`submit` を送る。メンションの判定は「bot がユーザーメンションに含まれるか」だけを `mentioned` に入れ、絞り込みはしない。
2. 応答の `notices` を、各通知の `reply_to` のメッセージへの返信として、`channel_id` のチャンネルに送る。送った結果を `outbox_ack` で返す（聞き返し・見積もりは `discord_message_id` が必須）。
3. 応答に `job_id` があれば `start_worker` を送る。
4. 30〜60 秒ごとに `outbox_pull` → 送信 → `outbox_ack` を繰り返す。
5. 搬送: SFSH と同じく、要求を PC の `data\entry\calls\req-<call_id>.json` に置き、`powershell -NoProfile -ExecutionPolicy Bypass -File <sfmh>\tools\entry\runner.ps1 <call_id>` を SSH で起動し、`res-<call_id>.json` をポーリングして読む（参照実装の `SshFileTransport`）。
6. 白リストの値（本人の Discord ユーザー ID）はハブに持たせなくてよい。PC 側で環境変数 `SFMH_DISCORD_USER_IDS`（カンマ区切り）か、非公開ファイル `data\reception\allowlist.toml`（`user_ids = ["..."]`）で与える。runner は SSH のセッションから起動されるので、環境変数を使うならユーザー環境変数として登録しておくか、非公開ファイルを使う。
7. SFSH の `sfsh_dispatch.py`・#物語要約の経路・設定は変えない。SFMH 用の dispatch は別ファイル（例: `sfmh_dispatch.py`）として足す。

## 7. PC 側の準備（一度だけ）

1. `tools\entry\register_worker_task.ps1` を手で実行して予定タスク `SFMHWORKER` を登録する（`-DryRun` で確認だけもできる）。タスクの中身は `tools\entry\run_worker.bat`（`.venv\Scripts\python.exe -I -m harness worker --until-idle` を、空振りが 3 回続くまで 20 秒おきに繰り返す）。
2. 白リストを 6 の方法で与える。チャンネル ID は `config/entry.toml` から入る。
3. `ping` で疎通を確かめる。

## 8. PC だけで試す（模擬ハブ）

`tools/entry/mock_hub.py` は参照実装の dispatch に、ローカルの搬送と、送信を `data\entry\mock_discord.jsonl` に書くだけの偽の Discord をつないだもの。Discord には何も送らない。

```
set SFMH_DISCORD_USER_IDS=<本人の ID>
.venv\Scripts\python.exe -I tools\entry\mock_hub.py post "パーキンソン病のレッドフラッグは" --via-ps1
.venv\Scripts\python.exe -I tools\entry\mock_hub.py poll --every 30 --until-empty-after 0
.venv\Scripts\python.exe -I tools\entry\mock_hub.py sent
```

`--via-ps1` は VM と同じく `runner.ps1` を通す。付けなければ Python の runner をその場で呼ぶ。`--no-worker` は `start_worker` を送らない（worker を手で走らせるとき）。聞き返しへの返答は `post "1" --reply-to <mock_discord.jsonl の聞き返しの id>`。

## 9. 途中で落ちたときの扱い（受付の記録からジョブ作成まで）

受理した投稿は、ジョブの作業に入る前に `entry.sqlite` に「受付中」（`creating`）の記録を書く。記録には前もって決めたジョブ ID と受信イベントを入れる（イベントは受付中の間だけ持ち、終わったら消す）。

- ジョブ作成の差し込み口は、このジョブ ID を `job_id=` で受け取り、その ID でジョブを作る。同じ ID のジョブがすでにあれば作らずにそれを返す。どこで落ちても、やり直しは同じ ID を使うのでジョブは 2 件にならない。
- 受付中の記録の持ち主が `[recovery] takeover_seconds`（60 秒）を過ぎても終えていなければ、落ちたとみなして引き継ぐ。引き継ぐのは、同じメッセージの `submit` の再送か、`outbox_pull` の sweep のどちらか 1 つだけ（SQLite の条件つき更新で 1 回に限る）。60 秒より前の再送は「処理中」とみなして `already_processed` を返す。
- 受付の記録（`data/reception/seen`）は済んだのに受付中の記録を書く前に落ちた場合は、sweep には材料がないので、再送でだけ戻る。ハブは `submit` が失敗（応答なし・`ok: false` で `internal`）したら、65 秒以上あけて同じイベントをもう一度送る（参照実装は 3 回まで）。同じイベントの再送は何回でも安全である。
- 拒否・未対応も、返信の通知を書いてから処理済みの記録を書くので、間で落ちても再送で返信が 1 通だけ出る。

## 10. ジョブ側との結線（P2、WP-M2-07B）

### 10.1 ジョブ作成とメッセージ ID の冪等（二重の記録の順序と正本）

ジョブ作成の差し込み口の既定は WP-M2-05 の `harness.jobs.entry.DedupeJobCreator`（`harness/entry/ports.py` の `default_job_creator`）。受付→投入時の重複照合（同じ問い・公開済みの記事・相乗り・「更新」の明示）を通ってからジョブを作る。メッセージ ID の記録は 3 か所にあり、次の順に書く。

1. 受付の記録（`data/reception/seen`、R-3-6）: 判定と時刻だけ。
2. 入口の「受付中」（`entry.sqlite` の `messages`、9 節）: 前もって決めたジョブ ID と受信イベント。
3. ジョブ DB の `intake_messages`: ジョブの作成（または相乗り・重複の判定）と **同じトランザクション** で書く。予約したジョブ ID でジョブを作り、同じメッセージ ID・同じジョブ ID の再試行には、最初の判定（作成・相乗り・重複と既存の URL）をそのまま返す。
4. 入口の記録を「受付済み」（`open`）か「閉じた」（`closed`）にし、受付返信の通知を書く。

**正本**: そのメッセージが何になったか（どのジョブを作ったか、相乗りしたか、重複だったか）はジョブ DB の `intake_messages` が正本。入口の `entry.sqlite` は、返信の送り先と送ったかどうかの正本で、ジョブについてはジョブ DB の答えを写すだけである。途中で落ちても、やり直しは同じ予約 ID でジョブ DB に聞き直すので、二つの記録は食い違わない（ジョブ 0 件にも 2 件にもならない）。

### 10.2 報告の宛先

完了報告・失敗報告は、ジョブの報告先（`JobDB.report_targets`）の各投稿に 1 通ずつ返す。報告先は、そのジョブを作った投稿、投入時に相乗りした投稿、S1 の後に同じ重複キーで寄せられたジョブの投稿である。

- 寄せられたジョブ（S1 の後の相乗り）は記事を書かずにすぐ DONE になるが、その投稿への報告は寄せた先のジョブ（`JobDB.report_root`）が終わるまで待つ。寄せた先が FAILED・GATE_BLOCKED・CANCELLED で終われば、相乗りした投稿にも失敗報告が届く。
- 通知の冪等キーは `<報告するジョブ>.<completed|failed|cancelled>.<投稿の message_id>`。入口が対応表に持つ投稿は報告と同時に閉じるので、同じ投稿に 2 通は出ない。ジョブ DB にだけある報告先（入口を通らない投入）にも、`reply_to` と `channel_id` があれば 1 度だけ返す。
- 重複（公開済みの同じ問い）は受付返信に既存の記事の URL を出し、ジョブを作らない（R-3-3）。S1 の後に既存の記事に当たったジョブは、完了報告で既存の URL を返す。
- 「更新」を明示した再投入（refresh）は、受付返信に対象の記事の URL とともに「更新の依頼として受け付けた」ことを出す。M2 は差分の更新をせずに DONE で閉じるので、完了報告は記事が変わっていないことを伝える。

### 10.3 聞き返し 場面 1（実体が複数候補）をジョブ側から出す

- S1（`harness/research/entity_clarify.py`）はモデルを呼ぶ前に、入力を主題の語（末尾の「とは」などを外す）にし、CKG の名前・別名の一致で **互いに同一候補（`same_as_candidates`）でない 2 件以上の実体** に当たるかを見る。入力がどれかの実体の正式名と一致するときや、長い入力（`[entity_clarify] max_input_chars`）は割れとみなさない。モデルは呼ばない。
- 入口から来たジョブ（入力に `interactive: true`）は、`clarify/request.json`（`request_id = "s1-entity"`、候補の表示名 `options`、候補の実体 `candidates`）を書いて止まる。executor はジョブを WAITING_USER に移し、S1 は未完了（`WAITING`）のまま残す。返答（番号）で `clarify/answer-s1-entity.json` が書かれてジョブが再開すると、S1 は選ばれた候補の名前を主題の語に添えて（例「多発性硬化症（MS）」）分類から続ける。24 時間返答がなければ取り下げ、ジョブは取消。
- 聞き返せない投入（CLI、`[entity_clarify] enabled = false`）は聞かずに、分類モデルが選んだ主題で続け、割れた候補を S1 出力の `subject_clarification`（`decided_by: "default"`、候補、モデルの主題が候補のどれに当たったか）に残す。

### 10.4 実データで試す前の確認（P3）

worker（`python -m harness worker`）が拾うのは、QUEUED と BUILT（失敗した段がない）だけで、RUNNING・PUBLISHING のうち持ち主の止まったものは QUEUED・BUILT に戻してから拾う。GATE_BLOCKED・FAILED・CANCELLED・DONE・WAITING_USER は、`resume`・`redo` か聞き返しの返答でしか動かない。したがって、投入の直前に、ジョブ DB に QUEUED・BUILT・RUNNING・PUBLISHING のジョブが 1 件もないことを読み取り専用で確かめれば、worker はその後に入口から投入したジョブだけを処理する。
