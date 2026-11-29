"""Build gates for resources, decimal size budgets, and semantic colors."""

import html
import re
from html.parser import HTMLParser

from .models import BuildError

# Data, rather than a theme heuristic: strong red denotes harm or a warning.
WARNING_CLASSES = frozenset({
    "warning", "harm", "harm-box", "contraindication", "severe-harm",
    "harm-insufficient", "gate-warning", "safety-warning", "num--error",
})
# WS-6 (G2 の 10): "caveat-disagree" left the list. The disagreement record is a process record in
# the back matter (.number-record) and must not borrow the warning color.
COLOR_KEYS = ("background", "surface", "text", "primary", "soft_surface", "warning")


def _external(value: str) -> bool:
    value = re.sub(r"[\x00-\x20\x7f]", "", html.unescape(value)).replace("\\", "/")
    return bool(re.match(r"(?i)^(?:https?:|//)", value))


def _resource(value: str, location: str) -> None:
    if _external(value):
        # Do not echo the URL: the source may contain private query parameters.
        raise BuildError(f"external resource in {location}")


def _css_unescape(text: str) -> str:
    def decode(match):
        number = match.group(1)
        return chr(int(number, 16)) if number and 0 < int(number, 16) <= 0x10ffff else (
            "\ufffd" if number else match.group(2))
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})\s?|([^\r\n]))", decode,
                  re.sub(r"\\\r?\n", "", text))


def check_css_resources(text: str, location: str = "CSS") -> None:
    text = _css_unescape(re.sub(r"/\*.*?\*/", "", text, flags=re.S))
    for match in re.finditer(r"(?is)url\(\s*(['\"]?)(.*?)\1\s*\)", text):
        _resource(match.group(2), location)
    for match in re.finditer(r"(?is)@import\s+(['\"])(.*?)\1", text):
        _resource(match.group(2), location)
    # image-set can use bare strings without url(). External font sources use
    # url(), so are covered above as well.
    for match in re.finditer(r"(?is)(?:image-set|src)\([^;{}]*", text):
        for quoted in re.finditer(r"(['\"])(.*?)\1", match.group()):
            _resource(quoted.group(2), location)


def check_js_resources(text: str, location: str = "JS") -> None:
    # Include literal imports, fetch(), Workers and DOM src assignments. Unicode
    # and hex escapes in JS strings must not hide an external origin.
    text = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}", lambda m: chr(int(m[1], 16)), text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})",
                  lambda m: chr(int(m[1] or m[2], 16)), text).replace("\\/", "/")
    for match in re.finditer(r"(['\"`])((?:\\.|(?!\1).)*?)\1", text, re.S):
        _resource(match.group(2), location)


class _ResourceParser(HTMLParser):
    def __init__(self, location: str):
        super().__init__(convert_charrefs=True)
        self.location = location
        self.raw_tag = ""
        self.raw_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base":
            raise BuildError(f"base element overrides relative routing in {self.location}")
        for name, value in attrs.items():
            if not value:
                continue
            if name in {"src", "poster", "data", "background", "xlink:href"} or (
                    name == "href" and tag not in {"a", "area"}):
                _resource(value, self.location)
            if name in {"srcset", "imagesrcset"}:
                # URLs cannot contain unescaped spaces; commas can separate
                # candidates with or without a density descriptor.
                for candidate in re.split(r"[\s,]+", value):
                    _resource(candidate, self.location)
            if name == "style":
                check_css_resources(value, self.location)
                selector = tag + "".join("." + c for c in attrs.get("class", "").split())
                check_warning_colors(selector + "{" + value + "}")
            if name.startswith("on"):
                check_js_resources(value, self.location)
            if name == "srcdoc":
                check_external_resources(value, ".html", self.location)
        if tag in {"style", "script"}:
            self.raw_tag = tag
            self.raw_parts = []

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        if self.raw_tag:
            self.raw_parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.raw_tag:
            text = "".join(self.raw_parts)
            if tag == "style":
                check_css_resources(text, self.location)
                check_warning_colors(text)
            else:
                check_js_resources(text, self.location)
            self.raw_tag = ""


