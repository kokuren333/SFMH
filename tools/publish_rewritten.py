"""Publish rewritten drafts of already published articles (WS-9; SFMH_PUBLISH_STATE CP-0).

Operator tool. A rewrite job (``redo --from S7`` on a published article) ends
BUILT or GATE_BLOCKED, but the regular S11 cannot publish it (the old S11
progress, the job diff's ``add`` ops, and a failed S11 leaves
``publish_pending.json``). This tool takes only the draft body from the job's
workspace, refers to the canonical CKG for everything else (the job's CKG diff
is never merged), checks it with the existing gate functions and merges
``article`` (update) + ``draft`` (update) + one new ``revision`` (add) under the
publish lock, the same way ``tools/apply_number_presentation.py --spec`` does.

Preconditions (refused otherwise): the job is BUILT or GATE_BLOCKED (or FAILED
in S11 after S9, below) and not owned; ``draft.json`` exists in the workspace; no ``publish_pending.json``; the
canonical CKG has the article and the job's draft record names the same
article; every claim the draft (and the job's machine pages) refers to is an
active claim of the canonical CKG.

``--edits PATH`` (optional; format fixed by the orchestrator)::

    {"<slug>": {"job_id": "job_...", "edits": [
      {"op": "insert", "page": "top" | "<module>", "slot": "<top slot>" | "blocks",
       "after_index": <int, -1 = first>, "block": {<draft block>}, "why": "..."},
      {"op": "replace", "page": ..., "slot": ..., "block_index": <int>,
       "old_text": "<current block text, exact>", "block": {<new block>}, "why": "..."}]}}

Indexes refer to the draft before the spec is applied (several edits on one
slot are resolved by rebuilding the slot from the original order). Accepted
only if (a) no deletion (ops other than insert / replace are refused), (b) a
replace matches ``old_text`` and keeps every claim of the old block, (c) every
claim of an edited block is active in the canonical CKG, in the job's candidate
pool (``s7_write.candidate_claims`` over ``reuse_entities``) and not in the
draft's ``meta.excluded_claim_ids``, (d) each such claim passes the per-claim
MC-2 (``gate.checks.claim_number_check``), (e) the edited draft matches the
draft schema and (f) no check fails that did not fail on the unedited draft.

Gate (conditions unchanged, existing functions only): S8's machine checks
(``gate.checks.run_checks`` with S8's job record: s5, s1, type_def, job_claims)
and S9 itself (``gate.s9_gate.run``) with the repair budget spent
(returns = ``quality.gate_repair_limit``), so ``repair_only_failures`` become
residuals and, with ``--review``, S8's review (``gate.s8_review.run``: same
function, prompt and model) runs once on the final draft and S9 applies D-65 to
its defects. Articles whose text the spec changed and GATE_BLOCKED jobs are not
merged without ``--review``. The build check is S10's (render, throw-away
build, site checks).

Merge (not ``--dry-run``): under the publish lock, article update
(claim_usage / citations / pinned_source_versions recomputed with
``s7_write.claim_usage``, latest_revision, updated_at), draft update, revision
add (version = previous max + 1, trigger ``template``). Every job given must
pass, otherwise nothing is merged. The final body is written back to the job's
``draft.json`` (the previous file is kept next to it). Then each merged job is
closed through the job DB so that no worker takes it to S11: a GATE_BLOCKED job
is first moved to BUILT with ``JobDB.redo(job, ["S11", "S12"])``; the job is
claimed for publication (``JobDB.claim``) and the executor runs S11 = a marker
stage that records this merge, and the regular S12 report; the job ends DONE.
An event ``publish_rewritten`` is appended. Re-render and push afterwards with
``tools/rerender_published.py`` (printed at the end).

``--with-research`` (D-109; THINFIX_DECISION §2 (b)): for a job that redid the
research of a published article (``redo --from S2``..``S4``). The job's new
sources, versions, snippets, claims and entities are laid onto the canonical
CKG with ``harness.publish.republish`` (new records added, identical ones
skipped, entity aliases unioned, duplicate sources re-pointed with D-66; an
immutable record that differs from the canonical one refuses everything). The
claim check, the candidate pool, S8's machine checks, S9 and the build check
then run on canonical + the research of every job given; the merge diff holds
the research records and the article / draft / revision, so all jobs merge or
none. The revision is trigger ``refresh``, summary 「調査のやり直しによる改訂」.
A record with the ID of a canonical record that differs from it only in the
fields a re-derivation of the same extraction may change (D-116,
``harness.ckg.derived``: a claim's entities / claim_type / recommendation
entity IDs, a snippet's locator) uses the canonical version: the checks see
the canonical record and it is not in the merge diff. The report lists such
records per job (``research.canonical``: ID and differing fields) and, under
``gate.render_vs_s10``, compares each page of the composite render with the
job's own S10 render (``render/<slug>.json``) so that the operator can see
whether anything a reader sees changed beyond the date, the revision history,
a D-66 re-pointed source and a snippet's locator.
``--exclude-claim ID`` (repeatable, only with ``--with-research``) leaves a
claim of the job diff out; a draft that uses it, a merged claim that refers to
it, or a name found in no job's diff refuses. The CKG merge's own checks
(``merge.plan_merge``) run in ``--dry-run`` too, and the report lists the plan
per job (add / update / skip / excluded / rejected with IDs).

A job FAILED in S11 after S9 passed on its current ``draft.json`` and S10
rendered it (a redone published job stopped by S11's render_hash guard) is
accepted like a BUILT one, with or without ``--with-research``.

Usage: python -I tools/publish_rewritten.py --job JOB [--job JOB ...] [--edits PATH]
           [--review] [--dry-run] [--report PATH] [--with-research [--exclude-claim ID ...]]
"""
from __future__ import annotations

