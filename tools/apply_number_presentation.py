"""Apply the strict number presentation rule (D-67) to already published articles.

Operator tool, no model calls.

``--scan`` (read only): renders every published article (or ``--slug``) with the
current renderer and reports
  * NP-1 — numbers of different quantities without their own label in one
    sentence, composite values referenced as a whole, converted values without
    the source wording, unlabelable key numbers;
  * the participant-flow report (NP-2 / NP-3): flow numbers of the evidence
    snippets and whether the article shows them (``shown``), a claim carries
    them but no page shows them (``available``), or no claim carries them
    (``not_extracted``);
  * every other structure check that fails (for information).

``--spec PATH`` (write): applies block rewrites given in a JSON file::

    {"<slug>": [{"page": "top", "slot": "summary", "block_index": 3,
                 "old_text": "...", "new_text": "..."}]}

Each rewrite must match the current block text exactly (``old_text``). The
rewritten article is accepted only if (1) the recomputed claim usage of the
unchanged draft reproduces the stored usage, (2) the rewrite keeps the block's
claims (no claim added or removed; numbers are references into the same
claims), (3) every claim of a rewritten block passes the per-claim MC-2
(``claim_number_check``), (4) NP-1 no longer reports the rewritten blocks and
(5) no structure check fails that did not fail before. Accepted rewrites are
merged as one CKG diff (draft + article updates and one revision with trigger
``template``) under the publish lock. Re-render and push afterwards with
``tools/rerender_published.py``.

Usage: python -I tools/apply_number_presentation.py --scan [--slug SLUG ...] [--report PATH]
       python -I tools/apply_number_presentation.py --spec PATH [--dry-run] [--report PATH]
"""
import argparse
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util  # noqa: E402
from harness.ckg.diff import DiffWriter
from harness.ckg.store import CKGStore, CKGView
from harness.config import load_config
from harness.gate.checks import claim_number_check
from harness.publish.lock import publish_lock
from harness.sources.cache import SourceCache
from harness.types import load_type
from harness.write import draft as DR
from harness.write import render_article, run_structure_checks
from harness.write import structure_checks as SC
from harness.write.s7_write import claim_usage

SUMMARY = "数字の提示形式の厳密化（量ごとのラベル・原文の表記・途中経過）を適用（D-67）"


