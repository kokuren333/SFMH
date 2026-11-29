"""Notice texts (R-3-3, R-3-4, R-3-5). Fixed wording lives in config/entry.toml."""

from __future__ import annotations

from harness.reception.replies import fill_reply


def fit(text: str, limit: int, *, url: str | None = None, note: str = "") -> str:
    """Keep within Discord's limit: a shortened head plus the URL (no split sending).

    Lines are kept whole while they fit; the URL line is always kept when given.
    """
    if len(text) <= limit:
        return text
    tail_lines = [line for line in (note, url) if line]
    tail = "\n".join(tail_lines)
    budget = limit - len(tail) - (1 if tail else 0) - 1  # newline + ellipsis
    kept = []
    used = 0
    for line in text.split("\n"):
        if url and line.strip() == url:
            continue
        extra = len(line) + (1 if kept else 0)
        if used + extra > budget:
            room = budget - used - (1 if kept else 0)
            if room > 10:
                cut = line[:room]
                if cut and 0xD800 <= ord(cut[-1]) <= 0xDBFF:
                    cut = cut[:-1]
                kept.append(cut)
            break
        kept.append(line)
        used += extra
    head = "\n".join(kept).rstrip() + "…"
    out = head + ("\n" + tail if tail else "")
    return out[:limit]


def receipt_text(reply: dict, *, type_label: str, job_id: str | None, lane: str | None, unknown: str) -> str:
    """Reception's accepted reply with the slots filled (R-3-3)."""
    return fill_reply(reply, type=type_label, job_id=job_id or unknown, lane=lane or unknown)


def completion_text(cfg, material: dict, job_id: str) -> str:
    unknown = cfg.text("unknown")
    m = material
    lines = [cfg.text("completed_head", title=m.get("title") or unknown)]
    lines.append(m.get("url") or unknown)
    lines.append(f"結論: {m.get('conclusion') or unknown}")
    lines.append(f"確実性: {m.get('certainty') or unknown}")
    type_line = f"型: {m.get('type_name') or unknown}"
    if m.get("provisional"):
        type_line += "（この記事のために仮型を新設しました）"
    lines.append(type_line)

    def count(value):
        return unknown if value is None else f"{value} 件"

    lines.append("留保: 害の情報の不足 {}／二重抽出の不一致 {}／未取得の一次情報 {}".format(
        count(m.get("harm_gaps")), count(m.get("disagreements")), count(m.get("unreached"))))
    lines.append(f"ジョブ: {job_id}")
    return fit("\n".join(lines), cfg.max_message_chars, url=m.get("url"), note=cfg.text("truncated"))


def failure_text(cfg, material: dict, job_id: str) -> str:
    unknown = cfg.text("unknown")
    m = material
    lines = [cfg.text("failed_head", job_id=job_id)]
    where = m.get("stage") or unknown
    if m.get("gates"):
        where += f"（ゲート {'・'.join(m['gates'])}）"
    lines.append(f"止まった段: {where}")
    lines.append(f"理由: {m.get('summary') or unknown}")
    lines.append(f"できること: {cfg.failure_advice.get(m.get('category') or 'other', cfg.failure_advice['other'])}")
    return fit("\n".join(lines), cfg.max_message_chars)


def clarify_entity_text(cfg, options: list) -> str:
    lines = [cfg.text("clarify_entity")]
    lines += [f"{i}. {label}" for i, label in enumerate(options, 1)]
    lines.append(cfg.text("answer_hint_number", n=len(options)))
    return fit("\n".join(lines), cfg.max_message_chars)