import argparse
import copy
import difflib
import html
import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util  # noqa: E402
from harness.ckg.diff import DiffWriter  # noqa: E402
from harness.ckg.merge import load_diff, plan_merge  # noqa: E402
from harness.ckg.store import CKGStore, CKGView  # noqa: E402
from harness.config import load_config  # noqa: E402
from harness.errors import MergeRejected  # noqa: E402
from harness.gate import checks as C  # noqa: E402
from harness.gate import s8_review, s9_gate  # noqa: E402
from harness.jobs import JobDB  # noqa: E402
from harness.publish import republish as RP  # noqa: E402
from harness.publish import source_identity as SI  # noqa: E402
from harness.publish.lock import publish_lock  # noqa: E402
from harness.services import Services  # noqa: E402
from harness.sources.cache import SourceCache  # noqa: E402
from harness.write import disclosure as D  # noqa: E402
from harness.write import draft as DR  # noqa: E402
from harness.write.render import render_article  # noqa: E402
from harness.write.s7_write import candidate_claims, claim_usage, reuse_entities  # noqa: E402

TOOL = "tools/publish_rewritten.py"
EVENT = "publish_rewritten"
# Closest trigger of the revision schema enum (new / correction / refresh / batch / template):
# the rewrite comes from a change of the writing rules (prompts and writing_skills fragments),
# not from new evidence (refresh), a reader correction (correction, needs an outcome),
# a first version (new) or a batch.
TRIGGER = "template"
SUMMARY = "文章の書き直し（WS-9）"
SUMMARY_EDITS = "文章の書き直し（WS-9）と、落ちた事実の補い"
# --with-research (D-109): the rewrite rests on new evidence from a redone research.
TRIGGER_RESEARCH = "refresh"
SUMMARY_RESEARCH = "調査のやり直しによる改訂"
STATES = ("BUILT", "GATE_BLOCKED")
EDITABLE_TOP = tuple(s for s in DR.TOP_SLOTS if s not in DR.MACHINE_SLOTS and s != "glossary")
_LOC_RE = re.compile(r"(?<![a-z0-9_])([a-z0-9_]+)/([a-z_]+)\[(\d+)\]")


class Refused(Exception):
    """A precondition does not hold; the job is not checked further."""


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def _stage_out(ws: Path, stage: str) -> dict | None:
    path = ws / "stages" / stage / "output.json"
    if not path.exists():
        return None
    out = util.read_json(path)
    return out if isinstance(out, dict) else None


def block_claims(block: dict) -> set[str]:
    ids = set(block.get("claim_ids") or []) | set(block.get("absolute_claim_ids") or [])
    for text in DR.block_texts(block):
        ids |= {cid for cid, _p in DR.num_refs(text)}
    return ids


def body_claims(body: dict) -> set[str]:
    ids: set[str] = set()
    for _p, _s, _i, block in DR.iter_blocks(body):
        ids |= block_claims(block)
    for item in (body.get("top") or {}).get("glossary") or []:
        ids |= set(item.get("claim_ids") or [])
        ids |= {cid for cid, _p in DR.num_refs(item.get("definition") or "")}
    return ids


