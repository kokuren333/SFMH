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
