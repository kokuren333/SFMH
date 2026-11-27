"""Evidence check over published articles (PLAN M1 completion condition 4, R-5-1, MC-3).

For every published article: every claim it uses (claim_usage) must have each
evidence snippet present, after normalisation, in the cached text of the pinned
source version. Conclusion and key_number claims are listed explicitly. Also
runs the whole-CKG integration check. Writes a JSON report.

Usage: python -I tools/verify_published.py [--data-dir DIR] [--out FILE]
"""
import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util
from harness.ckg.store import CKGStore
from harness.sources.cache import SourceCache


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    data = Path(args.data_dir)
    store, cache = CKGStore(data / "ckg"), SourceCache(data)
    report = {"at": util.now_iso(), "articles": [], "ok": True}
    for article in store.iter("article"):
        if article.get("status") not in ("published", "updating"):
            continue
        entry = {"article_id": article["id"], "slug": article["slug"], "claims": 0, "snippets": 0,
                 "decisive_claims": [], "failures": []}
        for cid in sorted({u["claim_id"] for u in article.get("claim_usage") or []}):
            claim = store.get("claim", cid)
            if claim is None:
                entry["failures"].append(f"{cid}: claim missing")
                continue
            entry["claims"] += 1
            ok_all = True
            for sid in claim.get("evidence") or []:
                snp = store.get("snippet", sid)
                text = cache.get_text(snp["source_version_id"]) if snp else None
                ok = bool(snp) and text is not None and util.snippet_exists(snp["text"], text)
                entry["snippets"] += 1
                if not ok:
                    ok_all = False
                    entry["failures"].append(f"{cid}/{sid}: snippet not found in cached source version")
            if claim["claim_type"] in ("conclusion", "key_number"):
                entry["decisive_claims"].append({"claim_id": cid, "type": claim["claim_type"],
                                                 "evidence": len(claim.get("evidence") or []), "ok": ok_all})
        entry["ok"] = not entry["failures"]
        report["ok"] &= entry["ok"]
        report["articles"].append(entry)
    report["ckg_check"] = store.check(cache.get_text)
    report["ok"] &= not report["ckg_check"]
    out = Path(args.out or data / "logs" / "m1" / "evidence_check.json")
    util.atomic_write_json(out, report)
    for a in report["articles"]:
        print(f"{a['slug']}: claims={a['claims']} snippets={a['snippets']} "
              f"decisive={len(a['decisive_claims'])} failures={len(a['failures'])}")
    print(f"ckg_check violations={len(report['ckg_check'])} ok={report['ok']} -> {out}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