def machine_claims(article: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for u in article.get("claim_usage") or []:
        if u.get("slot") == "machine":
            out.setdefault(u["page"], []).append(u["claim_id"])
    return out


def failed_after_s9(row: dict, ws: Path) -> bool:
    """FAILED in S11 after S9 passed on the current draft and S10 rendered it (D-109).

    The regular S11 refuses a redone published job (render_hash, D-66); such a
    job is as ready as a BUILT one.
    """
    if row["state"] != "FAILED" or row["current_stage"] != "S11":
        return False
    s9 = _stage_out(ws, "S9") or {}
    body = DR.load(ws)
    return (s9.get("passed") is True and body is not None and s9.get("draft_hash") == util.sha256_json(body)
            and any((ws / "render").glob("*.json")))


def load_job(db: JobDB, store: CKGStore, data: Path, job_id: str, *, research: "RP.ResearchPlan | None" = None,
             view_dir: Path | None = None, excluded=()) -> dict:
    """Everything the tool reads from the job; raises Refused when a precondition fails.

    With ``research`` (``--with-research``) the job's article and draft records
    come from the planned (D-66 remapped) diff, the body gets the same ID
    substitution, and claims are looked up in the composite ``view_dir``
    (canonical + the research of every job given) instead of the canonical CKG.
    """
    row = db.get(job_id)
    if row is None:
        raise Refused(f"{job_id}: ジョブが無い")
    ws = db.workspace(job_id)
    if row["state"] not in STATES and not failed_after_s9(row, ws):
        raise Refused(f"{job_id}: 状態が {row['state']}/{row['current_stage']}（BUILT か GATE_BLOCKED、"
                      "または S9 合格の後に S11 で FAILED のときだけ扱う）")
    if row["owner"]:
        raise Refused(f"{job_id}: 実行中の所有者がいる（{row['owner']}）")
    body = DR.load(ws)
    if body is None:
        raise Refused(f"{job_id}: 作業フォルダに draft.json が無い")
    if (data / "site_build" / "publish_pending.json").exists():
        raise Refused("data/site_build/publish_pending.json がある（先に片づける）")
    s7 = _stage_out(ws, "S7") or {}
    jw = DiffWriter(ws)
    if research is not None:
        if not research.ok:
            raise Refused(f"{job_id}: 調査の差分を載せ直せない: " + "; ".join(research.rejected[:5])
                          + (f" ほか {len(research.rejected) - 5} 件" if len(research.rejected) > 5 else ""))
        if research.mapping:  # article / draft / claims from the D-66 remapped copy
            jw = DiffWriter(Path(research.diff_dir).parent)
            body = SI._substitute(body, research.mapping)
            body = SI._fix_draft({"body": body}, SI.RemapPlan.from_dict(research.remap))["body"]
    job_articles = list(jw.iter("article"))
    job_drafts = list(jw.iter("draft"))
    article_id = s7.get("article_id") or (job_articles[0]["id"] if job_articles else None)
    if not article_id:
        raise Refused(f"{job_id}: 記事の id が分からない（S7 の出力も差分の article も無い）")
    canonical = store.get("article", article_id)
    if canonical is None:
        raise Refused(f"{job_id}: 正本の CKG に記事 {article_id} が無い")
    if canonical.get("status") not in ("published", "updating"):
        raise Refused(f"{job_id}: 正本の記事の状態が {canonical.get('status')}（公開中ではない）")
    job_draft = next((d for d in job_drafts if d.get("id") == article_id), None)
    if job_draft is None or job_draft.get("article_id") != article_id:
        raise Refused(f"{job_id}: ジョブの draft の article_id が正本の記事 {article_id} と一致しない")
    job_article = next((a for a in job_articles if a.get("id") == article_id), None)
    if job_article is None:
        raise Refused(f"{job_id}: ジョブの差分に記事 {article_id} の article が無い")
    if job_article.get("slug") != canonical.get("slug"):
        raise Refused(f"{job_id}: slug が正本（{canonical.get('slug')}）と違う（{job_article.get('slug')}）")
    canonical_draft = store.get("draft", article_id)
    if canonical_draft is None:
        raise Refused(f"{job_id}: 正本の CKG に記事の draft が無い")
    refs = body_claims(body) | {c for ids in machine_claims(job_article).values() for c in ids}
    used_excluded = sorted(refs & set(excluded))
    if used_excluded:
        raise Refused(f"{job_id}: draft が --exclude-claim の claim を使っている: {used_excluded}")
    with tempfile.TemporaryDirectory(prefix="sfmh-pr-empty-") as empty:
        view = CKGView(store, view_dir if view_dir is not None else empty)
        bad = sorted(c for c in refs if (view.get("claim", c) or {}).get("status", "missing") != "active")
    if bad:
        where = "正本の CKG と調査の差分" if research is not None else "正本の CKG"
        raise Refused(f"{job_id}: draft が参照する claim が{where} に active で無い: {bad}")
    return {"job_id": job_id, "state": row["state"], "ws": ws, "body": body, "article_id": article_id,
            "slug": canonical["slug"], "canonical": canonical, "canonical_draft": canonical_draft,
            "job_article": job_article, "draft_record_matches": job_draft.get("body") == body,
            "s1": _stage_out(ws, "S1"), "s5": _stage_out(ws, "S5"), "s7": s7,
            "input": util.read_json(ws / "input.json") if (ws / "input.json").exists() else {},
            "job_claim_ids": [c["id"] for c in jw.iter("claim") if c["id"] not in set(excluded)],
            "research": research}


# ---------------------------------------------------------------------------
# Spec (edits)
# ---------------------------------------------------------------------------

def _slot_blocks(body: dict, page: str, slot: str) -> list | None:
    if page == "top":
        if slot not in EDITABLE_TOP:
            return None
        return body["top"].setdefault(slot, [])
    if slot != "blocks" or page not in (body.get("modules") or {}):
        return None
    return body["modules"][page].setdefault("blocks", [])


def candidate_ids(job: dict, view: CKGView) -> set[str]:
    """S7's pool: the job's own claims plus canonical claims on the reuse entities."""
    s1 = job["s1"] or {}
    type_id = job["canonical"].get("article_type")
    entities = sorted(reuse_entities(job["canonical"].get("entities") or [], s1.get("pico"), type_id))
    return {c["id"] for c in candidate_claims(SimpleNamespace(workspace=job["ws"]), view, entities)}


def apply_edits(job: dict, edits: list, view: CKGView) -> tuple[dict, list[dict], list[str], dict]:
    """``(new body, edit records, errors, index map {(page, slot): {old: new}})``."""
    body = copy.deepcopy(job["body"])
    errors: list[str] = []
    records: list[dict] = []
    groups: dict[tuple[str, str], dict] = {}
    excluded = set(((job["body"].get("meta") or {}).get("excluded_claim_ids")) or [])
    pool = candidate_ids(job, view)
    edited: list[tuple[str, dict]] = []
    for n, e in enumerate(edits):
        where = f"edit[{n}]"
        if not isinstance(e, dict):
            errors.append(f"{where}: 編集が object でない")
            continue
        op, page, slot = e.get("op"), e.get("page"), e.get("slot")
        if op not in ("insert", "replace"):
            errors.append(f"{where}: op {op!r} は受け付けない（insert と replace だけ。削除はしない）")
            continue
        if not isinstance(e.get("block"), dict):
            errors.append(f"{where}: block が無い")
            continue
        if not str(e.get("why") or "").strip():
            errors.append(f"{where}: why が無い")
            continue
        blocks = _slot_blocks(job["body"], page, slot) if isinstance(page, str) and isinstance(slot, str) else None
        if blocks is None:
            errors.append(f"{where}: 編集できる場所ではない（{page}/{slot}）")
            continue
        g = groups.setdefault((page, slot), {"replace": {}, "insert": {}, "n": len(blocks)})
        if op == "insert":
            at = e.get("after_index")
            if not isinstance(at, int) or isinstance(at, bool) or not -1 <= at < len(blocks):
                errors.append(f"{where}: after_index {at!r} が範囲外（-1〜{len(blocks) - 1}）")
                continue
            g["insert"].setdefault(at, []).append(copy.deepcopy(e["block"]))
            edited.append((f"{page}/{slot} insert after [{at}]", e["block"]))
        else:
            i = e.get("block_index")
            if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(blocks):
                errors.append(f"{where}: block_index {i!r} が範囲外")
                continue
            if i in g["replace"]:
                errors.append(f"{where}: {page}/{slot}[{i}] を 2 回置き換えている")
                continue
            old = blocks[i]
            if old.get("text") != e.get("old_text"):
                errors.append(f"{where}: {page}/{slot}[{i}] の old_text が今のブロックの text と一致しない")
                continue
            lost = sorted(block_claims(old) - block_claims(e["block"]))
            if lost:
                errors.append(f"{where}: {page}/{slot}[{i}] の置き換えで元の claim が消える: {lost}")
                continue
            g["replace"][i] = copy.deepcopy(e["block"])
            edited.append((f"{page}/{slot}[{i}] replace", e["block"]))
        records.append({"op": op, "page": page, "slot": slot,
                        "index": e.get("after_index") if op == "insert" else e.get("block_index"),
                        "claims": sorted(block_claims(e["block"])), "why": e.get("why")})
    index_map: dict[tuple[str, str], dict[int, int]] = {}
    for (page, slot), g in groups.items():
        original = _slot_blocks(job["body"], page, slot)
        out, mapping = [], {}
        for blk in g["insert"].get(-1, []):
            out.append(blk)
        for i, blk in enumerate(original):
            mapping[i] = len(out)
            out.append(g["replace"].get(i, copy.deepcopy(blk)))
            out.extend(g["insert"].get(i, []))
        index_map[(page, slot)] = mapping
        target = _slot_blocks(body, page, slot)
        target[:] = out
    for where, block in edited:
        for cid in sorted(block_claims(block)):
            claim = view.get("claim", cid)
            if claim is None or claim.get("status", "active") != "active":
                errors.append(f"{where}: claim {cid} が正本の CKG に active で無い")
                continue
            if cid not in pool:
                errors.append(f"{where}: claim {cid} はこのジョブの候補（S7 の candidate_claims）に無い")
            if cid in excluded:
                errors.append(f"{where}: claim {cid} は draft の excluded_claim_ids にある")
            _n, failures = C.claim_number_check(claim, body, view)
            errors += [f"{where}: MC-2: {f}" for f in failures]
    errors += [f"スキーマ: {x}" for x in DR.errors(body)]
    return body, records, errors, index_map


def remap(detail: str, index_map: dict) -> str:
    """Move a detail's ``page/slot[i]`` locations from the unedited draft to the edited one."""
    def repl(m):
        mapping = index_map.get((m.group(1), m.group(2)))
        if not mapping:
            return m.group(0)
        i = int(m.group(3))
        return f"{m.group(1)}/{m.group(2)}[{mapping.get(i, i)}]"
    return _LOC_RE.sub(repl, detail)


def failure_set(results: list[dict]) -> set[str]:
    return {f"{r['id']}: {d}" for r in results if not r["passed"] and r.get("blocking") != "record"
            for d in (r["details"] or ["(詳細なし)"])}


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def propose(store: CKGStore, view: CKGView, job: dict, body: dict, now: str, rev_id: str,
            summary: str, type_def: dict, recompute_caveats: bool, trigger: str = TRIGGER) -> dict:
    canonical, job_article = job["canonical"], job["job_article"]
    body = copy.deepcopy(body)
    pages = list(job_article.get("pages") or canonical.get("pages") or [])
    module_claims = machine_claims(job_article)
    usage, citations, pinned = claim_usage(body, pages, module_claims, view)
    caveats_changed = False
    if recompute_caveats:  # S7's assemble: derived from the conclusion and the used claims
        conclusion_ids = [cid for b in body["top"].get("conclusion") or [] for cid in b.get("claim_ids") or []]
        conclusion = [c for c in (view.get("claim", i) for i in dict.fromkeys(conclusion_ids))
                      if c and c.get("claim_type") == "conclusion"]
        used = [c for c in (view.get("claim", u["claim_id"]) for u in usage) if c]
        caveats = D.conclusion_caveats(conclusion, used, view, type_def)
        caveats_changed = caveats != body.get("conclusion_caveats")
        body["conclusion_caveats"] = caveats
    article = dict(canonical, pages=pages, claim_usage=usage, citations=citations,
                   pinned_source_versions=pinned, latest_revision=rev_id, updated_at=now)
    if "disclosure" in job_article:
        article["disclosure"] = job_article["disclosure"]
    old_used = {u["claim_id"] for u in canonical.get("claim_usage") or []}
    new_used = {u["claim_id"] for u in usage}
    revs = [r for r in store.iter("revision") if r.get("article_id") == canonical["id"]]
    version = max([r.get("version", 0) for r in revs] or [0]) + 1
    revision = {"id": rev_id, "record_type": "revision", "schema_version": 1, "article_id": canonical["id"],
                "version": version, "date": now, "trigger": trigger, "summary": summary,
                "changed_claim_ids": sorted(old_used ^ new_used), "correction_outcome": None}
    ignore = {"claim_usage", "citations", "pinned_source_versions", "latest_revision", "updated_at",
              "pages", "disclosure", "status"}
    differs = sorted(k for k in set(canonical) | set(job_article)
                     if k not in ignore and canonical.get(k) != job_article.get(k))
    return {"article": article, "draft": DR.to_record(canonical["id"], body), "revision": revision,
            "body": body, "version": version, "caveats_changed": caveats_changed,
            "usage_matches_job_article": (usage, citations, pinned) == (
                job_article.get("claim_usage"), job_article.get("citations"),
                job_article.get("pinned_source_versions")),
            "claims_added": sorted(new_used - old_used), "claims_removed": sorted(old_used - new_used),
            "pages_before": canonical.get("pages"), "pages_after": pages,
            "article_fields_differing_from_job": differs}


class ToolCtx:
    """Stage context for calling S8 / S9 on a scratch workspace.

    ``workspace`` holds the final draft.json and a CKG diff with the proposed
    article / draft / revision and canonical copies of the job's claims (so
    ``s8_review.job_claims`` sees what S8 sees). Earlier stage outputs (S1, S5,
    S7) are read from the job's workspace; ``overrides`` replaces any of them.
    """

    def __init__(self, workspace: Path, job: dict, services, stage: str, *,
                 overrides: dict | None = None, memo_dir: Path | None = None):
        self.workspace = Path(workspace)
        self.job_id = job["job_id"]
        self.stage = stage
        self.services = services
        self.input = job["input"]
        self.clock = util.now_iso
        self._job_ws = job["ws"]
        self._overrides = overrides or {}
        self._memo_dir = memo_dir
        self.memo_hits: list[str] = []

    def outputs(self, stage: str) -> dict:
        if stage in self._overrides:
            return self._overrides[stage]
        out = _stage_out(self._job_ws, stage)
        if out is None:
            raise KeyError(stage)
        return out

    def memo(self, key, fn):
        if self._memo_dir is None:
            return fn()
        path = self._memo_dir / f"{key}.json"
        if path.exists():
            self.memo_hits.append(key)
            return util.read_json(path)["value"]
        value = fn()
        util.atomic_write_json(path, {"value": value, "at": util.now_iso(), "job_id": self.job_id})
        return value

    def checkpoint(self, name):
        return None


def scratch(tmp: Path, store: CKGStore, job: dict, proposal: dict, view_dir: Path | None = None) -> int:
    """Write the scratch workspace for S8/S9/S10; returns the number of job claims copied.

    With research (``job["research"]``), the workspace diff holds the job's own
    research records as the composite ``view_dir`` shows them (canonical +
    the research of every job given), so the checks see canonical + diff.
    """
    util.atomic_write_json(DR.draft_path(tmp), proposal["body"])
    w = DiffWriter(tmp, base=store)
    w.update(proposal["article"])
    w.update(proposal["draft"])
    w.add(proposal["revision"])
    if job.get("research") is not None:
        RP.write_own(job["research"], w, CKGView(store, view_dir), store)
        return sum(1 for _ in w.iter("claim"))
    copied = 0
    for cid in job["job_claim_ids"]:
        rec = store.get("claim", cid)
        if rec is not None:
            w.update(rec)
            copied += 1
    return copied


def machine_s8(ctx, services) -> dict:
    """S8 without the review call: the same render and ``run_checks`` with S8's job record."""
    ckg = s8_review.ckg_view(ctx)
    article, body, type_id = s8_review.load_article(ctx, ckg)
    type_def = s8_review.load_type_def(type_id, services)
    rendered = render_article(article, body, ckg, services.config, type_def=type_def)
    s5 = s8_review.stage_output(ctx, "S5")
    s1 = s8_review.stage_output(ctx, "S1")
    results = C.run_checks(article, body, rendered, ckg, services.cache, services.biblio,
                           {"s5": s5, "s1": s1, "type_def": type_def, "job_claims": s8_review.job_claims(ctx)})
    return {"article_id": article["id"], "draft_hash": util.sha256_json(body), "render_hash": rendered.input_hash,
            "defects": [], "advice": [], "checks": results,
            "checks_failed": [r["id"] for r in C.blocking_failures(results)]}


def gate(services, store: CKGStore, job: dict, proposal: dict, *, review: bool,
         memo_dir: Path | None, view_dir: Path | None = None) -> dict:
    """S8's machine checks (and review) + S9 with the repair budget spent + S10's build check."""
    out: dict = {}
    limit = int(((services.config or {}).get("quality") or {}).get("gate_repair_limit", 2))
    with tempfile.TemporaryDirectory(prefix="sfmh-pr-") as tmp:
        tmp = Path(tmp)
        out["job_claims_copied"] = scratch(tmp, store, job, proposal, view_dir)
        out["job_claims_missing"] = len(job["job_claim_ids"]) - out["job_claims_copied"]
        ctx8 = ToolCtx(tmp, job, services, "S8", memo_dir=memo_dir)
        if review:
            s8 = s8_review.run(ctx8)
            out["review"] = dict(s8["review"], cached=bool(ctx8.memo_hits))
        else:
            s8 = machine_s8(ctx8, services)
        out["checks"] = s8["checks"]
        out["blocking_failures"] = [{"id": r["id"], "details": r["details"]}
                                    for r in C.blocking_failures(s8["checks"])]
        out["repair_only_failures"] = [{"id": r["id"], "details": r["details"]}
                                       for r in C.repair_only_failures(s8["checks"])]
        out["defects"] = s8.get("defects") or []
        out["advice"] = len(s8.get("advice") or [])
        ctx9 = ToolCtx(tmp, job, services, "S9",
                       overrides={"S8": s8, "S9": {"article_id": s8["article_id"], "returns": limit}})
        s9 = s9_gate.run(ctx9)
        out["s9"] = {k: v for k, v in s9.items() if k not in ("repairs", "advice_kept", "writing_checks")}
        out["s9"]["writing_checks"] = (s9.get("writing_checks") or {}).get("counts", s9.get("writing_checks"))
        out["passed"] = bool(s9.get("passed")) and not s9.get("_goto") and not out["blocking_failures"]
        out["build"] = build_check(services, tmp / "ckg_diff", job["article_id"])
        if job.get("research") is not None:
            out["render_vs_s10"] = render_vs_s10(services, tmp / "ckg_diff", job)
    return out


def build_check(services, diff_dir: Path, article_id: str) -> dict:
    """S10's check: render from CKG + diff, throw-away build, site checks."""
    from harness.site.builder import build
    from harness.site.s10_build import render_job_article
    try:
        rendered = render_job_article(services, diff_dir, article_id)
        with tempfile.TemporaryDirectory(prefix="sfmh-pr-build-") as tmp:
            tmp = Path(tmp)
            report = build(tmp / "site", [rendered], services.config, tmp / "manifest.json")
    except Exception as exc:  # noqa: BLE001 - reported as a failed build check
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    return {"ok": bool(report.ok), "pages": sorted(rendered.pages), "errors": list(report.errors[:10]),
            "warnings": list(report.warnings[:10]), "written": report.written_count}


_DROP_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]*>")
_SPLIT_RE = re.compile(r"(?=<)")


