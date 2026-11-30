"""SCALE_CONTENT (D-123): the scoring breakdown of a scale, named to the writer and checked in S7.

    scoring_payload(claims, *, type_def, s1, s5, ckg, input_text) -> dict | None
    missing_groups(scoring, body) -> list[str]
    repair_item(scoring, missing) -> dict

When the job's subject is a scale (the type's ``[profiles.scale]``, read the way
S5 reads it: S5's ``profiles`` or ``profiles.active_profiles``), the claims about
the subject are read with the same deterministic reading SC2 uses
(``profiles.scoring_groups``: items, item_scores, total, interpretation). The
writer gets them by name (``scoring`` in the S7 input), with the number
references each claim can give: a number of the body must be a ``{{num:…}}``
reference to a claim's numeric payload (R-7-11 / MC-2), so a claim without a
payload names the part of the scale but gives no number.

After the top is written, S7 checks deterministically that every group present
in ``scoring`` is cited on the article top; a group none of whose claims is cited
there is missing. S7 then asks the writer once to add them (one repair call), and
records the outcome. A breakdown still missing after that call never stops the
stage or the publication (G-1 の 4: no new stop condition; G-5).
"""

from __future__ import annotations

from typing import Any

from harness.research import profiles as P

from . import draft as DR

#: The check ID of the in-S7 repair (not a gate check; never stops publication).
CHECK_ID = "SCORING"
#: The top slot the breakdown is written in (the first chapter after the conclusion).
SLOT = "summary"
GROUP_LABELS = dict(P.SCORING_GROUPS)


def scale_active(type_def: dict, s1: dict, s5: dict | None, ckg: Any = None, input_text: str = "") -> bool:
    if "scale" in ((s5 or {}).get("profiles") or []):
        return True
    if "scale" not in ((type_def or {}).get("profiles") or {}):
        return False
    try:
        return "scale" in P.active_profiles(type_def, s1, ckg, input_text)
    except Exception:  # noqa: BLE001 - a missing record only loses the scale reading
        return False


def _about_subject(claim: dict, subject_id: str | None, names: list[str]) -> bool:
    ids = {e.get("entity_id") for e in claim.get("entities") or []}
    return bool(subject_id and subject_id in ids) or P.mentions(claim.get("text", ""), names)


def _sc2_row(s5: dict | None) -> dict | None:
    return next((r for r in (s5 or {}).get("table") or [] if isinstance(r, dict) and r.get("id") == "SC2"), None)


def worded_refs(claim: dict) -> list[str]:
    """References to the word-for-word quantities of a claim (D-71: a range 「1〜4」, a bound
    「8以下」), which S4 keeps out of ``quantities``. A score range of a scale is usually one."""
    out = []
    for i, w in enumerate((claim.get("numeric") or {}).get("worded_quantities") or []):
        if isinstance(w, dict) and str(w.get("expression") or "").strip():
            out.append(f"{{{{num:{claim['id']}:numeric.worded_quantities.{i}.expression}}}}"
                       f"  （{w.get('label') or ''}、原文の表記「{w['expression']}」"
                       + (f"、単位 {w['unit']}" if w.get("unit") else "") + "）")
    return out


def scoring_payload(claims: list[dict], *, type_def: dict, s1: dict, s5: dict | None, ckg: Any = None,
                    input_text: str = "", ref_hints=None, withheld=None) -> dict | None:
    """The scoring claims of a scale subject among the article's candidate claims, by group.

    ``ref_hints(claim)`` gives the number references of a claim with a numeric payload
    (S7's ``_ref_hints``); ``withheld(claim)`` is true when its number must not be written
    (double extraction disagree). None when the subject is not a scale or no claim states
    any part of the breakdown.
    """
    if not scale_active(type_def, s1, s5, ckg, input_text):
        return None
    try:
        names = P.subject_names(s1, ckg, input_text)
    except Exception:  # noqa: BLE001
        names = P.subject_names(s1, None, input_text)
    subject_id = s1.get("subject_entity_id") or next(
        (e.get("entity_id") for e in s1.get("entities") or [] if e.get("role") == "subject"), None)
    row = _sc2_row(s5)
    sc2_ids = set((row or {}).get("evidence_claim_ids") or [])
    groups: dict[str, list[dict]] = {g: [] for g, _ in P.SCORING_GROUPS}
    for c in claims:
        if c["id"] not in sc2_ids and not _about_subject(c, subject_id, names):
            continue
        found = P.scoring_groups(c)
        if not found:
            continue
        entry = {"id": c["id"]}
        if c.get("numeric") and not (withheld and withheld(c)):
            entry["number_refs"] = (list(ref_hints(c)) if ref_hints else []) + worded_refs(c)
        else:
            entry["number_refs"] = []
            entry["no_number"] = ("数値ペイロードがない（数字は書けない。項目の名前・段階の言葉だけを書く）"
                                  if not c.get("numeric") else "値が割れた数値（数字は書かない）")
        for g in found:
            groups[g].append(entry)
    present = [g for g, _ in P.SCORING_GROUPS if groups[g]]
    if not present:
        return None
    return {
        "slot": SLOT,
        "sc2": (row or {}).get("status"),
        "groups": [{"group": g, "label": GROUP_LABELS[g], "claims": groups[g]} for g in present],
        "absent_groups": [GROUP_LABELS[g] for g, _ in P.SCORING_GROUPS if not groups[g]],
    }


def group_ids(scoring: dict | None) -> dict[str, list[str]]:
    return {g["group"]: [c["id"] for c in g["claims"]] for g in (scoring or {}).get("groups") or []}


def top_body_ids(body: dict) -> set[str]:
    """Claim IDs cited by the blocks of the article top (glossary entries do not count)."""
    ids: set[str] = set()
    for page, _slot, _i, block in DR.iter_blocks(body):
        if page != "top":
            continue
        ids |= set(block.get("claim_ids") or []) | set(block.get("absolute_claim_ids") or [])
        for text in DR.block_texts(block):
            ids |= {cid for cid, _p in DR.num_refs(text)}
    return ids


def missing_groups(scoring: dict | None, body: dict) -> list[str]:
    """Groups of ``scoring`` none of whose claims is cited on the article top (group order)."""
    on_top = top_body_ids(body)
    return [g for g, ids in group_ids(scoring).items() if not set(ids) & on_top]


def uncited_claims(scoring: dict | None, body: dict) -> list[str]:
    on_top = top_body_ids(body)
    return sorted({cid for ids in group_ids(scoring).values() for cid in ids if cid not in on_top})


def repair_item(scoring: dict, missing: list[str]) -> dict:
    """The one repair instruction of the in-S7 scoring check (input of ``write_repair``)."""
    ids = group_ids(scoring)
    parts = "、".join(f"{GROUP_LABELS[g]}（claim: {', '.join(ids[g])}）" for g in missing)
    return {
        "target": {"page": "top", "slot": SLOT, "block_index": None},
        "check_id": CHECK_ID,
        "instruction": (
            "記事トップに採点の内訳がそろっていません。足りない区分: " + parts + "。"
            "`current_blocks` の top/summary のブロックをすべてそのまま残し、尺度の構成を述べたブロックの後ろに、"
            "入力の `scoring` の claim を使って採点の内訳のブロックを足したスロット全体を返してください"
            "（書き方は執筆の規則の「採点の内訳」と同じ。項目ごとに 1 ブロック、数字は `number_refs` の参照だけ、"
            "「項目→説明」型の表にしない）。数値ペイロードのない claim は数字なしで項目の名前・段階の言葉だけを書きます。"
            "ほかのスロットは出力しないでください。"),
    }
