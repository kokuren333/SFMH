"""Release a publish_pending.json batch that provably did nothing (D-108; THINFIX_DECISION §1).

Operator tool, no model calls. S11 writes ``data/site_build/publish_pending.json``
so that a publication that began is always finished. A batch that failed before
any side effect (for example the render_hash check of a published job that was
redone) stays there and stops every later S11, ``rerender_published.py`` and
``publish_rewritten.py``. This tool moves such a batch aside, and only such a
batch: under the publish lock it checks every condition below and changes
nothing unless all hold.

1. the batch has no ``push_intent`` (S11 never reached the push);
2. the batch belongs to the configured site checkout, the checkout is clean and
   its HEAD equals the remote main (``git ls-remote``);
3. ``CKGStore.recover()`` had nothing to finish (if it rolled a merge forward
   or back, the tool refuses this time: look, then run again), no journal is
   left in a state other than committed / rolled_back, and for every job of the batch
   neither its S11 progress nor the CKG journal of its merge ID records a merge,
   build, commit or push at or after the batch's ``at``;
4. every job of the batch exists and is in a terminal state (FAILED,
   GATE_BLOCKED, DONE) with no owner.

With ``--apply`` the batch file is renamed (never deleted) to
``data/site_build/pending_released/<batch id>_<time>.json`` and an event
``publish_pending_released`` is appended to every job of the batch. The
default is a dry run. A batch with ``push_intent`` is a regular resume point
(e.g. a push that failed for lack of credentials) and is never released here.

Usage: python -I tools/release_pending.py [--apply] [--data-dir DIR] [--config PATH]
Exit code: 0 released (or would be released by a dry run, or no batch), 1 refused.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util  # noqa: E402
from harness.ckg.store import CKGStore  # noqa: E402
from harness.config import load_config  # noqa: E402
from harness.jobs import JobDB  # noqa: E402
from harness.publish.gitops import GitOps  # noqa: E402
from harness.publish.lock import publish_lock  # noqa: E402

EVENT = "publish_pending_released"
TERMINAL = ("FAILED", "GATE_BLOCKED", "DONE")
SIDE_EFFECT_STEPS = ("merge", "build", "commit", "push")
FINISHED_JOURNAL_STATES = ("committed", "rolled_back")


def _time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def check(pending: dict, *, data: Path, repo: Path, store: CKGStore, db: JobDB, git_factory=GitOps) -> list[str]:
    """The unmet conditions (empty: the batch may be released). Read-only except ``store.recover()``."""
    unmet: list[str] = []
    since = _time(pending.get("at"))
    job_ids = pending.get("job_ids")
    if since is None:
        unmet.append(f"束の at が読めない（{pending.get('at')!r}）")
    if not isinstance(job_ids, list) or not job_ids:
        unmet.append("束に job_ids が無い")
        job_ids = []
    # 1. push_intent
    if pending.get("push_intent"):
        unmet.append(f"束に push_intent がある（{pending['push_intent']}）。push の再開待ちなので退けない")
    # 2. site checkout
    if pending.get("repo_dir") != str(repo):
        unmet.append(f"束の repo_dir が設定のサイトのチェックアウトと違う（{pending.get('repo_dir')}）")
    else:
        try:
            git = git_factory(repo, timeout=60)
            if not git.clean():
                unmet.append("site_repo の作業ツリーに変更がある（clean でない）")
            head, remote = git.head(), git.remote_head()
            if not head or head != remote:
                unmet.append(f"site_repo の HEAD がリモートの先頭と一致しない（HEAD {head}、リモート {remote}）")
        except Exception as exc:  # noqa: BLE001 - an unreadable checkout is an unmet condition
            unmet.append(f"site_repo を確かめられない: {type(exc).__name__}: {exc}")
    # 3. CKG merges
    try:
        touched = store.recover()
        if touched:
            unmet.append(f"CKG の recover が途中の統合を仕上げた（{touched}）。中身を確かめてから実行し直す")
        open_journals = [j["merge_id"] for j in store.journals() if j.get("state") not in FINISHED_JOURNAL_STATES]
    except Exception as exc:  # noqa: BLE001
        open_journals = []
        unmet.append(f"CKG の recover が通らない: {type(exc).__name__}: {exc}")
    if open_journals:
        unmet.append(f"やりかけの CKG 統合がある: {open_journals}")
    for job_id in job_ids:
        if not util.is_valid_id(str(job_id), "job"):
            unmet.append(f"束のジョブ ID が不正（{job_id!r}）")
            continue
        path = db.workspace(job_id) / "stages" / "S11" / "progress.json"
        progress = util.read_json(path) if path.exists() else {}
        steps = progress.get("steps") or {}
        for name in SIDE_EFFECT_STEPS:
            at = _time((steps.get(name) or {}).get("at"))
            if name in steps and (at is None or since is None or at >= since):
                unmet.append(f"{job_id}: 束の at 以降に {name} の記録がある（{(steps.get(name) or {}).get('at')}）")
        merge_id = progress.get("merge_id")
        journal = store._read_journal(merge_id) if merge_id and util.is_valid_id(merge_id, "merge") else None
        if journal is not None:
            at = _time(journal.get("at"))
            if at is None or since is None or at >= since:
                unmet.append(f"{job_id}: 束の at 以降の CKG 統合 {merge_id} がある（{journal.get('at')}）")
        # 4. job state
        row = db.get(job_id)
        if row is None:
            unmet.append(f"{job_id}: ジョブ DB に無い")
            continue
        if row["state"] not in TERMINAL:
            unmet.append(f"{job_id}: 状態が {row['state']}（終端 {'/'.join(TERMINAL)} でない）")
        if row["owner"]:
            unmet.append(f"{job_id}: 所有者がいる（{row['owner']}）")
    return unmet


def main(argv=None, *, git_factory=GitOps, clock=util.now_iso) -> int:
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--config", default=str(util.ROOT / "config" / "sfmh.toml"))
    parser.add_argument("--apply", action="store_true", help="rename the batch (default: dry run)")
    args = parser.parse_args(argv)
    data = Path(args.data_dir).resolve()
    config = load_config(Path(args.config))
    repo = Path(config["site"]["build"]["repo_dir"])
    repo = (repo if repo.is_absolute() else util.ROOT / repo).resolve()
    private_dir = data / "site_build"
    pending_path = private_dir / "publish_pending.json"
    with publish_lock(data, timeout=30):
        if not pending_path.exists():
            print(json.dumps({"pending": None, "released": False, "unmet": []}, ensure_ascii=False))
            return 0
        pending = util.read_json(pending_path)
        db = JobDB(data)
        unmet = check(pending, data=data, repo=repo, store=CKGStore(data / "ckg", recover=False), db=db, git_factory=git_factory)
        out = {"pending": pending, "dry_run": not args.apply, "unmet": unmet, "released": False}
        if not unmet and args.apply:
            now = clock()
            stamp = now.replace(":", "").replace("-", "")[:15]
            dest = private_dir / "pending_released" / f"{pending.get('id')}_{stamp}.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                print(f"退避先が既にある: {dest}", file=sys.stderr)
                return 1
            os.replace(pending_path, dest)
            for job_id in pending["job_ids"]:
                db.event(job_id, EVENT, "S11", batch_id=pending.get("id"), batch_at=pending.get("at"),
                         moved_to=str(dest.relative_to(data)), at=now, tool="tools/release_pending.py")
            out.update(released=True, moved_to=str(dest))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    for reason in unmet:
        print("満たさない条件: " + reason, file=sys.stderr)
    return 1 if unmet else 0


if __name__ == "__main__":
    sys.exit(main())
