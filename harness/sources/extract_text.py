"""HTML body and page-marked PDF text; never execute fetched content."""
from html.parser import HTMLParser
import io
import re


class _HTMLText(HTMLParser):
    ignored = {"script", "style", "nav", "noscript", "template"}
    blocks = {"p", "div", "section", "article", "main", "header", "footer", "li", "br",
              "h1", "h2", "h3", "h4", "tr", "table", "ul", "ol", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.has_password = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("type", "").lower() == "password":
            self.has_password = True
        if tag in self.ignored:
            self.hidden.append(tag)
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

    def text(self):
        return "\n".join(line.strip() for line in re.sub(r"[ \t\r\f\v]+", " ",
                              "".join(self.parts)).splitlines() if line.strip())


def decode_html(raw, content_type=""):
    match = re.search(r"charset\s*=\s*[\"']?([\w-]+)", content_type, re.I)
    if not match:
        match = re.search(r"charset\s*=\s*[\"']?([\w-]+)", raw[:4096].decode("ascii", "ignore"), re.I)
    encodings = ([match[1]] if match else []) + ["utf-8-sig", "cp932"]
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except (UnicodeError, LookupError):
            pass
    return raw.decode("utf-8", "replace")


def html_to_text(html):
    parser = _HTMLText()
    parser.feed(html)
    return parser.text()


def pdf_to_text(raw):
    return extract_pdf(raw)[0]


_JA_RE = re.compile(r"[぀-ヿ一-鿿]")
_GARBLE_RE = re.compile(r"[ɐ-ϿЀ-ӿ]")


def _pages_pdfminer(raw):
    """pdfminer.six (MIT): correct CID->Unicode for Japanese fonts (D-48)."""
    import logging
    from pdfminer.high_level import extract_text
    from pdfminer.pdfpage import PDFPage
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    count = sum(1 for _ in PDFPage.get_pages(io.BytesIO(raw), check_extractable=False))
    return [extract_text(io.BytesIO(raw), page_numbers=[i]) or "" for i in range(count)]


def _pages_pypdf(raw):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF requires a password")
    return [page.extract_text() or "" for page in reader.pages]


def _garbled(text):
    """Heuristic for a wrong CID mapping: IPA/Greek/Cyrillic noise instead of kana/kanji."""
    noise = len(_GARBLE_RE.findall(text))
    visible = len(re.sub(r"\s", "", text)) or 1
    return noise > 200 and noise / visible > 0.3


def extract_pdf(raw):
    pages, engine = None, ""
    try:
        pages, engine = _pages_pdfminer(raw), "pdfminer"
    except Exception:  # fall back to pypdf (e.g. pdfminer cannot decrypt)
        pages = None
    if pages is None or not any(p.strip() for p in pages):
        pages, engine = _pages_pypdf(raw), "pypdf"
    if not any(page.strip() for page in pages):
        raise ValueError("PDF has no extractable text")
    text = "\n\n".join(f"[[page {i}]]\n{t}" for i, t in enumerate(pages, 1))
    if _garbled(text):
        raise ValueError("PDF text mapping is garbled (unsupported_format)")
    return text, {"page_count": len(pages), "pdf_engine": engine}


def extract(raw, content_type):
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind == "application/pdf" or raw.startswith(b"%PDF"):
        return extract_pdf(raw)
    if kind in {"text/html", "application/xhtml+xml"}:
        html = decode_html(raw, content_type)
        parser = _HTMLText()
        parser.feed(html)
        text = parser.text()
        if re.search(r"purchase access|buy this article|subscription required|有料記事", text, re.I):
            raise PermissionError("paywalled")
        if parser.has_password or re.search(
                r"(?:sign in|log in|login|ログイン|会員登録).{0,35}(?:required|必要|してください)|"
                r"(?:subscribe|purchase).{0,25}(?:access|article)|会員限定|有料会員", text, re.I):
            raise PermissionError("member_only")
        label = re.search(r"(?:\d{4}年\s*\d{1,2}月[^\n]{0,30}(?:改訂|版)|第\s*\d+\s*版)", text)
        return text, {"page_count": None, "version_label": label[0] if label else ""}
    raise ValueError("Unsupported source format")
