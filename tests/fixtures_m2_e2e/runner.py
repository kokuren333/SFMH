"""Scripted model for the WP-M2-11 end-to-end tests: one fake runner for every role, S1-S9.

Answers by prompt name and routes per job (``job_id``) to that job's case, so one
``Services`` (as a worker uses) can carry several jobs at once. The writer and the
reviewers are not canned answers: the writer builds a correct draft from the claims
S7 gives it (one claim block per claim, numbers as references), the reviewers find
nothing. Schemas are validated as the real runner does. A case may carry ``hooks``
(prompt -> callable(job_id)) run before the answer: the lane test's wait points.
No network, no model.
"""

from __future__ import annotations

import copy
import json
import threading

from harness.models.jsonschema_lite import validate
from harness.services import ModelResult

FAMILY = "fake"
KEY_NUMBER_TYPES = ("key_number", "epidemiology")
JAPAN_TYPES = ("recommendation", "regulatory_jp", "definition", "background", "criteria_item", "dosage",
               "epidemiology")


class E2ERunner:
    """``cases[job_id]`` is the case dict (tests/fixtures_m2_e2e/cases.py) of that job."""

    def __init__(self):
        self.cases: dict[str, dict] = {}
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def assign(self, job_id: str, case: dict) -> None:
        with self._lock:
            self.cases[job_id] = case

    def prompts(self, job_id: str) -> list[str]:
        with self._lock:
            return [c["prompt"] for c in self.calls if c["job_id"] == job_id]

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        with self._lock:
            self.calls.append({"role": role, "prompt": prompt, "job_id": job_id, "stage": stage,
                               "variables": copy.deepcopy(variables)})
            case = self.cases.get(job_id)
        if case is None:
            raise AssertionError(f"no case assigned to job {job_id} (prompt {prompt})")
        hook = (case.get("hooks") or {}).get(prompt)
        if hook is not None:  # a test's wait point (lane test), run outside the lock
            hook(job_id)
        handler = HANDLERS.get(prompt)
        if handler is None:
            raise AssertionError(f"no scripted answer for prompt {prompt}")
        output = copy.deepcopy(handler(case, input_text, variables or {}))
        if schema is not None:
            validate(output, schema)
        return ModelResult(output, role, "fake-" + role, FAMILY, prompt_version=prompt + ".fake")


# ---------------------------------------------------------------------------
# research (S1-S5)
# ---------------------------------------------------------------------------

def _classify(case, _text, _v):
    return case["classify"]


def _provisional(case, _text, _v):
    if "provisional" not in case:
        raise AssertionError("research_provisional was not expected for this case")
    return case["provisional"]


def _plan(case, _text, _v):
    return case["plan"]


def _select(_case, text, variables):
    listing = json.loads(text)
    n = int(variables.get("max_select") or 1)
    return {"selected": [{"index": item["index"], "reason": "上位"} for item in listing[:n]]}


def _sufficiency(_case, text, _v):
    return {"items": [{"id": row["id"], "passed": True, "reason": "資料で確認した"} for row in json.loads(text)]}


# ---------------------------------------------------------------------------
# extraction (S4): the case's claims whose snippets are all in the chunk
# ---------------------------------------------------------------------------

def _claims_in(case, text):
    out = []
    for claims in case["claims"].values():
        for claim in claims:
            if all(s["text"] in text for s in claim["snippets"]):
                out.append(claim)
    return out


def _extract(case, text, _v):
    return {"claims": _claims_in(case, text)}


def _second(case, text, _v):
    for claim in _claims_in(case, text):
        num = claim.get("numeric")
        if claim["claim_type"] == "key_number" and claim["decisive"] and num:
            return {"found": True, "measure": num["measure"], "value": num["value"], "ci_low": num["ci_low"],
                    "ci_high": num["ci_high"], "ci_level": num["ci_level"], "unit": num["unit"],
                    "analysis_set": num["analysis_set"], "snippet": claim["snippets"][0]["text"]}
    return {"found": False, "measure": None, "value": None, "ci_low": None, "ci_high": None, "ci_level": None,
            "unit": None, "analysis_set": "not_reported", "snippet": None}


def _requote(_case, _text, _v):
    raise AssertionError("extract_requote: every scripted snippet is a verbatim quote")


# ---------------------------------------------------------------------------
# reviews (S6, S8): nothing found
# ---------------------------------------------------------------------------

