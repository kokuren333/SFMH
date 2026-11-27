"""Structured draft: read/write, validation and number references (REQ 7.3, R-7-9..R-7-11).

A draft body (``schemas/draft.schema.json``) holds the 8 top slots and the
module pages as block lists. Numbers are never written directly; they are
references ``{{num:<claim_id>:<path>}}`` resolved against the claim's payload
by the renderer (R-7-11).
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator

from harness import util
from harness.ckg.schema import validate as _validate_full
from harness.errors import SchemaError

SCHEMA_PATH = util.ROOT / "schemas" / "draft.schema.json"
DRAFT_FORMAT = 1

# REQ 7.2: order and names are fixed.
TOP_SLOTS = ("conclusion", "glossary", "summary", "key_numbers", "japan_box",
             "caveats", "cards", "sources")
SLOT_TITLES = {
    "conclusion": "結論",
    "glossary": "用語集",
    "summary": "要約",
    "key_numbers": "キーナンバー",
    "japan_box": "日本での扱い",
    "caveats": "まだ分からないこと・留保",
    "cards": "詳しく読む",
    "sources": "出典",
}
# Slots the renderer assembles itself; the writer leaves them empty.
MACHINE_SLOTS = ("cards", "sources")

NUM_REF_RE = re.compile(r"\{\{\s*num:(clm_[0-9a-f]{16}):([A-Za-z0-9_.]+)\s*\}\}")
ANY_REF_RE = re.compile(r"\{\{[^{}]*\}\}")


@lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def empty_body(article_type: str) -> dict:
    return {"format": DRAFT_FORMAT, "article_type": article_type,
            "top": {slot: [] for slot in TOP_SLOTS}, "modules": {}, "technical_terms": []}


def errors(body: Any) -> list[str]:
    """Schema violations of a draft body (empty when valid)."""
    return _validate_full(body, schema())


def validate(body: Any) -> None:
    errs = errors(body)
    if errs:
        raise SchemaError("invalid draft: " + "; ".join(errs[:10]))


# ---------------------------------------------------------------------------
# Model-facing schemas (the runner's validator supports a small subset only).
# ---------------------------------------------------------------------------

_LITE_KEYS = {"type", "enum", "required", "properties", "additionalProperties", "minItems", "items"}


def _lite(node: Any, root: dict) -> Any:
    if isinstance(node, dict):
        if "$ref" in node:
            target = root
            for part in node["$ref"][2:].split("/"):
                target = target[part]
            merged = dict(target)
            merged.update({k: v for k, v in node.items() if k != "$ref"})
            return _lite(merged, root)
        out = {}
        for key, value in node.items():
            if key not in _LITE_KEYS:
                continue
            if key == "properties":
                out[key] = {k: _lite(v, root) for k, v in value.items()}
            elif key in ("items", "additionalProperties") and isinstance(value, dict):
                out[key] = _lite(value, root)
            else:
                out[key] = copy.deepcopy(value)
        return out
    return node


def model_schema_top() -> dict:
    """Output schema for prompts/write_article (the 8 slots + marked terms)."""
    root = schema()
    return {
        "type": "object", "additionalProperties": False, "required": ["top"],
        "properties": {
            "top": _lite({"$ref": "#/$defs/top"}, root),
            "technical_terms": {"type": "array", "items": {"type": "string"}},
        },
    }


def model_schema_module() -> dict:
    """Output schema for prompts/write_module (one module page)."""
    return _lite({"$ref": "#/$defs/module"}, schema())


def model_schema_blocks() -> dict:
    """Output schema for a repair: replacement blocks keyed by target."""
    block = _lite({"$ref": "#/$defs/block"}, schema())
    glossary = _lite({"$ref": "#/$defs/glossary_item"}, schema())
    return {
        "type": "object", "additionalProperties": False, "required": ["replacements"],
        "properties": {"replacements": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["page", "slot", "blocks"],
            "properties": {
                "page": {"type": "string"}, "slot": {"type": "string"},
                "block_index": {"type": ["integer", "null"]},
                "blocks": {"type": "array", "items": block},
                "glossary": {"type": "array", "items": glossary},
            }}}},
    }


# ---------------------------------------------------------------------------
# Read / write
# ---------------------------------------------------------------------------

def draft_path(workspace: Path | str) -> Path:
    return Path(workspace) / "draft.json"


def save(workspace: Path | str, body: dict) -> Path:
    validate(body)
    path = draft_path(workspace)
    util.atomic_write_json(path, body)
    return path


def load(workspace: Path | str) -> dict | None:
    path = draft_path(workspace)
    if not path.exists():
        return None
    data = util.read_json(path)
    # Accept the CKG record shape too (body inside).
    if isinstance(data, dict) and data.get("record_type") == "draft":
        data = data["body"]
    return data


def to_record(article_id: str, body: dict) -> dict:
    """The CKG `draft` record (id == article_id, M1_CONTRACTS §4)."""
    return {"id": article_id, "record_type": "draft", "schema_version": 1,
            "article_id": article_id, "body": body}


# ---------------------------------------------------------------------------
# Traversal
# ---------------------------------------------------------------------------

def iter_slots(body: dict) -> Iterator[tuple[str, str, list]]:
    """(page, slot, blocks) for every block list: top slots, then modules (sorted)."""
    top = body.get("top", {})
    for slot in TOP_SLOTS:
        if slot == "glossary":
            continue
        yield "top", slot, top.get(slot, []) or []
    for mid in sorted(body.get("modules", {})):
        yield mid, "blocks", body["modules"][mid].get("blocks", []) or []


def iter_blocks(body: dict) -> Iterator[tuple[str, str, int, dict]]:
    for page, slot, blocks in iter_slots(body):
        for i, block in enumerate(blocks):
            yield page, slot, i, block


def block_texts(block: dict) -> list[str]:
    texts = [block.get("text") or "", block.get("caption") or "", block.get("title") or ""]
    for row in block.get("rows", []) or []:
        texts.extend(str(c) for c in row)
    texts.extend(block.get("columns", []) or [])
    return [t for t in texts if t]


def claim_ids_in(body: dict, page: str | None = None) -> list[str]:
    """Every claim ID referenced by a page (blocks, glossary, number refs), in order."""
    seen: dict[str, None] = {}
    for p, _slot, _i, block in iter_blocks(body):
        if page is not None and p != page:
            continue
        for cid in block.get("claim_ids", []) or []:
            seen.setdefault(cid, None)
        for cid in block.get("absolute_claim_ids", []) or []:
            seen.setdefault(cid, None)
        for text in block_texts(block):
            for m in NUM_REF_RE.finditer(text):
                seen.setdefault(m.group(1), None)
    if page in (None, "top"):
        for item in body.get("top", {}).get("glossary", []) or []:
            for cid in item.get("claim_ids", []) or []:
                seen.setdefault(cid, None)
    return list(seen)


def strip_refs(text: str) -> str:
    """Text with number references removed (for direct-number detection)."""
    return ANY_REF_RE.sub(" ", text or "")


# ---------------------------------------------------------------------------
# Number references
# ---------------------------------------------------------------------------

class NumRefError(ValueError):
    pass


def format_number(value: Any) -> str:
    """Deterministic display of a payload number (no float noise, no trailing zeros)."""
    if isinstance(value, bool) or value is None:
        raise NumRefError("not a number")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        if "e" in text or "E" in text:
            text = f"{value:.10f}".rstrip("0").rstrip(".")
        if text.endswith(".0"):
            text = text[:-2]
        return text
    return str(value)


def resolve_path(claim: dict, path: str) -> tuple[Any, str]:
    """Value at `path` of a claim and its display text.

    Supported: ``numeric.<field>``, ``numeric.ci`` (``low–high``),
    ``numeric.value_part.<i>`` (i-th number of a composite text value, D-67),
    ``numeric.quantities.<i>.value`` (labelled quantity, D-67),
    ``numeric.arms.<i>.<field>``, ``numeric.arms.<i>.rate_pct`` is not
    supported on purpose (no hidden arithmetic).
    """
    parts = path.split(".")
    if not parts or parts[0] != "numeric":
        raise NumRefError(f"unsupported reference path {path!r}")
    numeric = claim.get("numeric")
    if not isinstance(numeric, dict):
        raise NumRefError(f"claim {claim.get('id')} has no numeric payload")
    if len(parts) == 3 and parts[1] == "value_part":
        # D-67: the i-th number of a composite text value ("154研究、7837人" → 154, 7837),
        # so that each quantity can be written with its own label. No arithmetic.
        value = numeric.get("value")
        tokens = util.numbers_in(value) if isinstance(value, str) else []
        if not parts[2].isdigit() or int(parts[2]) >= len(tokens):
            raise NumRefError(f"bad value_part in {path!r} (claim {claim.get('id')})")
        token = tokens[int(parts[2])]
        return token, token
    if parts == ["numeric", "ci"]:
        lo, hi = numeric.get("ci_low"), numeric.get("ci_high")
        if lo is None or hi is None:
            raise NumRefError(f"claim {claim.get('id')} has no confidence interval")
        return [lo, hi], f"{format_number(lo)}–{format_number(hi)}"
    node: Any = numeric
    for part in parts[1:]:
        if isinstance(node, list):
            if not part.isdigit() or int(part) >= len(node):
                raise NumRefError(f"bad index in {path!r}")
            node = node[int(part)]
        elif isinstance(node, dict):
            if part not in node:
                raise NumRefError(f"{path!r} not in claim {claim.get('id')}")
            node = node[part]
        else:
            raise NumRefError(f"bad path {path!r}")
    if isinstance(node, (dict, list)) or node is None:
        raise NumRefError(f"{path!r} is not a value")
    return node, format_number(node) if not isinstance(node, str) else node


def num_refs(text: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in NUM_REF_RE.finditer(text or "")]


def substitute(text: str, repl: Callable[[str, str], str]) -> list[tuple[bool, str]]:
    """Split `text` into (is_markup, piece) with each number reference replaced by repl()."""
    out: list[tuple[bool, str]] = []
    pos = 0
    for m in NUM_REF_RE.finditer(text or ""):
        if m.start() > pos:
            out.append((False, text[pos:m.start()]))
        out.append((True, repl(m.group(1), m.group(2))))
        pos = m.end()
    if pos < len(text or ""):
        out.append((False, text[pos:]))
    return out