def visible_text(page: str) -> list[str]:
    """The page's text nodes as a reader sees them (tags, scripts and styles removed)."""
    parts = _TAG_RE.split(_DROP_RE.sub(" ", page))
    return [t for t in (" ".join(html.unescape(p).split()) for p in parts) if t]


def _changes(a: list[str], b: list[str], limit: int) -> list[dict]:
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            out.append({"s10": [x[:300] for x in a[i1:i2]], "composite": [x[:300] for x in b[j1:j2]]})
    return out[:limit]


def compare_pages(reference: dict, pages: dict, *, limit: int = 40) -> dict:
    """Page by page: identical bytes, and the differing visible text / HTML pieces."""
    out = {}
    for name in sorted(set(reference) | set(pages)):
        a, b = reference.get(name), pages.get(name)
        if a is None or b is None:
            out[name] = {"same": False, "only_in": "s10" if b is None else "composite"}
            continue
        if a == b:
            out[name] = {"same": True}
            continue
        text = _changes(visible_text(a), visible_text(b), limit)
        markup = _changes(_SPLIT_RE.split(a), _SPLIT_RE.split(b), limit)
        out[name] = {"same": False, "text_changes": text, "text_same": not text, "markup_changes": markup}
    return out


def render_vs_s10(services, diff_dir: Path, job: dict) -> dict:
    """The composite render (canonical + research + proposal) against the job's own S10 render."""
    from harness.site.s10_build import render_job_article
    path = job["ws"] / "render" / f"{job['slug']}.json"
    if not path.exists():
        return {"error": f"S10 の描画が無い: {path}"}
    try:
        rendered = render_job_article(services, diff_dir, job["article_id"])
    except Exception as exc:  # noqa: BLE001 - reported
        return {"error": f"{type(exc).__name__}: {exc}"}
    reference = util.read_json(path)
    pages = compare_pages(reference.get("pages") or {}, rendered.pages)
    return {"pages": pages, "pages_differing": sorted(k for k, v in pages.items() if not v.get("same")),
            "updated": [reference.get("updated"), rendered.updated],
            "index_entries_same": reference.get("index_entries") == rendered.index_entries}


