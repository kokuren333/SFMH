"""Duplicate merge (REQ §10.5 R-10-12..R-10-15, D-11) without model calls.

Two checkpoints:

* **At intake** (``harness.jobs.intake.submit_checked``): the same normalized
  text (NFKC, whitespace, case, punctuation) with the same requested type as a
  waiting/running job rides that job; as a job that produced a published
  article, it returns the existing page URL. No job is created either way.
* **After S1** (``after_s1``, wired by ``harness.pipeline``): the S1
  ``dedupe_key`` (type + resolved entity IDs + cq PICO) is compared with the
  canonical CKG articles (read only) and with the keys held by other active
  jobs. A match ends the job without writing an article: S2-S11 are skipped
  (``guard``), S10 marks it BUILT, S12 writes a report with the existing page
  URL. The job ends DONE through the normal state graph; no model is called
  after S1.

A job holds its ``dedupe_key`` in the job DB only while it proceeds as the one
that will write the article, so a later job with the same key joins it.

The operational values (refresh markers, related article count, label) are
read from ``config["dedupe"]`` when present; the defaults below are the REQ
wording and are provisional until the orchestrator adds that section.
"""

from __future__ import annotations

import re
import unicodedata

from harness import util

# 暫定（REQ R-10-14 の語。config/sfmh.toml の [dedupe] へ移す依頼を統括へ出した）
DEFAULT_REFRESH_MARKERS = ("更新", "再調査")
# R-10-15: 「関連する既存記事」を 1〜3 件
DEFAULT_RELATED_MAX = 3
DEFAULT_RELATED_LABEL = "関連する既存記事"
# Article states that still have a page at their URL (REQ §5.6: 公開中／更新中).
LIVE_ARTICLE_STATES = ("published", "updating")
# S1 outcomes that end the job without writing an article.
MERGED_OUTCOMES = ("existing", "joined", "refresh")
# Job kinds whose text is a question that can duplicate another (REQ §10.1).
DEDUPE_KINDS = ("question", "batch_item")


def settings(config: dict | None) -> dict:
    section = (config or {}).get("dedupe") or {}
    markers = section.get("refresh_markers", DEFAULT_REFRESH_MARKERS)
    related_max = section.get("related_max", DEFAULT_RELATED_MAX)
    if not isinstance(related_max, int) or isinstance(related_max, bool) or not 1 <= related_max <= 3:
        related_max = DEFAULT_RELATED_MAX
    return {"refresh_markers": tuple(str(m) for m in markers if str(m).strip()),
            "related_max": related_max,
            "related_label": str(section.get("related_label") or DEFAULT_RELATED_LABEL)}


# ----------------------------------------------------------------- intake key