def _module_claims(article: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for u in article.get("claim_usage") or []:
        if u.get("slot") == "machine":
            out.setdefault(u["page"], []).append(u["claim_id"])
    return out


def _render_checks(store, config, article, draft_rec, type_def, extra=()):
    with tempfile.TemporaryDirectory(prefix="sfmh-np-") as tmp:
        w = DiffWriter(Path(tmp), base=store)
        for rec in extra:
            w.add(rec) if rec["record_type"] == "revision" else w.update(rec)
        view = CKGView(store, Path(tmp) / "ckg_diff")
        rendered = render_article(article, draft_rec, view, config, type_def=type_def)
        results = run_structure_checks(article, draft_rec["body"], rendered, view, type_def=type_def)
        flow = SC.flow_report(article, draft_rec["body"], rendered, view)
    return rendered, results, flow


def scan(store, config, article) -> dict:
    draft = store.get("draft", article["id"])
    type_def = load_type(article["article_type"], config=config)
    _rendered, results, flow = _render_checks(store, config, article, draft, type_def)
    by_id = {r["id"]: r for r in results}
    counts: dict[str, int] = {}
    for f in flow:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    return {
        "slug": article["slug"],
        # D-130: NP-1 (structure part) and NP-1T (text part) are both reported here.
        "np1": by_id["NP-1"]["details"] + by_id.get("NP-1T", {}).get("details", []),
        "flow_counts": counts,
        "flow_not_shown": [f for f in flow if f["status"] != "shown"],
        "flow_shown": [f for f in flow if f["status"] == "shown"],
        "other_failures": [f"{r['id']}: {d}" for r in results if not r["passed"]
                           and r["id"] not in ("NP-1", "NP-1T", "NP-2", "NP-3") for d in r["details"]],
    }


def _block(body: dict, page: str, slot: str, index: int) -> dict | None:
    for p, s, i, block in DR.iter_blocks(body):
        if (p, s, i) == (page, slot, index):
            return block
    return None


def _claims_of(block: dict) -> set[str]:
    ids = set(block.get("claim_ids") or []) | set(block.get("absolute_claim_ids") or [])
    for text in DR.block_texts(block):
        ids |= {cid for cid, _p in DR.num_refs(text)}
    return ids


def plan(store, view, config, article, rewrites, now, summary=SUMMARY) -> dict:
    draft = store.get("draft", article["id"])
    old_body = draft["body"]
    body = copy.deepcopy(old_body)
    report = {"slug": article["slug"], "rewrites": [], "errors": []}
    pages = list(article.get("pages") or [])
    module_claims = _module_claims(article)
    usage0, citations0, pinned0 = claim_usage(copy.deepcopy(old_body), pages, module_claims, view)
    if (usage0, citations0, pinned0) != (article.get("claim_usage"), article.get("citations"),
                                         article.get("pinned_source_versions")):
        report["errors"].append("recomputed usage of the unchanged draft differs from the stored article")
        return report
    for rw in rewrites:
        block = _block(body, rw["page"], rw["slot"], rw["block_index"])
        where = f"{rw['page']}/{rw['slot']}[{rw['block_index']}]"
        if block is None:
            report["errors"].append(f"{where}: no such block")
            continue
        if block.get("text") != rw["old_text"]:
            report["errors"].append(f"{where}: old_text does not match the current block text")
            continue
        before = _claims_of(block)
        block["text"] = rw["new_text"]
        after = _claims_of(block)
        if before != after:
            report["errors"].append(f"{where}: the rewrite changes the block's claims {sorted(before ^ after)}")
        for cid in sorted(after):
            claim = view.get("claim", cid)
            if claim is None:
                report["errors"].append(f"{where}: claim {cid} missing")
                continue
            _n, failures = claim_number_check(claim, body, view)
            report["errors"] += [f"{where}: {f}" for f in failures]
        problems = SC.presentation_problems(rw["new_text"], view) + SC._converted_refs(rw["new_text"], view)
        report["errors"] += [f"{where}: NP-1 still reports: {p}" for p in problems]
        report["rewrites"].append({"where": where, "old_text": rw["old_text"], "new_text": rw["new_text"]})
    if report["errors"]:
        return report
    usage, citations, pinned = claim_usage(body, pages, module_claims, view)
    revs = [r for r in store.iter("revision") if r.get("article_id") == article["id"]]
    version = max([r.get("version", 0) for r in revs] or [0]) + 1
    rev_id = util.new_id("revision")
    new_article = dict(article, claim_usage=usage, citations=citations, pinned_source_versions=pinned,
                       latest_revision=rev_id, updated_at=now)
    revision = {"id": rev_id, "record_type": "revision", "schema_version": 1, "article_id": article["id"],
                "version": version, "date": now, "trigger": "template", "summary": summary,
                "changed_claim_ids": [], "correction_outcome": None}
    DR.validate(body)
    type_def = load_type(article["article_type"], config=config)
    report.update(version=version, usage_changed=(usage, citations, pinned) != (usage0, citations0, pinned0))
    report["_records"] = (new_article, DR.to_record(article["id"], body), revision, type_def)
    report["_old"] = (article, draft)
    return report


def check(store, config, rep) -> list[str]:
    new_article, draft_rec, revision, type_def = rep["_records"]
    old_article, old_draft = rep["_old"]
    _r, before, _f = _render_checks(store, config, old_article, old_draft, type_def)
    _r, after, _f = _render_checks(store, config, new_article, draft_rec, type_def,
                                   extra=(new_article, draft_rec, revision))
    fails = lambda rs: {f"{r['id']}: {d}" for r in rs if not r["passed"] and r["id"] != "NP-3"  # noqa: E731
                        for d in r["details"]}
    rep["np1_before"] = sorted(f for f in fails(before) if f.startswith("NP-1"))
    rep["np1_after"] = sorted(f for f in fails(after) if f.startswith("NP-1"))
    rep["pre_existing_failures"] = sorted(f for f in fails(before) if not f.startswith("NP-1"))
    return sorted(fails(after) - fails(before))


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--config", default=str(util.ROOT / "config" / "sfmh.toml"))
    parser.add_argument("--slug", action="append", default=[])
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--spec", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", default="")
    # D-68: the same --spec path applies other template-driven text fixes with their own summary.
    parser.add_argument("--summary", default=SUMMARY, help="revision summary (default: the D-67 wording)")
    parser.add_argument("--log-tag", default="d67", help="data/logs/<tag>/ receives the merged diff")
    args = parser.parse_args(argv)
    config = load_config(Path(args.config))
    data = Path(args.data_dir).resolve()
    store = CKGStore(data / "ckg")
    published = [a for a in store.iter("article") if a.get("status") in ("published", "updating")]

    if args.scan:
        reports = [scan(store, config, a) for a in sorted(published, key=lambda a: a["slug"])
                   if not args.slug or a["slug"] in args.slug]
        for r in reports:
            print(json.dumps({"slug": r["slug"], "np1": len(r["np1"]), "flow": r["flow_counts"],
                              "other_failures": len(r["other_failures"])}, ensure_ascii=False))
        if args.report:
            util.atomic_write_json(Path(args.report), reports)
        return 0

    if not args.spec:
        parser.error("--scan or --spec is required")
    spec = util.read_json(Path(args.spec))
    now = util.now_iso()
    reports = []
    with publish_lock(data, timeout=30):
        if (data / "site_build" / "publish_pending.json").exists():
            print("a pending S11 batch exists; recover it first", file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory(prefix="sfmh-np-view-") as empty:
            view = CKGView(store, empty)
            for article in sorted(published, key=lambda a: a["slug"]):
                if article["slug"] not in spec:
                    continue
                rep = plan(store, view, config, article, spec[article["slug"]], now, args.summary)
                if not rep["errors"]:
                    rep["errors"] = check(store, config, rep)
                reports.append(rep)
        missing = sorted(set(spec) - {r["slug"] for r in reports})
        for slug in missing:
            reports.append({"slug": slug, "errors": ["not a published article"]})
        for r in reports:
            print(json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, ensure_ascii=False))
        ok = [r for r in reports if not r["errors"] and "_records" in r]
        if not args.dry_run and ok and len(ok) == len(reports):
            diff_root = data / "logs" / args.log_tag / ("diff_" + now.replace(":", "").replace("-", "")[:15])
            w = DiffWriter(diff_root, base=store)
            for r in ok:
                new_article, draft_rec, revision, _td = r["_records"]
                w.update(new_article)
                w.update(draft_rec)
                w.add(revision)
            result = store.merge(w.dir, SourceCache(data).get_text)
            print(f"merged {result.merge_id} articles={[r['slug'] for r in ok]}")
        elif not args.dry_run and len(ok) != len(reports):
            print("not merged: some rewrites were refused", file=sys.stderr)
    if args.report:
        util.atomic_write_json(Path(args.report), [{k: v for k, v in r.items() if not k.startswith("_")}
                                                   for r in reports])
    return 0 if all(not r["errors"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