# ---------------------------------------------------------------------------
# One job
# ---------------------------------------------------------------------------

def plan_job(services, store: CKGStore, db: JobDB, data: Path, job_id: str, entry: dict | None, *,
             review: bool, now: str, summary: str | None, memo_root: Path,
             research: "RP.ResearchPlan | None" = None, view_dir: Path | None = None, excluded=()) -> dict:
    rep: dict = {"job_id": job_id, "errors": [], "refusals": []}
    if research is not None:
        rep["research"] = research.to_dict()
    try:
        job = load_job(db, store, data, job_id, research=research, view_dir=view_dir, excluded=excluded)
    except Refused as exc:
        rep["errors"].append(str(exc))
        return rep
    rep.update(slug=job["slug"], state=job["state"], article_id=job["article_id"],
               draft_record_matches_draft_json=job["draft_record_matches"])
    edits = (entry or {}).get("edits") or []
    if entry is not None and entry.get("job_id") != job_id:
        rep["errors"].append(f"spec の job_id {entry.get('job_id')!r} がジョブ {job_id} と違う")
        return rep
    type_def = s8_review.load_type_def(job["canonical"].get("article_type"), services)
    with tempfile.TemporaryDirectory(prefix="sfmh-pr-view-") as empty:
        view = CKGView(store, view_dir if view_dir is not None else empty)
        body, records, errs, index_map = (job["body"], [], [], {})
        if edits:
            body, records, errs, index_map = apply_edits(job, edits, view)
        rep["edits"] = records
        if errs:
            rep["errors"] += errs
            return rep
        rev_id = util.new_id("revision")
        trigger = TRIGGER_RESEARCH if research is not None else TRIGGER
        text = summary or (SUMMARY_RESEARCH if research is not None else SUMMARY_EDITS if edits else SUMMARY)
        proposal = propose(store, view, job, body, now, rev_id, text, type_def, recompute_caveats=bool(edits),
                           trigger=trigger)
    rep.update({k: proposal[k] for k in ("version", "caveats_changed", "usage_matches_job_article",
                                         "claims_added", "claims_removed", "pages_before", "pages_after",
                                         "article_fields_differing_from_job")})
    rep["revision"] = {k: proposal["revision"][k] for k in ("id", "version", "trigger", "summary")}
    memo_dir = memo_root / job_id
    try:
        result = gate(services, store, job, proposal, review=review, memo_dir=memo_dir, view_dir=view_dir)
    except Exception as exc:  # noqa: BLE001 - a check that cannot run refuses the job
        rep["errors"].append(f"検査を流せない: {type(exc).__name__}: {exc}")
        return rep
    checks = result.pop("checks")
    rep["gate"] = result
    # D-130: S9's residual checks stay with the merged article (disclosure panel), as S10 does.
    proposal["article"] = D.with_residuals(proposal["article"], result["s9"].get("residual_checks"))
    if edits:  # (f): nothing fails that did not fail on the unedited draft
        with tempfile.TemporaryDirectory(prefix="sfmh-pr-view-") as empty:
            base = propose(store, CKGView(store, view_dir if view_dir is not None else empty), job, job["body"],
                           now, rev_id, text, type_def, recompute_caveats=False, trigger=trigger)
        before = base_checks(services, store, job, base, view_dir)
        old = {remap(f, index_map) for f in failure_set(before)}
        new = sorted(failure_set(checks) - old)
        rep["new_failures_vs_unedited"] = new
        rep["errors"] += [f"編集で新しく出た失敗: {f}" for f in new]
    if not result["passed"]:
        reason = result["s9"].get("block_reason") or "ゲート不合格: " + ", ".join(
            f["id"] for f in result["blocking_failures"])
        rep["errors"].append(str(reason))
    if not result["build"]["ok"]:
        rep["errors"].append("ビルドの検査が不合格: " + "; ".join(result["build"]["errors"][:5]))
    if not review and edits:
        rep["refusals"].append("spec で本文を変えたので --review が要る（統合しない）")
    if not review and job["state"] == "GATE_BLOCKED":
        rep["refusals"].append("GATE_BLOCKED のジョブなので --review が要る（統合しない）")
    if research is not None and proposal["article_fields_differing_from_job"]:
        rep["errors"].append("ジョブの article が正本と、載せ直しで扱わない欄でも違う: "
                             + ", ".join(proposal["article_fields_differing_from_job"]))
    rep["_job"], rep["_proposal"] = job, proposal
    return rep


