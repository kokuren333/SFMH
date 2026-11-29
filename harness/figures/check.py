"""MC-11: inspect scalar provenance and visible numeric labels in HTML."""

from __future__ import annotations

from html.parser import HTMLParser

from harness import util
from .svg import number


class _Checker(HTMLParser):
    def __init__(self, claims):
        super().__init__(convert_charrefs=True)
        self.claims = claims
        self.issues = []
        self.stack = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        cid = attrs.get("data-claim-id")
        field, value = attrs.get("data-field"), attrs.get("data-value")
        item = {"tag": tag, "cid": cid, "field": field, "value": value, "text": []}
        if cid is not None and cid not in self.claims:
            self.issues.append(f"Unknown claim: {cid}")
        for key in ("data-from-claim-id", "data-to-claim-id"):
            if key in attrs and attrs[key] not in self.claims:
                self.issues.append(f"Unknown edge claim: {attrs[key]}")
        if field is not None or value is not None:
            if not cid or not field or value is None:
                self.issues.append(f"Incomplete numeric provenance: {cid or '(missing claim)'}")
            elif cid in self.claims:
                claim = self.claims[cid]
                if claim.get("double_extraction", {}).get("status") == "disagree":
                    self.issues.append(f"Disagree claim rendered numerically: {cid}")
                expected = claim
                try:
                    if ".value_part." in field:
                        # D-67: i-th number of a composite text value (no arithmetic).
                        expected = util.numbers_in(str(claim["numeric"]["value"]))[int(field.rsplit(".", 1)[1])]
                    else:
                        for part in field.split("."):
                            expected = expected[int(part)] if isinstance(expected, list) and part.isdecimal() else expected[part]
                    if number(expected) != number(value):
                        self.issues.append(f"Claim value mismatch: {cid} {field}")
                except (IndexError, KeyError, TypeError, ValueError):
                    self.issues.append(f"Invalid numeric reference: {cid} {field}")
        # HTML void elements never get an end tag. SVG shapes are not void.
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append(item)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.stack and self.stack[-1]["tag"] == tag:
            self._finish(self.stack.pop())

    def handle_data(self, data):
        for item in self.stack:
            if item["value"] is not None:
                item["text"].append(data)

    def _finish(self, item):
        if item["value"] is None:
            return
        # Check exact scalar text, rather than a substring that would accept
        # "0.8 999". Shared normalization handles full-width labels;
        # Decimal also handles scientific notation without rounding.
        content = "".join(item["text"]).strip()
        label_tag = item["tag"] in {"text", "tspan", "span", "td", "th", "output"}
        if label_tag or content:
            normalized = util.normalize_for_match(content)
            try:
                matches = number(normalized) == number(item["value"])
            except ValueError:
                matches = False
            if not matches:
                self.issues.append(f"Numeric label mismatch: {item['cid']} {item['field']}")

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                while len(self.stack) > index:
                    self._finish(self.stack.pop())
                break

    def finish(self):
        self.close()
        while self.stack:
            self._finish(self.stack.pop())


def check_figures(html: str, claims_by_id: dict[str, dict]) -> list[str]:
    """Return deterministic, unique MC-11 problems; empty means agreement."""
    parser = _Checker(claims_by_id)
    parser.feed(html)
    parser.finish()
    return list(dict.fromkeys(parser.issues))


# ---------------------------------------------------------------------------
# WP-M2-02: non-numeric mapping of the M2 figures (certainty level, mechanism ends).
# Not part of check_figures / MC-11: numbers of the M2 figures go through check_figures as
# before; this mapping check is offered separately so that the gate rules stay unchanged.
# ---------------------------------------------------------------------------

class _MappingChecker(HTMLParser):
    LABEL_TAGS = {"text", "tspan", "span", "td", "th"}

    def __init__(self, claims):
        super().__init__(convert_charrefs=True)
        self.claims = claims
        self.issues = []
        self.stack = []

    def _claim(self, cid, what):
        if not cid:
            self.issues.append(f"Missing claim on {what}")
            return None
        if cid not in self.claims:
            self.issues.append(f"Unknown claim: {cid}")
            return None
        return self.claims[cid]

    def _roles(self, claim, entity_id):
        return {e.get("role") for e in claim.get("entities", []) or [] if e.get("entity_id") == entity_id}

    def handle_starttag(self, tag, attributes):
        from .common import DOWN_ROLES, UP_ROLES, text_field_label, text_field_value
        a = dict(attributes)
        item = {"tag": tag, "expect": None, "text": [], "cid": a.get("data-claim-id")}
        if "data-text-field" in a or "data-text-value" in a:
            claim = self._claim(a.get("data-claim-id"), "text field")
            field, shown = a.get("data-text-field"), a.get("data-text-value")
            if claim is not None:
                try:
                    actual = text_field_value(claim, field or "")
                except (KeyError, TypeError):
                    self.issues.append(f"Invalid text reference: {item['cid']} {field}")
                else:
                    if shown is None or str(actual) != shown:
                        self.issues.append(f"Claim text mismatch: {item['cid']} {field}")
                    elif tag in self.LABEL_TAGS:
                        item["expect"] = (field, text_field_label(field, actual))
        if "data-from-entity-id" in a or "data-to-entity-id" in a:
            claim = self._claim(a.get("data-claim-id"), "edge")
            if claim is not None:
                if not self._roles(claim, a.get("data-from-entity-id")) & set(UP_ROLES):
                    self.issues.append(f"Edge start not an upstream entity of claim: {item['cid']}")
                if not self._roles(claim, a.get("data-to-entity-id")) & set(DOWN_ROLES):
                    self.issues.append(f"Edge end not a downstream entity of claim: {item['cid']}")
        elif "data-entity-id" in a and a.get("data-claim-id"):
            claim = self._claim(a.get("data-claim-id"), "node")
            if claim is not None:
                roles = self._roles(claim, a["data-entity-id"])
                want = {"from": set(UP_ROLES), "to": set(DOWN_ROLES)}.get(a.get("data-end"))
                if not roles or (want is not None and not roles & want):
                    self.issues.append(f"Node entity not in claim: {item['cid']} {a['data-entity-id']}")
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append(item)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.stack and self.stack[-1]["tag"] == tag:
            self._finish(self.stack.pop())

    def handle_data(self, data):
        for item in self.stack:
            if item["expect"] is not None:
                item["text"].append(data)

    def _finish(self, item):
        if item["expect"] is None:
            return
        field, label = item["expect"]
        if util.normalize_for_match("".join(item["text"]).strip()) != util.normalize_for_match(label):
            self.issues.append(f"Text label mismatch: {item['cid']} {field}")

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                while len(self.stack) > index:
                    self._finish(self.stack.pop())
                break


def check_figure_mapping(html: str, claims_by_id: dict[str, dict]) -> list[str]:
    """Non-numeric claim mapping of the M2 figures; empty means agreement.

    ``data-text-field``/``data-text-value`` must equal the claim field and the visible label;
    an arrow's ``data-from-entity-id`` must be an upstream-role and ``data-to-entity-id`` a
    downstream-role entity of its claim; a box's ``data-entity-id`` must be in its claim.
    """
    parser = _MappingChecker(claims_by_id)
    parser.feed(html)
    parser.close()
    while parser.stack:
        parser._finish(parser.stack.pop())
    return list(dict.fromkeys(parser.issues))
