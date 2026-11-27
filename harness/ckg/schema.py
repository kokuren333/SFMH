"""A small JSON Schema validator (the subset used by `schemas/ckg/`).

Supported keywords: type, required, properties, additionalProperties, enum,
const, items, minItems, minLength, maxLength, pattern, minimum, maximum,
allOf, anyOf, oneOf, not, if/then/else, $ref (same document, `#/$defs/...`).
Unknown keywords are ignored (as in JSON Schema). Standard library only.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from harness import util
from harness.errors import SchemaError

SCHEMA_DIR = util.ROOT / "schemas" / "ckg"

RECORD_TYPES = (
    "source", "source_version", "snippet", "entity", "claim",
    "article", "revision", "unreached_source", "draft",
)


class RecordInvalid(SchemaError):
    """A CKG record failed schema validation. `.errors` lists the violations."""

    def __init__(self, message: str, errors: list[str]):
        super().__init__(message + ": " + "; ".join(errors[:5]) + (" ..." if len(errors) > 5 else ""))
        self.errors = errors


_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


@lru_cache(maxsize=512)
def _regex(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def _equal(a: Any, b: Any) -> bool:
    # JSON equality: True != 1, but 1 == 1.0.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def _resolve(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref!r} (only same-document '#/...')")
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def _ptr(path: str) -> str:
    return path or "/"


def validate(instance: Any, schema: dict, root: dict | None = None, path: str = "") -> list[str]:
    """Return a list of human-readable violations (empty when valid)."""
    root = schema if root is None else root
    errors: list[str] = []
    if schema is True or schema == {}:
        return errors
    if schema is False:
        return [f"{_ptr(path)}: not allowed"]

    if "$ref" in schema:
        errors += validate(instance, _resolve(schema["$ref"], root), root, path)

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](instance) for t in types):
            return errors + [f"{_ptr(path)}: expected {'/'.join(types)}, got {type(instance).__name__}"]

    if "const" in schema and not _equal(instance, schema["const"]):
        errors.append(f"{_ptr(path)}: must be {schema['const']!r}")
    if "enum" in schema and not any(_equal(instance, e) for e in schema["enum"]):
        errors.append(f"{_ptr(path)}: {instance!r} not in {schema['enum']}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{_ptr(path)}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{_ptr(path)}: longer than {schema['maxLength']}")
        if "pattern" in schema and not _regex(schema["pattern"]).search(instance):
            errors.append(f"{_ptr(path)}: {instance[:60]!r} does not match {schema['pattern']}")

    if _TYPES["number"](instance):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{_ptr(path)}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{_ptr(path)}: above maximum {schema['maximum']}")

    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{_ptr(path)}: missing required '{key}'")
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors += validate(value, props[key], root, f"{path}/{key}")
            elif "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    errors.append(f"{_ptr(path)}: unexpected key '{key}'")
                elif isinstance(extra, dict):
                    errors += validate(value, extra, root, f"{path}/{key}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{_ptr(path)}: needs at least {schema['minItems']} item(s)")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(instance):
                errors += validate(item, schema["items"], root, f"{path}/{i}")

    for sub in schema.get("allOf", []):
        errors += validate(instance, sub, root, path)
    if "anyOf" in schema:
        if not any(not validate(instance, sub, root, path) for sub in schema["anyOf"]):
            errors.append(f"{_ptr(path)}: matches none of anyOf")
    if "oneOf" in schema:
        n = sum(1 for sub in schema["oneOf"] if not validate(instance, sub, root, path))
        if n != 1:
            errors.append(f"{_ptr(path)}: matches {n} of oneOf (need exactly 1)")
    if "not" in schema and not validate(instance, schema["not"], root, path):
        errors.append(f"{_ptr(path)}: must not match 'not' schema")
    if "if" in schema:
        if not validate(instance, schema["if"], root, path):
            if "then" in schema:
                errors += validate(instance, schema["then"], root, path)
        elif "else" in schema:
            errors += validate(instance, schema["else"], root, path)
    return errors


@lru_cache(maxsize=None)
def _load(record_type: str, schema_dir: str) -> dict:
    return json.loads((Path(schema_dir) / f"{record_type}.schema.json").read_text(encoding="utf-8"))


def load_schema(record_type: str, schema_dir: Path | None = None) -> dict:
    if record_type not in RECORD_TYPES:
        raise ValueError(f"unknown record_type {record_type!r}")
    return _load(record_type, str(schema_dir or SCHEMA_DIR))


def record_errors(record: Any, record_type: str | None = None) -> list[str]:
    """Schema violations plus the record-level invariants a schema cannot express."""
    if not isinstance(record, dict):
        return ["/: record must be an object"]
    rt = record_type or record.get("record_type")
    if rt not in RECORD_TYPES:
        return [f"/record_type: unknown record_type {rt!r}"]
    errors = validate(record, load_schema(rt))
    if record_type and record.get("record_type") != record_type:
        errors.append(f"/record_type: expected {record_type!r}")
    if rt == "snippet" and isinstance(record.get("text"), str) and record.get("hash") != util.sha256_text(record["text"]):
        errors.append("/hash: does not equal sha256(text)")
    if rt == "draft" and record.get("id") != record.get("article_id"):
        errors.append("/id: a draft's id must equal its article_id")
    if rt == "article" and isinstance(record.get("pages"), list) and "top" not in record["pages"]:
        errors.append("/pages: must contain 'top'")
    return errors


def validate_record(record: Any, record_type: str | None = None) -> None:
    """Raise RecordInvalid when the record is not valid."""
    errors = record_errors(record, record_type)
    if errors:
        rid = record.get("id") if isinstance(record, dict) else None
        raise RecordInvalid(f"invalid {record_type or (record or {}).get('record_type')} {rid}", errors)