def _review_research(_case, _text, _v):
    return {"missing": [], "undefined_terms": [], "advice": []}


def _review_write(_case, _text, _v):
    return {"defects": [], "advice": []}


# ---------------------------------------------------------------------------
# writer (S7): a correct draft built from the claims S7 sends
# ---------------------------------------------------------------------------

def _claim_block(c):
    return {"type": "claim", "text": c["text"], "claim_ids": [c["id"]]}


def _number_block(c):
    num = c["numeric"]
    text = f"{num['measure']}は {{{{num:{c['id']}:numeric.value}}}}"
    if num.get("ci_low") is not None and num.get("ci_high") is not None:
        text += f"（{{{{num:{c['id']}:numeric.ci}}}}）"
    block = {"type": "claim", "text": text + "。", "claim_ids": [c["id"]]}
    if c["claim_type"] == "key_number":
        block["absolute_unavailable"] = True
    return block


def write_top(payload: dict) -> dict:
    claims = [c for c in payload["claims"] if not c.get("double_extraction")]
    used: set[str] = set()

    def take(pred):
        picked = [c for c in claims if c["id"] not in used and pred(c)]
        used.update(c["id"] for c in picked)
        return picked

    conclusion = take(lambda c: c["claim_type"] == "conclusion")
    if not conclusion:
        for kind in ("definition", "recommendation", "regulatory_jp", "background", "criteria_item", "harm"):
            first = [c for c in claims if c["id"] not in used and c["claim_type"] == kind and not c.get("numeric")]
            if first:
                conclusion = take(lambda c, cid=first[0]["id"]: c["id"] == cid)
                break
    numbers = take(lambda c: c.get("numeric") and c["claim_type"] in KEY_NUMBER_TYPES)
    japan = take(lambda c: c.get("jurisdiction") == "JP" and c["claim_type"] in JAPAN_TYPES
                 and not c.get("numeric"))
    if not japan:  # the only Japanese claim went to the conclusion: show it in the Japan box too
        japan = [c for c in conclusion if c.get("jurisdiction") == "JP"]
    caveats = take(lambda c: c["claim_type"] == "uncertainty")
    summary = take(lambda c: True)
    top = {
        "conclusion": [_claim_block(c) for c in conclusion],
        "glossary": [],
        "summary": [{"type": "prose", "text": "この記事は、集めた資料の記載を順にまとめたものです。"}]
                   + [_number_block(c) if c.get("numeric") and c["claim_type"] in KEY_NUMBER_TYPES
                      else _claim_block(c) for c in summary],
        "key_numbers": [_number_block(c) for c in numbers],
        "japan_box": [_claim_block(c) for c in japan],
        "caveats": [_claim_block(c) for c in caveats] or [
            {"type": "prose", "text": "ここに挙げた内容は、集めた資料の範囲で分かることに限られます。"}],
        "cards": [], "sources": [],
    }
    return {"top": top, "technical_terms": []}


def _write_article(_case, text, _v):
    return write_top(json.loads(text))


def _write_module(_case, text, variables):
    payload = json.loads(text)
    by_id = {c["id"]: c for c in payload["claims"]}
    blocks = [{"type": "prose", "text": f"このページでは{variables.get('module_title') or 'この話題'}を資料ごとに整理します。"}]
    for cid in payload.get("module_claim_ids") or []:
        c = by_id.get(cid)
        if c and not c.get("double_extraction"):
            blocks.append(_number_block(c) if c.get("numeric") and c["claim_type"] in KEY_NUMBER_TYPES
                          else _claim_block(c))
    return {"title": variables.get("module_title") or payload["module"]["title"], "blocks": blocks}


def _write_glossary(_case, text, _v):
    terms = json.loads(text)["terms"]
    return {"entries": [{"term": t, "reading": "", "definition": f"{t}は、この記事で扱う専門の言葉です。"}
                        for t in terms]}


def _write_repair(_case, _text, _v):
    raise AssertionError("write_repair: the scripted draft must pass the gate on the first round")


HANDLERS = {
    "research_classify": _classify, "research_provisional": _provisional, "research_plan": _plan,
    "research_select": _select, "research_sufficiency": _sufficiency,
    "extract_claims": _extract, "extract_second": _second, "extract_requote": _requote,
    "review_research": _review_research, "review_write": _review_write,
    "write_article": _write_article, "write_module": _write_module, "write_glossary": _write_glossary,
    "write_repair": _write_repair,
}