def base_checks(services, store: CKGStore, job: dict, proposal: dict, view_dir: Path | None = None) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="sfmh-pr-base-") as tmp:
        tmp = Path(tmp)
        scratch(tmp, store, job, proposal, view_dir)
        return machine_s8(ToolCtx(tmp, job, services, "S8"), services)["checks"]


# ---------------------------------------------------------------------------
# Merge and job closing
# ---------------------------------------------------------------------------

def write_merge_diff(diff_root: Path, store: CKGStore, reps: list[dict], plans=()) -> DiffWriter:
    """The one diff merged for every job: research records (``--with-research``) + article / draft / revision."""
    w = DiffWriter(diff_root, base=store)
    for plan in plans:
        RP.write_research(plan, w, store)
    for r in reps:
        p = r["_proposal"]
        w.update(p["article"])
        w.update(p["draft"])
        w.add(p["revision"])
    return w


def merge_violations(store: CKGStore, data: Path, reps: list[dict], plans) -> list[str]:
    """The CKG merge's own checks (``merge.plan_merge``) over the diff that would be merged."""
    with tempfile.TemporaryDirectory(prefix="sfmh-pr-merge-") as tmp:
        w = write_merge_diff(Path(tmp), store, reps, plans)
        entries, violations = load_diff(w.dir)
        if violations:
            return violations
        _changes, _unchanged, more = plan_merge(store.get, entries, SourceCache(data).get_text,
                                                load_all=store._load_all)
        return more


