"""Fields that a re-derivation of the same extraction may change (D-116; COLLISION_DECISION §2).

A claim's ID is random (``s4_extract``: ``util.new_id("claim")``), but S4's
memo across generations (``stages/S4/persist/``) keeps the raw extraction
with its IDs and provenance, so a published job redone from S4 produces the
same claims again under the same IDs. Only the post-processing is redone,
and it may attach other values to a few fields:

* claim ``entities`` and the entity IDs inside ``recommendation``
  (``target_entity_id``, ``intervention_entity_id``): entity resolution
  against whatever the canonical CKG held at the time;
* claim ``claim_type``: ``extract/caps.py`` demotes conclusions beyond the
  job's cap to ``background``, so the type depends on the job's set of
  sources;
* snippet ``locator``: the model's hint of where the text is (a snippet's ID
  comes from its source version and text, so another job extracting the same
  sentence gets the same ID).

When a record of a job has the same ID as a canonical record and differs from
it in these fields only, the canonical record is the correct one: the job uses
it as it is and its own version is not merged. Any other difference (text,
evidence, numbers, certainty, jurisdiction, population, provenance, status,
the recommendation's direction / strength / issuer, a snippet's text / hash /
source version) is not a re-derivation and is refused as before.

This is the one definition: the re-publication (``harness/publish/republish.py``)
uses it, and S4 is to use the same one when it starts reusing canonical
records (THINFIX job 3, COLLISION_DECISION §4 (2)). Do not widen it to let a
job through.
"""

from __future__ import annotations

# Dotted paths; "recommendation.X" is the key X inside the claim's recommendation object.
DERIVED_FIELDS: dict[str, tuple[str, ...]] = {
    "claim": ("entities", "claim_type",
              "recommendation.target_entity_id", "recommendation.intervention_entity_id"),
    "snippet": ("locator",),
}
# Top-level fields compared key by key (one level down) instead of as a whole.
_NESTED = {"claim": ("recommendation",)}

_MISSING = object()


def differing_fields(record_type: str, old: dict, new: dict) -> list[str]:
    """Paths of the fields that differ between two versions of one record.

    Top-level keys, except the claim's ``recommendation``: when it is an object
    on both sides it is compared key by key (``recommendation.direction`` ...);
    when it is missing or not an object on one side, the path is ``recommendation``.
    """
    nested = _NESTED.get(record_type, ())
    out: list[str] = []
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key, _MISSING), new.get(key, _MISSING)
        if a == b:
            continue
        if key in nested and isinstance(a, dict) and isinstance(b, dict):
            out += [f"{key}.{k}" for k in sorted(set(a) | set(b)) if a.get(k, _MISSING) != b.get(k, _MISSING)]
        else:
            out.append(key)
    return out


def derived_only(record_type: str, old: dict, new: dict) -> list[str] | None:
    """The differing fields when ``old`` and ``new`` differ, and only in derived fields; else ``None``.

    ``None`` for identical records, for a record type without derived fields,
    and for any difference outside ``DERIVED_FIELDS[record_type]``.
    """
    allowed = DERIVED_FIELDS.get(record_type)
    if not allowed or old.get("id") != new.get("id") or old.get("record_type") != new.get("record_type"):
        return None
    fields = differing_fields(record_type, old, new)
    if not fields or any(f not in allowed for f in fields):
        return None
    return fields


def outside(record_type: str, fields: list[str]) -> list[str]:
    """The fields of ``fields`` that are not derived for ``record_type``."""
    allowed = DERIVED_FIELDS.get(record_type, ())
    return [f for f in fields if f not in allowed]
