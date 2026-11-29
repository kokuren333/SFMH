"""Deterministic markup primitives; geometry alone is rounded to 0.01 units."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from html import escape
import math
import unicodedata

from harness import util


@dataclass
class Figure:
    """Fragments for a renderer-owned ``<figure class=\"fig\">``.

    ``table_html`` always includes a details alternative. For a comparison,
    ``svg`` is empty and ``table_html`` also contains the primary HTML table.

    D-72: ``omitted`` lists the observations left out of the drawing (machine
    readable: claim ID, field, value, reason); their claims stay in the table
    in the source wording. ``drawn`` is False when nothing could be drawn: the
    renderer then shows ``primary_table`` (the same table, not folded) instead
    of a figure without points.
    """

    kind: str
    svg: str
    table_html: str
    claim_ids: list[str]
    omitted: list[dict] = field(default_factory=list)
    drawn: bool = True
    primary_table: str = ""


WIDTH = 280
FONT = 16
LINE = 20


def esc(value: object) -> str:
    return escape(str(value), quote=True)


def coord(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError("Non-finite figure coordinate")
    result = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def number(value: object) -> Decimal:
    """Read a scalar exactly; never silently extract a number from prose."""
    if isinstance(value, bool) or value is None:
        raise ValueError("Expected a finite numeric scalar")
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("Expected a finite numeric scalar") from exc
    if not result.is_finite():
        raise ValueError("Expected a finite numeric scalar")
    return result


def is_number(value: object) -> bool:
    """True when ``number`` reads the value (a finite numeric scalar)."""
    try:
        number(value)
    except ValueError:
        return False
    return True


def omission(claim: dict, field_path: str, reason: str) -> dict:
    """D-72: machine-readable record of an observation left out of a drawing."""
    node: object = claim
    try:
        for part in field_path.split("."):
            node = node[int(part)] if isinstance(node, list) else node[part]
    except (KeyError, IndexError, TypeError, ValueError):
        node = None
    return {"claim_id": claim.get("id"), "field": field_path,
            "value": node if isinstance(node, (str, int, float)) and not isinstance(node, bool) else None,
            "reason": reason}


def number_text(value: object) -> str:
    """Keep claim precision, with compact notation for extreme magnitudes."""
    result = number(value)
    if not result:
        return "0"
    text = str(result)
    if "E" not in text.upper() and "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def attrs(**values: object) -> str:
    return "".join(f' {key.rstrip("_").replace("_", "-")}="{esc(value)}"'
                   for key, value in sorted(values.items()) if value is not None)


def numeric_attrs(claim: dict, field: str) -> dict:
    return {"data_claim_id": claim["id"], "data_field": f"numeric.{field}",
            "data_value": number_text(claim["numeric"][field])}


def wrap(value: str, width: float = 256, max_lines: int | None = None) -> list[str]:
    """Conservative Japanese/Latin wrapping independent of browser fonts."""
    lines, current, used = [], "", 0.0
    for char in str(value):
        size = FONT if unicodedata.east_asian_width(char) in {"W", "F", "A"} else FONT * .65
        if char == "\n" or (current and used + size > width):
            lines.append(current)
            current, used = "", 0.0
        if char != "\n":
            current += char
            used += size
    if current or not lines:
        lines.append(current)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def text(x: float, y: float, value: object, **extra: object) -> str:
    return (f'<text{attrs(x=coord(x), y=coord(y), style="font-size:max(16px, var(--fs-small));"
                        "fill:var(--color-text)", **extra)}>{esc(value)}</text>')


def text_lines(x: float, y: float, lines: list[str], **extra: object) -> str:
    return "".join(text(x, y + i * LINE, line, **extra) for i, line in enumerate(lines))


def svg_document(title: str, height: float, body: str, **extra: object) -> str:
    # 280 user units allow 16px text to stay >=12px even in a 233px frame
    # (360px viewport, scrollbar, site gutters and default figure margins).
    return (f'<svg{attrs(xmlns="http://www.w3.org/2000/svg", width="100%", viewBox=f"0 0 {WIDTH} {coord(height)}",
                         role="img", aria_label=title, class_="fig-svg", **extra)}>'
            f'<title>{esc(title)}</title>{body}</svg>')


def selected(claims: list[dict], kind: str) -> list[dict]:
    """Stable set order and conflict rejection, without mutating caller data."""
    by_id = {}
    for claim in claims:
        if claim.get("claim_type") != kind:
            continue
        identifier = claim["id"]
        if identifier in by_id and util.canonical_json(by_id[identifier]) != util.canonical_json(claim):
            raise ValueError(f"Conflicting figure claim: {identifier}")
        by_id[identifier] = claim
    return [by_id[key] for key in sorted(by_id)]


def table(title: str, headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f'<th scope="col">{esc(h)}</th>' for h in headers)
    body = "".join('<tr>' + "".join(
        f'<{("th" if i == 0 else "td")}{attrs(data_label=headers[i], scope="row" if i == 0 else None, style="height:auto;min-height:var(--layout-tap)")}>{cell}</{("th" if i == 0 else "td")}>'
        for i, cell in enumerate(row)) + '</tr>' for row in rows)
    return (f'<table class="fig-table fig-table--stack"><caption>{esc(title)}</caption>'
            f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>')


def alternative(table_html: str) -> str:
    return ('<details class="fig-alt"><summary class="fig-alt__summary">'
            '代替表（項目と全文）</summary>' + table_html + '</details>')


def numeric_label(claim: dict, field: str, tag: str = "span") -> str:
    return f'<{tag}{attrs(**numeric_attrs(claim, field))}>{esc(number_text(claim["numeric"][field]))}</{tag}>'


def numeric_text(claim: dict, field: str, x: float, y: float) -> tuple[str, int]:
    """Wrap long, exact numeric labels without inserting scalar whitespace."""
    lines = wrap(number_text(claim["numeric"][field]), WIDTH - x - 12)
    if len(lines) == 1:
        return text(x, y, lines[0], **numeric_attrs(claim, field)), LINE
    spans = "".join(f'<tspan{attrs(x=coord(x), y=coord(y + i * LINE))}>{esc(line)}</tspan>'
                    for i, line in enumerate(lines))
    markup = text(x, y, "", **numeric_attrs(claim, field)).replace('</text>', spans + '</text>')
    return markup, LINE * len(lines)
