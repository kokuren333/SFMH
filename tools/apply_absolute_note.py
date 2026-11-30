"""Apply S7's machine post-processing of numbers (D-128) to an existing job's draft.

Operator tool, no model calls. GATE_FIX Q5: a job stopped at S9 before the
post-processing existed gets the same machine fixes S7 now makes after every
write and repair round (``harness/write/number_postprocess.py``):

  * R-7-7 (A-2): the absolute-measure note of relative key numbers is decided by
    the machine (``absolute_unavailable`` set or removed, or full-match absolute
    claims of the CKG put in ``absolute_claim_ids``);
  * NP-1 (c) (A-3): the source wording is added beside a converted value.

Default is a dry run: prints, for every changed block, the block before and
after, and R-7-7 / NP-1 of the draft before and after. ``--apply`` writes the
draft everywhere later stages read it, with the same body:

  * ``draft.json`` of the job workspace (S8, S9: ``draft.load``);
  * the ``draft`` record of the job's CKG diff (S10 renders and S11 merges it);
  * the ``article`` record of the diff, only when the claim usage changes (an
    absolute claim added to ``absolute_claim_ids`` is cited).

Run it only while the job is not running (no worker on it). The draft hash
changes, so S8's memoised review of the old draft is not reused; redo the job
from the stage the orchestrator decided (GATE_FIX Q5).

Usage: python -I tools/apply_absolute_note.py --job JOB_ID [--apply] [--data-dir DIR]
"""
import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util  # noqa: E402
from harness.ckg.diff import DiffWriter  # noqa: E402
from harness.ckg.store import CKGStore, CKGView  # noqa: E402
from harness.write import draft as DR  # noqa: E402
from harness.write import number_postprocess as NPP  # noqa: E402
from harness.write import structure_checks as SC  # noqa: E402
from harness.write.s7_write import claim_usage  # noqa: E402


def _module_claims(article: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for u in article.get("claim_usage") or []:
        if u.get("slot") == "machine":
            out.setdefault(u["page"], []).append(u["claim_id"])
    return out


def _checks(body: dict, view) -> dict:
    return {r["id"]: r["details"] for r in (SC.check_key_numbers(body, view), SC.check_number_presentation(body, view))}


def changed_blocks(old: dict, new: dict) -> list[dict]:
    """Blocks whose content differs (the post-processing never adds or removes blocks)."""
    before = {(p, s, i): b for p, s, i, b in DR.iter_blocks(old)}
    out = []
    for p, s, i, b in DR.iter_blocks(new):
        if before.get((p, s, i)) != b:
            out.append({"where": f"{p}/{s}[{i}]", "before": before.get((p, s, i)), "after": b})
    return out


def plan(workspace: Path, store, view) -> dict:
    """What the post-processing would change in the job's draft (nothing is written)."""
    s7 = util.read_json(workspace / "stages" / "S7" / "output.json")
    article_id = s7["article_id"]
    body = DR.load(workspace)
    writer = DiffWriter(workspace, base=store)
    rec = writer.get("draft", article_id)
    article = writer.get("article", article_id)
    errors = []
    if body is None or rec is None or article is None:
        return {"article_id": article_id, "errors": ["draft.json, or the diff's draft / article record is missing"]}
    if rec.get("body") != body:
        errors.append("draft.json and the diff's draft record differ (refusing to choose one)")
    meta = body.get("meta") or {}
    new = copy.deepcopy(body)
    record = NPP.apply(new, view, excluded=meta.get("excluded_claim_ids") or [])
    pages = list(article.get("pages") or [])
    mc = _module_claims(article)
    usage0 = claim_usage(copy.deepcopy(body), pages, mc, view)
    stored = (article.get("claim_usage"), article.get("citations"), article.get("pinned_source_versions"))
    usage1 = claim_usage(copy.deepcopy(new), pages, mc, view)
    new_article = None
    if usage1 != usage0:
        if usage0 != stored:
            errors.append("recomputed usage of the unchanged draft differs from the stored article")
        else:
            usage, citations, pinned = usage1
            new_article = dict(article, claim_usage=usage, citations=citations, pinned_source_versions=pinned)
    if new != body:
        DR.validate(new)
    return {"article_id": article_id, "errors": errors, "record": record,
            "changed": changed_blocks(body, new), "meta_changed": new.get("meta") != body.get("meta"),
            "checks_before": _checks(body, view), "checks_after": _checks(new, view),
            "article_updated": new_article is not None, "_new": new, "_article": new_article}


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True)
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="report only (default)")
    mode.add_argument("--apply", action="store_true", help="write draft.json and the diff records")
    args = parser.parse_args(argv)
    data = Path(args.data_dir).resolve()
    workspace = data / "jobs" / args.job
    if not workspace.is_dir():
        parser.error(f"no job workspace {workspace}")
    store = CKGStore(data / "ckg", recover=False)
    view = CKGView(store, workspace / "ckg_diff")
    rep = plan(workspace, store, view)
    print(json.dumps({k: v for k, v in rep.items() if not k.startswith("_") and k != "changed"},
                     ensure_ascii=False, indent=1))
    for c in rep.get("changed") or []:
        print(f"--- {c['where']} (before)")
        print(json.dumps(c["before"], ensure_ascii=False, indent=1))
        print(f"+++ {c['where']} (after)")
        print(json.dumps(c["after"], ensure_ascii=False, indent=1))
    if rep["errors"]:
        print("not applied: " + "; ".join(rep["errors"]), file=sys.stderr)
        return 1
    if not rep["changed"] and not rep["meta_changed"]:
        print("nothing to change")
        return 0
    if not args.apply:
        print("dry run: nothing written (--apply writes)")
        return 0
    new = rep["_new"]
    DR.save(workspace, new)
    writer = DiffWriter(workspace, base=store)
    writer.update(DR.to_record(rep["article_id"], new))  # the manifest keeps the first op (add stays add)
    if rep["_article"] is not None:
        writer.update(rep["_article"])
    print(f"applied: draft.json and ckg_diff/draft/{rep['article_id']}.json"
          + (f", ckg_diff/article/{rep['article_id']}.json" if rep["_article"] is not None else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
