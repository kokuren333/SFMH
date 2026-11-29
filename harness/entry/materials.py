"""Material for completion / failure reports, read from a job's workspace (read only).

Sources (M1_CONTRACTS §2, §5): `render/*.json` (S10 RenderedArticle: slug,
title, article_type, pages), `ckg_diff/article/*.json` (article record:
disclosure (a)-(e), provisional type, claim usage), `ckg_diff/claim/*.json`
(double extraction status), `stages/S9/output.json` (failed gates, block
reason) and the job row's `error` (stage, type, message). Anything missing
is reported as None and shown as 「不明」; nothing is filled in by guess.
"""

from __future__ import annotations

from html import unescape
import json
from pathlib import Path
import re

from harness.util import read_json

_TAG_RE = re.compile(r"<[^>]+>")
_SUP_RE = re.compile(r"<sup\b[^>]*>.*?</sup>", re.S | re.I)
_SECTION_RE = re.compile(r'<section\b[^>]*id="conclusion"[^>]*>(.*?)</section>', re.S | re.I)
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
_CERTAINTY_RE = re.compile(r'data-certainty="[^"]*"[^>]*>\s*<dt>[^<]*</dt>\s*<dd>(.*?)</dd>', re.S | re.I)
_SUMMARY_CHARS = 300


def _read(path: Path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def _plain(html: str) -> str:
    text = _TAG_RE.sub("", _SUP_RE.sub("", html))
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _first_sentence(text: str) -> str:
    match = re.search(r"^.+?(?:[。！？]|[.!?](?=\s|$))", text)
    return (match.group(0) if match else text).strip()


def _rendered(workspace: Path) -> dict | None:
    for path in sorted((workspace / "render").glob("*.json")):
        data = _read(path)
        if isinstance(data, dict) and data.get("slug"):
            return data
    return None


def _article(workspace: Path, slug: str | None) -> dict | None:
    found = None
    for path in sorted((workspace / "ckg_diff" / "article").glob("*.json")):
        data = _read(path)
        if not isinstance(data, dict):
            continue
        if slug is None or data.get("slug") == slug:
            return data
        found = found or data
    return found


def _top_html(rendered: dict) -> str:
    pages = rendered.get("pages") or {}
    for key in ("index.html", "top", "top.html"):
        if isinstance(pages.get(key), str):
            return pages[key]
    return ""


def _disagreements(workspace: Path, article: dict | None) -> int | None:
    claim_dir = workspace / "ckg_diff" / "claim"
    if not claim_dir.is_dir():
        return None
    used = {u.get("claim_id") for u in (article or {}).get("claim_usage") or [] if isinstance(u, dict)}
    count = 0
    for path in claim_dir.glob("*.json"):
        claim = _read(path)
        if not isinstance(claim, dict) or (used and claim.get("id") not in used):
            continue
        if (claim.get("double_extraction") or {}).get("status") == "disagree":
            count += 1
    return count


def completion_material(workspace, url_for) -> dict:
    """Title, URL, one-line conclusion, certainty, caveat counts, provisional type."""
    workspace = Path(workspace)
    rendered = _rendered(workspace) or {}
    slug = rendered.get("slug")
    article = _article(workspace, slug)
    slug = slug or (article or {}).get("slug")
    material = {"slug": slug, "url": url_for(slug) if slug else None,
                "title": rendered.get("title") or (article or {}).get("title"),
                "conclusion": None, "certainty": None, "type_name": None, "provisional": False,
                "harm_gaps": None, "disagreements": None, "unreached": None}
    section = _SECTION_RE.search(_top_html(rendered))
    if section:
        paragraph = _P_RE.search(section.group(1))
        if paragraph and _plain(paragraph.group(1)):
            material["conclusion"] = _first_sentence(_plain(paragraph.group(1)))
        certainty = [_plain(c) for c in _CERTAINTY_RE.findall(section.group(1))]
        if certainty:
            material["certainty"] = "、".join(dict.fromkeys(c for c in certainty if c)) or None
    if article:
        disclosure = article.get("disclosure") or {}
        a, d, e = (disclosure.get(k) or {} for k in ("a", "d", "e"))
        material["type_name"] = a.get("type_name") or a.get("type_id") or article.get("article_type")
        material["provisional"] = bool(a.get("provisional") or article.get("provisional_type"))
        if "unreached" in d:
            material["unreached"] = int(d.get("unreached") or 0)
        if "applicable" in e:
            material["harm_gaps"] = (sum(1 for i in e.get("items") or [] if i.get("passed") is False)
                                     if e.get("applicable") else 0)
        material["disagreements"] = _disagreements(workspace, article)
    elif rendered.get("article_type"):
        material["type_name"] = rendered["article_type"]
    return material


def failure_material(workspace, job: dict) -> dict:
    """Stage, gate names and a short summary of where it stopped; the advice category."""
    workspace = Path(workspace)
    error = {}
    if job.get("error"):
        try:
            error = json.loads(job["error"]) if isinstance(job["error"], str) else dict(job["error"])
        except (ValueError, TypeError):
            error = {"message": str(job["error"])}
    stage = error.get("stage") or job.get("current_stage")
    gates = []
    s9 = _read(workspace / "stages" / "S9" / "output.json") if stage == "S9" or job.get("state") == "GATE_BLOCKED" else None
    if isinstance(s9, dict):
        gates = [g for g in s9.get("failed_gates") or [] if isinstance(g, str)]
    summary = error.get("message") or (s9 or {}).get("block_reason")
    if isinstance(summary, str):
        summary = re.sub(r"\s+", " ", summary).strip()
        if len(summary) > _SUMMARY_CHARS:
            summary = summary[:_SUMMARY_CHARS - 1] + "…"
    if job.get("state") == "GATE_BLOCKED" or error.get("type") == "GateBlocked":
        category = "gate"
    elif error.get("type") in {"TransientError", "BudgetExceeded"}:
        category = "transient"
    else:
        category = "other"
    return {"stage": stage, "gates": gates, "summary": summary or None, "category": category}


def read_report(workspace) -> dict | None:
    """The job's `report.json` (S12, or the merged-job report of `harness.jobs.dedupe`), or None."""
    data = _read(Path(workspace) / "report.json")
    return data if isinstance(data, dict) else None