def merge(store: CKGStore, data: Path, reps: list[dict], now: str, plans=()) -> str:
    diff_root = data / "logs" / "publish_rewritten" / ("diff_" + now.replace(":", "").replace("-", "")[:15])
    w = write_merge_diff(diff_root, store, reps, plans)
    result = store.merge(w.dir, SourceCache(data).get_text)
    return result.merge_id


def write_back(job: dict, body: dict, now: str) -> str | None:
    """Final body into the job's draft.json; the previous file is kept beside it."""
    path = DR.draft_path(job["ws"])
    current = util.read_json(path)
    if current == body:
        return None
    keep = path.with_name("draft.before_publish_rewritten_" + now.replace(":", "").replace("-", "")[:15] + ".json")
    util.atomic_write_json(keep, current)
    util.atomic_write_json(path, body)
    return keep.name


def close_job(db: JobDB, services, job_id: str, info: dict) -> dict:
    """Move the job to DONE through the job DB and the executor (no harness code changed).

    GATE_BLOCKED and FAILED have no regular outgoing edge, so the operator redo
    of S11..S12 (``JobDB.redo``) brings the job to BUILT first. Then the publication claim
    (BUILT -> PUBLISHING) and the executor with S11 = ``marker`` (this merge)
    and the regular S12 report; the executor makes it DONE.
    """
    from harness.jobs.executor import Executor
    from harness.jobs.locks import make_owner
    from harness.jobs.report import run as s12_report

    steps = []
    row = db.get(job_id)
    if row["state"] in ("GATE_BLOCKED", "FAILED"):
        if not db.redo(job_id, ["S11", "S12"]):
            return {"closed": False, "steps": steps, "error": "redo S11..S12 が拒否された"}
        steps.append(f"redo S11,S12 ({row['state']} -> BUILT)")
    owner = make_owner()
    job = db.claim(owner, job_id=job_id)
    if job is None:
        return {"closed": False, "steps": steps, "error": "公開の claim（BUILT -> PUBLISHING）ができない"}
    steps.append("claim (BUILT -> PUBLISHING)")

    def marker(ctx):
        return {"published_by": TOOL, **info}

    Executor(db, [("S11", marker), ("S12", s12_report)], services).execute(job)
    with db.transaction() as conn:
        db._event(conn, job_id, EVENT, "S11", **info)
    state = db.get(job_id)["state"]
    steps.append(f"executor S11 (marker) + S12 (report) -> {state}")
    return {"closed": state == "DONE", "state": state, "steps": steps}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def make_services(config: dict, data: Path, store: CKGStore, review: bool):
    if review:  # S8's review needs the real model runner (same wiring as the worker)
        from harness.wiring import build_services
        services = build_services(config, data)
        services.ckg = store
        return services
    from harness.sources import Biblio
    return Services(config=config, data_dir=data, cache=SourceCache(data), biblio=Biblio(config, data), ckg=store)


def _public(rep: dict) -> dict:
    return {k: v for k, v in rep.items() if not k.startswith("_")}


