"""Apply the glossary selection rule (D-64) to already published articles.

Operator tool, no model calls. For every published article (or ``--slug``):

1. ranks the existing glossary entries with ``harness.write.glossary`` (general
   words removed, duplicates merged, article-specific terms first) and keeps the
   best 15 — only entries that already exist (writing a definition for a term
   that has none needs the writer model, so such terms are reported instead);
2. recomputes the claim usage / citations (glossary entries can carry
   claim_ids) and checks that the recomputation of the *unchanged* draft
   reproduces the stored usage exactly (otherwise the article is skipped);
3. runs the structure checks (MC-4..7, MC-13, MC-14 ...) on the re-rendered
   result and refuses to merge if any of them fails;
4. merges a CKG diff (draft + article updates, one new revision with trigger
   ``template``) under the publish lock.

Re-render and push afterwards with ``tools/rerender_published.py``.

Usage: python -I tools/apply_glossary_rule.py [--dry-run] [--slug SLUG ...] [--report PATH]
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
from harness.publish.lock import publish_lock
from harness.sources.cache import SourceCache
from harness.types import load_type
from harness.write import draft as DR
from harness.write import glossary as G
from harness.write import render_article, run_structure_checks
from harness.write.s7_write import claim_usage

SUMMARY = "用語集の選定基準の変更（記事特有の専門語に限る・上限15語・一般語を除く）を機械適用"


def _module_claims(article: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for u in article.get("claim_usage") or []:
        if u.get("slot") == "machine":
            out.setdefault(u["page"], []).append(u["claim_id"])
    return out


def plan(store, view, config, article: dict, now: str) -> dict:
    draft = store.get("draft", article["id"])
    old_body = draft["body"]
    body = copy.deepcopy(old_body)
    before = [g.get("term", "") for g in old_body["top"].get("glossary") or []]
    ranked_all = G.rank(article.get("entities") or [], body, view)
    selected = G.select(article.get("entities") or [], body, view, allow_new=False)
    G.apply(body, selected)
    after = [g["term"] for g in body["top"]["glossary"]]
    kept = {util.normalize_for_search(t) for t in after}
    report = {
        "slug": article["slug"], "before_n": len(before), "after_n": len(after), "after": after,
        "removed_general": [t for t in before if G.is_general(t)],
        "removed_duplicate_or_rank": [g.get("term", "") for g in old_body["top"].get("glossary") or []
                                      if util.normalize_for_search(g.get("term", "")) not in kept
                                      and not G.is_general(g.get("term", ""))],
        # Top-ranked terms without an entry: need the writer model (not mechanical).
        "needs_model_definition": [c.term for c in ranked_all[:G.MAX_TERMS] if c.entry is None],
        "errors": [],
    }
    pages = list(article.get("pages") or [])
    module_claims = _module_claims(article)
    usage0, citations0, pinned0 = claim_usage(copy.deepcopy(old_body), pages, module_claims, view)
    if (usage0, citations0, pinned0) != (article.get("claim_usage"), article.get("citations"),
                                         article.get("pinned_source_versions")):
        report["errors"].append("recomputed usage of the unchanged draft differs from the stored article")
        return report
    usage, citations, pinned = claim_usage(body, pages, module_claims, view)
    revs = [r for r in store.iter("revision") if r.get("article_id") == article["id"]]
    version = max([r.get("version", 0) for r in revs] or [0]) + 1
    rev_id = util.new_id("revision")
    dropped = sorted({u["claim_id"] for u in usage0} - {u["claim_id"] for u in usage})
    new_article = dict(article, claim_usage=usage, citations=citations, pinned_source_versions=pinned,
                       latest_revision=rev_id, updated_at=now)
    revision = {"id": rev_id, "record_type": "revision", "schema_version": 1, "article_id": article["id"],
                "version": version, "date": now, "trigger": "template", "summary": SUMMARY,
                "changed_claim_ids": dropped, "correction_outcome": None}
    DR.validate(body)
    type_def = load_type(article["article_type"], config=config)
    report.update(version=version, dropped_claim_ids=dropped,
                  citations_before=len(citations0), citations_after=len(citations))
    report["_records"] = (new_article, DR.to_record(article["id"], body), revision, type_def)
    report["_old"] = (article, draft)
    return report


def _failures(store, config, article, draft_rec, type_def, extra=()) -> set[str]:
    with tempfile.TemporaryDirectory(prefix="sfmh-glossary-") as tmp:
        w = DiffWriter(Path(tmp), base=store)
        for rec in extra:
            w.add(rec) if rec["record_type"] == "revision" else w.update(rec)
        view = CKGView(store, Path(tmp) / "ckg_diff")
        rendered = render_article(article, draft_rec, view, config, type_def=type_def)
        results = run_structure_checks(article, draft_rec["body"], rendered, view, type_def=type_def)
    return {f"{r['id']}: {d}" for r in results if not r["passed"] for d in r["details"]}


def check(store, config, rep) -> list[str]:
    """Structure checks on the planned records; only failures the change introduces block it.

    Failures already present in the published version (checks tightened after
    it was published, e.g. D-63) are reported as ``pre_existing_failures``.
    """
    new_article, draft_rec, revision, type_def = rep["_records"]
    old_article, old_draft = rep["_old"]
    before = _failures(store, config, old_article, old_draft, type_def)
    after = _failures(store, config, new_article, draft_rec, type_def,
                      extra=(new_article, draft_rec, revision))
    rep["pre_existing_failures"] = sorted(before)
    rep["mc13_before"] = sorted(f for f in before if f.startswith("MC-13"))[:5]
    rep["mc13_before_n"] = sum(1 for f in before if f.startswith("MC-13"))
    return sorted(after - before)


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--config", default=str(util.ROOT / "config" / "sfmh.toml"))
    parser.add_argument("--slug", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    config = load_config(Path(args.config))
    data = Path(args.data_dir).resolve()
    store = CKGStore(data / "ckg")
    now = util.now_iso()
    reports = []
    with publish_lock(data, timeout=30):
        if (data / "site_build" / "publish_pending.json").exists():
            print("a pending S11 batch exists; recover it first", file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory(prefix="sfmh-glossary-view-") as empty:
            view = CKGView(store, empty)
            articles = [a for a in store.iter("article") if a.get("status") in ("published", "updating")
                        and (not args.slug or a["slug"] in args.slug)]
            for article in sorted(articles, key=lambda a: a["slug"]):
                rep = plan(store, view, config, article, now)
                if not rep["errors"]:
                    rep["errors"] = check(store, config, rep)
                reports.append(rep)
        ok = [r for r in reports if not r["errors"] and r["after"] != [] and "_records" in r]
        for r in reports:
            print(json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, ensure_ascii=False))
        if args.dry_run or not ok:
            pass
        else:
            diff_root = data / "logs" / "glossary_d64" / now.replace(":", "").replace("-", "")[:15]
            w = DiffWriter(diff_root, base=store)
            for r in ok:
                new_article, draft_rec, revision, _td = r["_records"]
                w.update(new_article)
                w.update(draft_rec)
                w.add(revision)
            result = store.merge(w.dir, SourceCache(data).get_text)
            print(f"merged {result.merge_id} articles={[r['slug'] for r in ok]}")
    if args.report:
        util.atomic_write_json(Path(args.report), [{k: v for k, v in r.items() if not k.startswith("_")}
                                                   for r in reports])
    return 0 if all(not r["errors"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
