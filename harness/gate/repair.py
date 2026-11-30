"""Repair instructions from gate failures (R-9-9: fix only the failing places).

    build_repairs(failures, defects, body, ckg) -> [repair]
    block_reason(failures, defects) -> str

A repair has the shape S7's repair mode reads (WP-M1-07):
``{"check_id", "gate", "target": {"page", "slot", "block_index"}, "instruction",
"drop_claim_ids": [...]}``. ``block_index`` None means "the whole slot".
S7 only rewrites targeted blocks, so every repair carries a target; failures
that cannot be located get the slot most likely to hold the fix.

Kinds that rewriting cannot fix (fabricated citation, missing snippet, tier X,
bad Japan tag, empty misread fields) instruct the writer to stop using the
claim (``drop_claim_ids``).
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from harness.write import draft as DR

from .checks import GATE_NAMES, evidence_chain, where_of

DROP_CHECKS = {"MC-1", "MC-3", "MC-9", "MC-10", "MC-15"}
MC2_PAYLOAD = "が根拠スニペットの原文にない"
# D-65 / D-69: ``number_check`` statuses (S9) under which a number defect is kept as a
# residual after the repair budget; every other status keeps blocking.
NUMBER_RESIDUAL_STATUSES = ("verified", "no_numeric")
_CLM_RE = re.compile(r"clm_[0-9a-f]{16}")
_SNP_RE = re.compile(r"snp_[0-9a-f]{16}")
_SRC_RE = re.compile(r"src_[0-9a-f]{16}")
_SV_RE = re.compile(r"sv_[0-9a-f]{16}")

SLOT_FOR_TYPE = {"conclusion": "conclusion", "key_number": "key_numbers", "contraindication": "summary",
                 "harm": "summary", "regulatory_jp": "japan_box", "dosage": "japan_box",
                 "insurance": "japan_box"}

INSTRUCTIONS = {
    "MC-1": "引用が実在しない（または別の論文）出典に基づく claim を使わないこと。該当 claim の主張を削るか、別の実在する claim で書き直す。",
    "MC-2": "数値はすべて {{num:<claim_id>:<path>}} の参照で書き、claim の値と根拠スニペットの原文に一致させること。直接書いた数値を消す。",
    "MC-3": "根拠スニペットが出典本文に存在しない claim を使わないこと。",
    "MC-4": "主張ブロックには根拠 claim ID を付けること。根拠のない主張は削る。説明ブロックに数値・推奨を書かない。",
    "MC-5": "引用番号と出典一覧が対応するように、存在する claim だけを引用すること。",
    "MC-6": "記事トップに必須の claim（結論・結論を左右するキーナンバー・禁忌・重大な害）を使うこと。既存のブロックは残し、該当 claim を引くブロックを加える。",
    "MC-7": "結論ボックスの確実性・対象集団の表現を claim の確実性と対象集団に合わせること（言い過ぎを直す）。",
    "MC-8": "留保に「害の情報は不足」と、何が未確認か（H1〜H3 の未達項目）を書くこと。",
    "MC-9": "日本適用タグの根拠のない claim を使わないこと。",
    "MC-10": "誤読パターン欄に空欄のある key_number claim を使わないこと。",
    "MC-11": "図に使う claim を見直し、図の数値が claim の値と一致するようにすること。",
    "MC-12": "外部の画像・スクリプト・スタイル・フォントを参照しないこと。",
    "MC-13": "用語集は記事特有の専門語（疾患・薬剤・手技・評価尺度・基準名・記事内の略語）に限り、15 語以内にすること。一般語（禁忌・薬価・用量・脱落など）は載せない（不足語の定義の補完と上限での選定は機械が行う）。",
    "MC-14": "開示パネルの項目を揃えること（機械で組み立て直す）。",
    "MC-15": "ティア X の出典に基づく claim を使わないこと。結論はティア A の根拠を持つ claim で書くか、二次情報に基づくことを明示する。",
    "MC-16": "薬剤の禁忌と重大な害（添付文書由来）の claim を記事トップで使うこと。既存のブロックは残し、該当 claim を引くブロックを加える。",
    "D-10": "二重抽出が不一致の数値を本文に書かないこと（両方の値はページ末尾の記録に自動で出る）。",
    "draft_schema": "下書きのスキーマ違反を直すこと。",
    "slots_required": "必須スロットを空にしないこと。",
    # D-128: the machine decides the absolute-measure note (number_postprocess); R-7-7 reaches the
    # writer only when the CKG holds an absolute claim matching the relative one in part.
    "R-7-7": "相対指標のキーナンバーに、同じ対象集団・介入・比較・アウトカムの絶対指標の claim を absolute_claim_ids に"
             "入れること（別の集団やサブグループの絶対値は入れない）。注記「絶対値は、確認した原文の範囲に記載なし」は"
             "機械が付けるので書かない。",
    "R-14-6": "内部情報（ジョブ ID・内部パス）を書かないこと。",
    "S8": "査読の指摘どおり、主張を claim と根拠スニペットの原文に合わせて直すこと。",
    # D-67: strict presentation of numbers (source fidelity over readability). GATE_FIX B-1
    # (D-130): NP-1 is the structure part (blocking), NP-1T the text part (repaired while the
    # budget lasts, a residual after). P2 (D-127): the forms these instructions recommend pass NP-1.
    "NP-1": "数字の参照の形を直すこと: 複数の量が 1 つの値に入った claim は丸ごと参照せず、numeric.value_part.<i> "
            "（値の中の i 番目の数）か numeric.quantities.<i>.value で量ごとに参照してラベルを付ける"
            "（例「RCT {{num:<id>:numeric.value_part.0}}件、参加者合計 {{num:<id>:numeric.value_part.1}}人」）。"
            "換算した値は原文の表記を併記する（例「{{num:<id>:numeric.value}}（原文の表記: "
            "{{num:<id>:numeric.source_expression}}）」）。量ごとのラベルを付けられない値はキーナンバーに使わず、"
            "主張ブロックで量ごとに参照して書く。数値そのものは変えない。",
    "NP-1T": "数字の提示形式を直すこと: 1 文に複数の量（件数・人数・割合・効果量など）を書くときは量ごとにラベルを付ける"
            "（例「154研究、7837人のRCT」→「RCT {{num:<id>:numeric.value_part.0}}件、参加者合計 "
            "{{num:<id>:numeric.value_part.1}}人」）。複数の量が 1 つの値に入った claim は numeric.value_part.<i> "
            "（値の中の i 番目の数）か numeric.quantities.<i>.value で量ごとに参照する。換算した値は原文の表記 "
            "numeric.source_expression を併記する。数値そのものは変えない。",
    "NP-2": "出典にある途中経過の数字（割付・解析対象・完了・脱落・治療中止・解析除外の人数と理由）を省かないこと。"
            "指示の claim を引くブロックを足し、段階のラベル（例「割付 500人、解析対象 450人、脱落 30人〔理由: 有害事象〕」）"
            "つきで書く。総数だけに潰さない。",
    "S8-presentation": "査読が数字の表現の曖昧さを指摘した。数値は変えず、提示形式を直すこと: 量ごとにラベルを付け、"
                       "どの数字が何の量か（件数・人数・割合・効果量、登録・割付・解析対象・完了・脱落のどの段階か、"
                       "ITT／PP など解析集団）を一意に読める形に書き換える。",
}

DEFAULT_TARGET = {
    "MC-5": ("top", "summary"), "MC-7": ("top", "conclusion"), "MC-8": ("top", "caveats"),
    "MC-12": ("top", "summary"), "MC-13": ("top", "glossary"), "MC-14": ("top", "caveats"),
    "D-10": ("top", "key_numbers"), "slots_required": ("top", "summary"),
    "R-14-6": ("top", "summary"), "draft_schema": ("top", "summary"),
}


def blocks_using(body: dict, claim_ids: Iterable[str]) -> list[tuple[str, str, int | None]]:
    wanted = set(claim_ids)
    out: list[tuple[str, str, int | None]] = []
    for page, slot, i, block in DR.iter_blocks(body):
        ids = set(block.get("claim_ids") or []) | set(block.get("absolute_claim_ids") or [])
        for text in DR.block_texts(block):
            ids |= {cid for cid, _p in DR.num_refs(text)}
        if ids & wanted:
            out.append((page, slot, i))
    for item in (body.get("top") or {}).get("glossary") or []:
        if set(item.get("claim_ids") or []) & wanted:
            out.append(("top", "glossary", None))
            break
    return list(dict.fromkeys(out))


def _claims_of_detail(detail: str, ckg: Any, body: dict) -> list[str]:
    """Claim IDs a failure detail is about (directly, or via a snippet / source / source version)."""
    ids = _CLM_RE.findall(detail)
    snps, srcs, svs = set(_SNP_RE.findall(detail)), set(_SRC_RE.findall(detail)), set(_SV_RE.findall(detail))
    if snps or srcs or svs:
        for cid in DR.claim_ids_in(body):
            claim = ckg.get("claim", cid) if ckg is not None else None
            if not claim:
                continue
            for snp_id, snp, sv, src in evidence_chain(claim, ckg):
                if snp_id in snps or (sv and sv["id"] in svs) or (src and src["id"] in srcs) \
                        or (snp and snp.get("source_version_id") in svs):
                    ids.append(cid)
    return list(dict.fromkeys(ids))


def _target(page: str, slot: str, index: int | None) -> dict:
    return {"page": page, "slot": slot, "block_index": index}


def _repair(check_id: str, gate: str | None, target: dict, detail: str, drop: list[str]) -> dict:
    text = INSTRUCTIONS.get(check_id, "該当箇所を直すこと。")
    instruction = f"{text}（{check_id}: {detail}）"
    if drop:
        instruction += " 使わない claim: " + ", ".join(drop)
    return {"check_id": check_id, "gate": gate, "target": target, "instruction": instruction,
            "drop_claim_ids": drop}


def repairs_for_check(failure: dict, body: dict, ckg: Any) -> list[dict]:
    cid, gate = failure["id"], failure.get("gate")
    out = []
    for detail in failure.get("details") or []:
        where = where_of(detail)
        claims = _claims_of_detail(detail, ckg, body)
        # MC-2 "claim value not in the snippet": the claim payload itself is
        # unverifiable and S7 cannot edit claims, so stop using the claim in
        # every block citing it (PL-0 A, D-59).
        payload = cid == "MC-2" and MC2_PAYLOAD in detail
        drop = claims if (cid in DROP_CHECKS or payload) else []
        targets: list[tuple[str, str, int | None]] = []
        if payload and claims:
            targets = blocks_using(body, claims) or ([where] if where else [])
        elif where:
            targets = [where]
        elif cid in ("MC-6", "MC-16") and claims:
            for c in claims:
                claim = ckg.get("claim", c) if ckg is not None else None
                slot = SLOT_FOR_TYPE.get((claim or {}).get("claim_type"), "summary")
                targets.append(("top", slot, None))
        elif claims:
            targets = blocks_using(body, claims)
        if not targets:
            page, slot = DEFAULT_TARGET.get(cid, ("top", "summary"))
            targets = [(page, slot, None)]
        for page, slot, index in dict.fromkeys(targets):
            out.append(_repair(cid, gate, _target(page, slot, index), detail, drop))
    return out


def repairs_for_defect(defect: dict, body: dict) -> list[dict]:
    t = defect.get("target") or {}
    if not t.get("page"):
        targets = blocks_using(body, defect.get("claim_ids") or []) or [("top", "summary", None)]
    else:
        slot = t.get("slot") or ("blocks" if t["page"] != "top" else "summary")
        targets = [(t["page"], slot, t.get("block_index"))]
    detail = f"{defect.get('kind', '')}: {defect.get('description', '')}"
    out = [_repair("S8", defect_gate(defect), _target(*tg), detail, []) for tg in targets]
    if is_presentation_defect(defect):
        # D-67: an ambiguity of how a number is presented is repaired by rewriting the
        # presentation (labelled quantities) before it could ever become a residual.
        for r in out:
            r["instruction"] = INSTRUCTIONS["S8-presentation"] + f"（S8: {detail}）"
    elif is_flow_defect(defect):
        for r in out:
            r["instruction"] = INSTRUCTIONS["NP-2"] + f"（S8: {detail}）"
    return out


def is_flow_defect(defect: dict) -> bool:
    """A number defect about dropped participant-flow numbers (D-67, wording only)."""
    return defect.get("kind") == "number" and         str(defect.get("description") or "").lstrip().startswith("途中経過の省略")


def is_presentation_defect(defect: dict) -> bool:
    """A number defect about the presentation, not the value (D-65 wording, D-67 repair).

    Only chooses the wording of the repair instruction; whether the defect may
    become a residual is decided by the per-claim MC-2 (D-65), never by this.
    """
    if defect.get("kind") != "number":
        return False
    desc = str(defect.get("description") or "").lstrip()
    return desc.startswith("表現の曖昧さ") or desc.startswith("提示の曖昧さ")


def defect_gate(defect: dict) -> str | None:
    return "G2" if defect.get("kind") == "number" else None


def build_repairs(failures: list[dict], defects: list[dict], body: dict, ckg: Any) -> list[dict]:
    out: list[dict] = []
    for f in failures:
        out.extend(repairs_for_check(f, body, ckg))
    for d in defects:
        out.extend(repairs_for_defect(d, body))
    # One instruction list per target keeps S7's replacement unambiguous.
    seen, unique = set(), []
    for r in out:
        key = (r["check_id"], r["target"]["page"], r["target"]["slot"], r["target"]["block_index"], r["instruction"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def block_reason(failures: list[dict], defects: list[dict], *, limit: int = 3) -> str:
    """GATE_BLOCKED reason: gate names and the gist of each failing place."""
    parts = []
    for f in failures:
        label = GATE_NAMES.get(f.get("gate")) if f.get("blocking") == "gate" else "ビルド不能"
        gist = "；".join(f.get("details", [])[:limit])
        more = len(f.get("details", [])) - limit
        parts.append(f"{label or 'ビルド不能'}（{f['id']}）: {gist}" + (f" ほか {more} 件" if more > 0 else ""))
    if defects:
        gist = "；".join(f"{_loc(d)} {d.get('kind', '')}: {d.get('description', '')}" + _number_note(d)
                         for d in defects[:limit])
        parts.append(f"S8 査読の欠陥 {len(defects)} 件: {gist}")
    return "ゲート不合格: " + " / ".join(parts)


def _number_note(defect: dict) -> str:
    """D-65 / D-69: why a number defect still blocks after the repair budget.

    A status in ``NUMBER_RESIDUAL_STATUSES`` does not block, so its reason is
    shown as the judgement, not as a reason to stop.
    """
    check = defect.get("number_check") or {}
    if not check.get("reason"):
        return ""
    label = "数値の判定" if check.get("status") in NUMBER_RESIDUAL_STATUSES else "停止理由"
    return f"（{label}: {check['reason']}）"


def _loc(defect: dict) -> str:
    t = defect.get("target") or {}
    if not t.get("page"):
        return ""
    idx = t.get("block_index")
    return f"{t['page']}/{t.get('slot', '')}" + (f"[{idx}]" if isinstance(idx, int) else "")