def check_external_resources(text: str, suffix: str = ".html", location: str = "output") -> None:
    if suffix == ".css":
        check_css_resources(text, location)
    elif suffix == ".js":
        check_js_resources(text, location)
    else:
        parser = _ResourceParser(location)
        parser.feed(text)
        parser.close()
        if parser.raw_tag:
            parser.handle_endtag(parser.raw_tag)


def _rgb(color: str) -> tuple[float, float, float]:
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise BuildError("color tokens must be six-digit hexadecimal colors")
    return tuple(int(color[n:n + 2], 16) / 255 for n in (1, 3, 5))


def contrast_ratio(first: str, second: str) -> float:
    def luminance(color):
        channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                    for v in _rgb(color)]
        return sum(v * weight for v, weight in zip(channels, (0.2126, 0.7152, 0.0722)))
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def check_colors(colors: dict) -> dict[str, float]:
    for key in COLOR_KEYS:
        _rgb(colors[key])
    ratios = {}
    for background in ("background", "surface", "soft_surface"):
        name = f"text/{background}"
        ratios[name] = contrast_ratio(colors["text"], colors[background])
        if ratios[name] < colors["min_text_contrast"]:
            raise BuildError(f"insufficient text contrast: {name}")
    ratios["primary/background"] = contrast_ratio(colors["primary"], colors["background"])
    if ratios["primary/background"] < colors["min_ui_contrast"]:
        raise BuildError("insufficient UI contrast: primary/background")
    return ratios


def check_warning_colors(css: str, allowed=WARNING_CLASSES) -> None:
    css = _css_unescape(re.sub(r"/\*.*?\*/", "", css, flags=re.S))
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selector, declarations = match.groups()
        if not re.search(r"var\(\s*--(?:color-)?warning\b", declarations):
            continue
        # Custom property aliases let unrelated selectors borrow red indirectly.
        if re.search(r"--[\w-]+\s*:[^;]*var\(\s*--(?:color-)?warning\b", declarations):
            raise BuildError("warning color aliases are forbidden")
        for item in selector.split(","):
            target = re.split(r"\s+|[>+~]", item.strip())[-1]
            classes = set(re.findall(r"\.([\w-]+)", target))
            if not classes.intersection(allowed) or re.search(r":(?:not|has)\(", target):
                raise BuildError("warning color used outside allowed components")


def check_sizes(files: dict[str, bytes], config: dict, article_tops=()) -> tuple[list[str], list[str], dict[str, int]]:
    """Return warnings, per-article failures, and byte totals. KB=1000 bytes."""
    limits = config["sizes"]
    warnings, errors = [], []
    for path in sorted(article_tops):
        if len(files[path]) > limits["article_top_kb"] * 1000:
            errors.append(f"{path}: article top exceeds {limits['article_top_kb']}KB")
    shards = [len(data) for path, data in files.items()
              if path.startswith("search/") and path.endswith(".json")]
    for path, data in sorted(files.items()):
        if path.startswith("search/") and path.endswith(".json") and len(data) > limits["index_shard_kb"] * 1000:
            warnings.append(f"{path}: search shard exceeds {limits['index_shard_kb']}KB")
    # These are the resources requested by base.html on the home page. Search
    # data and search.js are lazy and belong only to the search page.
    initial = sum(len(files.get(path, b"")) for path in ("index.html", "assets/sfmh.css"))
    total = sum(map(len, files.values()))
    if initial > limits["home_initial_kb"] * 1000:
        warnings.append(f"home initial load exceeds {limits['home_initial_kb']}KB")
    if total > limits["site_mb"] * 1_000_000:
        warnings.append(f"site exceeds {limits['site_mb']}MB")
    return warnings, errors, {"total_bytes": total, "home_initial_bytes": initial,
                              "max_shard_bytes": max(shards, default=0),
                              "file_count": len(files)}