def main(argv=None, *, services=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--config", default=str(util.ROOT / "config" / "sfmh.toml"))
    parser.add_argument("--job", action="append", default=[], required=True)
    parser.add_argument("--edits", default="")
    parser.add_argument("--review", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", default="")
    parser.add_argument("--summary", default=None, help="revision summary (default depends on --edits)")
    parser.add_argument("--with-research", action="store_true",
                        help="also merge the job's new research (sources, versions, snippets, claims, entities)")
    parser.add_argument("--exclude-claim", action="append", default=[],
                        help="with --with-research: a claim of the job diff not to merge (refused if the draft uses it)")
    args = parser.parse_args(argv)
    data = Path(args.data_dir).resolve()
    config = services.config if services is not None else load_config(Path(args.config))
    store = services.ckg if services is not None and services.ckg is not None else CKGStore(data / "ckg")
    if services is None:
        services = make_services(config, data, store, args.review)
    db = JobDB(data)
    pending = data / "site_build" / "publish_pending.json"
    if pending.exists():
        print("data/site_build/publish_pending.json がある。先に片づける（何もしない）", file=sys.stderr)
        return 2
    spec = util.read_json(Path(args.edits)) if args.edits else {}
    by_job = {}
    errors = []
    for slug, entry in spec.items():
        if not isinstance(entry, dict) or entry.get("job_id") not in args.job:
            errors.append(f"spec の {slug} の job_id {(entry or {}).get('job_id')!r} が --job に無い")
            continue
        by_job[entry["job_id"]] = dict(entry, slug=slug)
    now = util.now_iso()
    memo_root = data / "logs" / "publish_rewritten" / "memo"
    job_ids = list(dict.fromkeys(args.job))
    if args.exclude_claim and not args.with_research:
        errors.append("--exclude-claim は --with-research と一緒に使う")
    plans: dict[str, RP.ResearchPlan] = {}
    view_dir = None
    if args.with_research:
        # The research of every job, planned in order against canonical + the
        # jobs before it (so two jobs adding the same record agree or refuse).
        research_root = data / "logs" / "publish_rewritten" / (
            "research_" + now.replace(":", "").replace("-", "")[:15])
        combined = DiffWriter(research_root / "combined", base=store)
        view_dir = combined.dir
        for job_id in job_ids:
            try:
                ws = db.workspace(job_id)
            except ValueError:
                continue  # load_job reports it
            plans[job_id] = RP.plan_research(job_id, ws / "ckg_diff", CKGView(store, view_dir), research_root,
                                             exclude_claims=args.exclude_claim)
            RP.write_research(plans[job_id], combined, store)
        errors += [f"--exclude-claim {c}: どのジョブの差分にも無い" for c in
                   RP.unknown_exclusions(plans.values(), args.exclude_claim)]
    reps = []
    for job_id in job_ids:
        entry = by_job.get(job_id)
        rep = plan_job(services, store, db, data, job_id, entry, review=args.review, now=now,
                       summary=args.summary, memo_root=memo_root, research=plans.get(job_id),
                       view_dir=view_dir, excluded=args.exclude_claim)
        if entry is not None and rep.get("slug") and entry["slug"] != rep["slug"]:
            rep["errors"].append(f"spec の slug {entry['slug']} がジョブの記事 {rep['slug']} と違う")
        reps.append(rep)
    ok = not errors and all(not r["errors"] and not r["refusals"] for r in reps)
    merge_plan: dict = {}
    if args.with_research and ok:
        # The whole merge as one diff: all jobs or nothing; the CKG merge's checks decide.
        violations = merge_violations(store, data, reps, list(plans.values()))
        merge_plan = {"violations": violations[:50], "violation_count": len(violations)}
        if violations:
            errors.append(f"CKG の統合の検査で {len(violations)} 件の違反（全体を拒否）: " + "; ".join(violations[:3]))
            ok = False
    merged = None
    if not args.dry_run and ok:
        with publish_lock(data, timeout=30):
            if pending.exists():
                errors.append("publish_pending.json が現れた。統合しない")
                ok = False
            for r in reps:  # the canonical article must not have moved since the plan
                job = r["_job"]
                if (store.get("article", job["article_id"]) != job["canonical"]
                        or store.get("draft", job["article_id"]) != job["canonical_draft"]):
                    r["errors"].append("検査の後に正本の記事が変わった。統合しない")
                    ok = False
            if ok:
                try:
                    merged = merge(store, data, reps, now, list(plans.values()))
                except MergeRejected as exc:
                    errors.append(f"CKG の統合が拒否された（何も統合していない）: {exc}")
                    ok = False
        if merged:
            for r in reps:
                job, p = r["_job"], r["_proposal"]
                r["draft_backup"] = write_back(job, p["body"], now)
                info = {"merge_id": merged, "revision_id": p["revision"]["id"], "version": p["version"],
                        "trigger": p["revision"]["trigger"], "at": now, "edits": len(r.get("edits") or []),
                        "review": bool(args.review)}
                if args.with_research:
                    info.update(with_research=True, research=plans[job["job_id"]].counts(),
                                excluded_claims=sorted(plans[job["job_id"]].excluded))
                try:
                    r["job_closed"] = close_job(db, services, job["job_id"], info)
                except Exception as exc:  # noqa: BLE001 - reported; the merge is already done
                    r["job_closed"] = {"closed": False, "error": f"{type(exc).__name__}: {exc}"}
    out = {"dry_run": args.dry_run, "review": args.review, "with_research": args.with_research,
           "exclude_claims": sorted(args.exclude_claim), "merge_check": merge_plan, "merged": merged,
           "errors": errors, "jobs": [_public(r) for r in reps]}
    for r in out["jobs"]:
        gate_ = r.get("gate") or {}
        print(json.dumps({"job_id": r["job_id"], "slug": r.get("slug"), "state": r.get("state"),
                          "edits": len(r.get("edits") or []),
                          "blocking_failures": [f["id"] for f in gate_.get("blocking_failures") or []],
                          "residual_checks": [c["id"] for c in (gate_.get("s9") or {}).get("residual_checks") or []],
                          "residual_review_defects": len((gate_.get("s9") or {}).get("residual_review_defects") or []),
                          "gate_passed": gate_.get("passed"), "build_ok": (gate_.get("build") or {}).get("ok"),
                          "research": (r.get("research") or {}).get("counts"),
                          "canonical_version": [f"{c['record_type']}/{c['id']}: {', '.join(c['fields'])}"
                                                for c in (r.get("research") or {}).get("canonical") or []],
                          "render_vs_s10_differing": (gate_.get("render_vs_s10") or {}).get("pages_differing"),
                          "version": r.get("version"), "revision": r.get("revision"),
                          "errors": r["errors"], "refusals": r["refusals"],
                          "job_closed": r.get("job_closed")}, ensure_ascii=False))
    for e in errors:
        print(e, file=sys.stderr)
    if merged:
        print(f"merged {merged} articles={[r.get('slug') for r in reps]}")
        slugs = " ".join(f"--slug {r.get('slug')}" for r in reps)
        print(f"次の手順: .venv\\Scripts\\python -I tools\\rerender_published.py {slugs} --dry-run"
              " → 変わるページを確かめてから"
              f" .venv\\Scripts\\python -I tools\\rerender_published.py {slugs} --message \"...\""
              "（commit と push までする）")
    elif not args.dry_run:
        print("統合しなかった", file=sys.stderr)
    if args.report:
        util.atomic_write_json(Path(args.report), out)
    return 0 if ok and (args.dry_run or merged) else 1


if __name__ == "__main__":
    sys.exit(main())