def normalize_query(text: str, *, strip: tuple[str, ...] = ()) -> str:
    """NFKC + casefold, without whitespace and punctuation; ``strip`` words removed first."""
    value = unicodedata.normalize("NFKC", text or "").casefold()
    for word in strip:
        value = value.replace(unicodedata.normalize("NFKC", word).casefold(), "")
    return "".join(ch for ch in value
                   if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


def is_refresh_request(text: str, markers=DEFAULT_REFRESH_MARKERS) -> bool:
    value = unicodedata.normalize("NFKC", text or "")
    return any(unicodedata.normalize("NFKC", m) in value for m in markers)


def query_key(text: str, type_id: str | None, *, markers=DEFAULT_REFRESH_MARKERS) -> str:
    """Intake match key: normalized text (refresh markers removed) + requested type."""
    norm = normalize_query(text, strip=tuple(markers))
    return util.sha256_text(f"{type_id or ''}|{norm}")[:32]


# ------------------------------------------------------------ CKG (read only)

def article_url(site_url: str | None, slug: str) -> str:
    base = (site_url or "").strip()
    if base and not base.endswith("/"):
        base += "/"
    return f"{base}a/{slug}/"


def _live(article: dict | None) -> bool:
    return bool(article) and article.get("status") in LIVE_ARTICLE_STATES


def _summary(article: dict, site_url: str | None) -> dict:
    return {"article_id": article["id"], "slug": article.get("slug"), "title": article.get("title"),
            "type": article.get("article_type"), "url": article_url(site_url, article.get("slug", ""))}


def find_article_by_key(ckg, key: str, *, site_url=None, exclude=()) -> dict | None:
    """The live canonical article with this dedupe key (R-10-12), or None."""
    if ckg is None or not key:
        return None
    found = [a for a in ckg.iter("article")
             if a.get("dedupe_key") == key and _live(a) and a.get("id") not in exclude]
    if not found:
        return None
    found.sort(key=lambda a: (a.get("updated_at") or "", a["id"]))
    return _summary(found[0], site_url)


def _subject_ids(article: dict) -> set[str]:
    return {e["entity_id"] for e in article.get("entities", []) if e.get("role") == "subject"}


def related_articles(ckg, subject_entity_id: str | None, *, key: str | None = None, site_url=None,
                     limit=DEFAULT_RELATED_MAX, exclude=()) -> list[dict]:
    """Live articles with the same subject entity but another key (R-10-15), at most ``limit``."""
    if ckg is None or not subject_entity_id:
        return []
    out = []
    for article_id in ckg.articles_for_entity(subject_entity_id):
        article = ckg.get("article", article_id)
        if (not _live(article) or article["id"] in exclude or article.get("dedupe_key") == key
                or subject_entity_id not in _subject_ids(article)):
            continue
        out.append(article)
    out.sort(key=lambda a: (a.get("updated_at") or "", a["id"]), reverse=True)
    return [_summary(a, site_url) for a in out[:limit]]


def related_for_text(ckg, text: str, *, site_url=None, limit=DEFAULT_RELATED_MAX) -> list[dict]:
    """Intake-time hint without S1: live articles whose subject entity's name or alias
    (normalized, 2+ characters) occurs in the normalized text. S1 later gives the exact list."""
    if ckg is None:
        return []
    norm_text = util.normalize_for_search(text or "")
    if not norm_text:
        return []
    hits = []
    for article in ckg.iter("article"):
        if not _live(article):
            continue
        for entity_id in sorted(_subject_ids(article)):
            entity = ckg.get("entity", entity_id) or {}
            names = [entity.get("name_ja"), entity.get("name_en")]
            names += [a.get("text") for a in entity.get("aliases", [])]
            norms = {util.normalize_for_search(n) for n in names if n}
            if any(len(n) >= 2 and n in norm_text for n in norms):
                hits.append(article)
                break
    hits.sort(key=lambda a: (a.get("updated_at") or "", a["id"]), reverse=True)
    return [_summary(a, site_url) for a in hits[:limit]]


# ------------------------------------------------------ jobs (intake-time)

def published_for_query(db, key: str, *, ckg=None, site_url=None) -> dict | None:
    """A DONE job with this intake key that left a live page: {url, article_id, job_id}.

    The page is the one the job published (S1 article ID, checked against the
    canonical CKG when given) or the existing page it was merged into."""
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id FROM jobs WHERE query_key=? AND state='DONE' ORDER BY updated_at DESC, id DESC", (key,))]
    for row in rows:
        workspace = db.workspace(row["id"])
        try:
            report = util.read_json(workspace / "report.json")
        except (OSError, ValueError):
            report = {}
        merged = (report or {}).get("dedupe") or {}
        if merged.get("outcome") in ("existing", "refresh") and merged.get("url"):
            return {"url": merged["url"], "article_id": merged.get("article_id"), "job_id": row["id"]}
        try:
            s1 = util.read_json(workspace / "stages" / "S1" / "output.json")
        except (OSError, ValueError):
            continue
        if not s1.get("article_id") or not s1.get("slug") or s1.get("dedupe", {}).get("outcome") in MERGED_OUTCOMES:
            continue
        if ckg is not None:
            article = ckg.get("article", s1["article_id"])
            if not _live(article):
                continue
            return dict(_summary(article, site_url), job_id=row["id"])
        return {"url": article_url(site_url, s1["slug"]), "article_id": s1["article_id"], "job_id": row["id"]}
    return None


# ----------------------------------------------------------- after S1 hook

def _db_of(ctx):
    found = getattr(getattr(ctx, "_executor", None), "db", None)
    if found is None:
        found = (getattr(getattr(ctx, "services", None), "extra", None) or {}).get("job_db")
    return found


def _ckg_of(ctx):
    services = getattr(ctx, "services", None)
    if services is None:
        return None
    from harness.research import common
    try:
        return common.ckg_store(services)
    except Exception:  # noqa: BLE001 - no CKG means nothing to merge into
        return None


def after_s1(ctx, out: dict) -> dict:
    """Compare S1's dedupe key with live articles and active jobs; re-lane the job.

    Returns the S1 output with a ``dedupe`` section:
    ``outcome`` new / existing / joined / refresh, plus ``url``/``article_id``
    (existing, refresh), ``job_id`` (joined: the job ridden) and ``related``."""
    db = _db_of(ctx)
    if db is None or not util.is_valid_id(getattr(ctx, "job_id", "") or "", "job"):
        return out
    config = getattr(getattr(ctx, "services", None), "config", None) or {}
    opts = settings(config)
    site_url = str(config.get("site", {}).get("url", ""))
    job = db.get(ctx.job_id) or {}
    intake = (getattr(ctx, "input", None) or {}).get("intake") or {}
    key, type_id = out.get("dedupe_key"), out.get("type")
    ckg = _ckg_of(ctx)
    existing = find_article_by_key(ckg, key, site_url=site_url, exclude={out.get("article_id")})
    refresh = job.get("kind") == "refresh" or (bool(intake.get("refresh_requested")) and existing is not None)
    result = {"key": key, "outcome": "new", "related": []}
    if refresh and (existing or intake.get("refresh_of")):
        target = existing or {"article_id": intake.get("refresh_of"), "url": intake.get("refresh_url")}
        lane = db.relane(ctx.job_id, type_id, kind="refresh")
        result.update(outcome="refresh", article_id=target.get("article_id"), url=target.get("url"), lane=lane)
    elif existing is not None and job.get("kind") in DEDUPE_KINDS:
        lane = db.relane(ctx.job_id, type_id)
        result.update(outcome="existing", article_id=existing["article_id"], url=existing["url"], lane=lane)
    else:
        leader = db.claim_dedupe_key(ctx.job_id, key) if job.get("kind") in DEDUPE_KINDS else None
        lane = db.relane(ctx.job_id, type_id)
        result["lane"] = lane
        if leader is not None:
            result.update(outcome="joined", job_id=leader["id"])
        else:
            result["related"] = related_articles(ckg, out.get("subject_entity_id"), key=key, site_url=site_url,
                                                 limit=opts["related_max"], exclude={out.get("article_id")})
    audit = {("leader_job_id" if k == "job_id" else k): v for k, v in result.items() if k != "related"}
    db.event(ctx.job_id, "dedupe", "S1", **audit, related=[r["article_id"] for r in result["related"]])
    return dict(out, dedupe=result)


def merged_outcome(ctx) -> dict | None:
    """The S1 dedupe section when this job ends without writing an article."""
    try:
        s1 = ctx.outputs("S1")
    except KeyError:
        return None
    section = (s1 or {}).get("dedupe") or {}
    return section if section.get("outcome") in MERGED_OUTCOMES else None


def _merged_report(ctx, merged: dict) -> dict:
    report = {"job_id": ctx.job_id, "state": "DONE", "at": getattr(ctx, "clock", util.now_iso)(),
              "publication": None, "dedupe": merged, "url": merged.get("url")}
    db = _db_of(ctx)
    if db is not None:
        report["report_to"] = db.report_targets(merged["job_id"]) if merged.get("outcome") == "joined" else []
    util.atomic_write_json(ctx.workspace / "report.json", report)
    return report


def refresh_link(ctx) -> dict | None:
    """A refresh job tied at intake to an existing article: the S1 output without S1.

    The differential update is M3 (R-10-14); until then the job only records
    the kind, the lane and the article it refers to, with no model call."""
    intake = (getattr(ctx, "input", None) or {}).get("intake") or {}
    db = _db_of(ctx)
    if not intake.get("refresh_of") or db is None:
        return None
    job = db.get(ctx.job_id) or {}
    if job.get("kind") != "refresh":
        return None
    result = {"key": None, "outcome": "refresh", "article_id": intake["refresh_of"],
              "url": intake.get("refresh_url"), "lane": job.get("lane"), "related": []}
    db.event(ctx.job_id, "dedupe", "S1", **{k: v for k, v in result.items() if k != "related"}, related=[])
    return {"skipped": "refresh", "type": job.get("type"), "dedupe": result}


def s1_stage(fn):
    """Wrap the S1 stage: run it unchanged, then ``after_s1``."""
    def stage(ctx):
        linked = refresh_link(ctx)
        if linked is not None:
            return linked
        out = fn(ctx)
        if out.get("_wait_user"):
            return out  # S1 stopped to ask the user (WP-M2-07B); no key yet, nothing to compare
        return after_s1(ctx, out)
    stage.__name__ = getattr(fn, "__name__", "s1") + "+dedupe"
    return stage


def guard(fn):
    """Wrap a stage after S1: skipped when S1 merged the job (no model call, no article)."""
    def stage(ctx):
        merged = merged_outcome(ctx)
        if merged is None:
            return fn(ctx)
        if ctx.stage == "S12":
            return _merged_report(ctx, merged)
        out = {"skipped": "dedupe", "outcome": merged["outcome"]}
        if ctx.stage == "S10":
            out["_built"] = True
        return out
    stage.__name__ = getattr(fn, "__name__", "stage") + "+guard"
    return stage


def wire(stages: list) -> list:
    """S1 gets ``after_s1``; every later stage gets ``guard`` (harness.pipeline)."""
    out, seen_s1 = [], False
    for name, fn in stages:
        if name == "S1":
            out.append((name, s1_stage(fn)))
            seen_s1 = True
        elif seen_s1:
            out.append((name, guard(fn)))
        else:
            out.append((name, fn))
    return out
