"""Deterministic article renderer: draft + CKG -> page fragments (R-2-5, R-12-7).

    render_article(article, draft, ckg_view, config, *, type_def=None) -> RenderedArticle

`draft` is the draft body (or the CKG `draft` record). Every number shown is
read from a claim payload at render time; the draft only holds references.
No clock, no randomness, sorted iteration only.
"""

from __future__ import annotations

import importlib
import logging
import re
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markupsafe import Markup, escape

from harness import util
from harness.site.models import RenderedArticle

from . import disclosure as D
from . import draft as DR
from . import modules as M

RENDERER_VERSION = "write-render/3"
# WS-6: a withheld (disagreeing) number in the text says only that it is not shown and why, in
# reader terms; the record with both extracted values is at the end of the top page.
WITHHELD_TEXT = "数値は資料の読み取りが一致しなかったため載せていません"
RECORD_ANCHOR = "number-record"
TEMPLATE_DIR = util.ROOT / "templates" / "article"
# Patched in tests to exercise the fallback while harness.figures is absent.
FIGURES_MODULE = "harness.figures"
# D-68: claim types whose sentence in the conclusion keeps its own citation.
DECISIVE_TYPES = ("conclusion", "recommendation")
# A number's own citation is placed after its unit: at the first clause boundary within this many
# characters after the number (D-68).
CITE_UNIT_SPAN = 8
_CITE_BOUNDARY = re.compile(r"[、。，,）)」』］\]；;：:！？!?\s]")
# D-72: exceptions of one figure that come from the shape of its claims' values (a value that is
# not a number, a missing or mistyped field). Such a figure is replaced by its fallback table and
# recorded in the render diagnostics; the article, S8 and the gate rules are unaffected.
FIGURE_SHAPE_ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError)
log = logging.getLogger(__name__)
# Read-aloud on the article top only (JOB_ORCH_TTS; harness_contracts/TTS_STATE.md). The module
# (templates/site/static/tts.js, byte-identical to SFSH's) reads these selectors from the host's
# data attributes. Read: the title, the conclusion (its sentences and the facts list: certainty,
# Japan, the minimal caveats) and the chapters' prose and lists, harm caveats included (M-8). The
# key-number boxes repeat the number of the claim sentence above them, so only their caveat lines
# (misreading flag, absolute value or its absence; M-7 の 5, M-8 の 3) are read. Never read
# (besides the module's own nav/figure/table/summary/[hidden] list): citation marks and chapter
# citations, jurisdiction tags, tables and figures. The TOC, cards, glossary, sources, the number
# record and the disclosure panel are outside the roots.
TTS_ROOT = "#main > h1, #conclusion, .synopsis-chapter"
TTS_BLOCKS = ("h1, h2, h3, h4, p, li, .facts:not(.key-numbers) > .fact > dt, "
              ".facts:not(.key-numbers) > .fact > dd, .misread-flag, .key-number__absolute")
TTS_EXCLUDE = ".cite, .section-cites, .claim-tags, .table-frame, .fig, [data-block=figure]"
TTS_ASSETS = "../../assets/"  # the top page is always a/<slug>/index.html


def numeric_table(block: dict) -> bool:
    """A numeric comparison table (D-68): every row shows at least one number reference.
    Only these stay tables on the top page; item->description tables become lists."""
    rows = block.get("rows") or []
    return bool(rows) and all(any(DR.NUM_REF_RE.search(str(cell)) for cell in row) for row in rows)


@lru_cache(maxsize=4)
def _env(template_dir: str) -> Environment:
    return Environment(loader=FileSystemLoader(template_dir),
                       autoescape=select_autoescape(("html", "xml"), default=True),
                       undefined=StrictUndefined, keep_trailing_newline=True,
                       newline_sequence="\n", trim_blocks=True, lstrip_blocks=True)


@lru_cache(maxsize=4)
def _templates_hash(template_dir: str) -> str:
    parts = []
    for path in sorted(Path(template_dir).glob("*.html")):
        parts.append(path.name + "\x1f" + util.sha256_bytes(path.read_bytes()))
    return util.sha256_text("\n".join(parts))


def _table_figure(title: str, table: Markup, claim_ids: list[str]) -> Markup:
    """D-72: a figure shown as its table only (nothing drawable, or the drawing failed). Built
    here rather than in figure.html so that the templates (and every input hash) stay as they are."""
    return (Markup('<figure class="fig fig--table" data-figure-table-only="true" data-claim-ids="{0}">\n'
                   '<figcaption>{1}</figcaption>\n').format(",".join(claim_ids), title)
            + table + Markup("\n</figure>\n"))


def _finite_number(value: Any) -> bool:
    try:
        return Decimal(str(value).strip()).is_finite()
    except (InvalidOperation, ValueError):
        return False


def _num_attr(value: Any) -> str:
    if isinstance(value, list):
        return ",".join(DR.format_number(v) for v in value)
    return DR.format_number(value) if not isinstance(value, str) else value


class _Recorder:
    """Read-through wrapper that remembers which records the render used (input hash)."""

    def __init__(self, ckg: Any):
        self.ckg = ckg
        self.used: dict[tuple[str, str], Any] = {}

    def get(self, record_type: str, rid: str) -> dict | None:
        key = (record_type, rid)
        if key not in self.used:
            self.used[key] = self.ckg.get(record_type, rid) if rid else None
        return self.used[key]

    def iter(self, record_type: str):
        for rec in self.ckg.iter(record_type):
            yield rec

    def track(self, rec: dict) -> dict:
        self.used[(rec["record_type"], rec["id"])] = rec
        return rec


class RenderContext:
    def __init__(self, article: dict, body: dict, ckg: Any, config: dict, type_def: dict | None):
        self.article = article
        self.body = body
        self.ckg = _Recorder(ckg)
        self.config = config
        self.type_def = type_def or {}
        self.env = _env(str(TEMPLATE_DIR))
        self.cite_numbers = {c["source_version_id"]: c["n"] for c in article.get("citations", []) or []}
        self.page_cites: set = set()
        self.page_quotes: dict[int, str] = {}
        # D-68: on the top page citations are gathered per chapter (``defer``) and shown once at
        # its end; key numbers and the decisive conclusion sentences are cited individually.
        self.defer = False
        self.section_numbers: list = []
        self.section_individual: set = set()
        self.tags_seen: set = set()
        self.figures_used = False
        q = (config.get("quality") or {}).get("snippet_quote_max_chars", 200)
        self.quote_max = int(q) if isinstance(q, int) and q > 0 else 200
        self.disagree: list[dict] = []
        self.problems: list[str] = []
        # D-72: machine-readable render diagnostics (figures replaced by a table, points left out).
        self.diagnostics: list[dict] = []
        self.page = ""
        self.in_figure_table = False
        # WS-6 (G2 の 10, core-maker-info-after): the record of disagreeing numbers is a back-matter
        # part of the top page; the text only says the number is not shown and points there.
        self.on_top = False
        self._recorded: set | None = None

    # -- records -----------------------------------------------------------
    def claim(self, cid: str) -> dict | None:
        return self.ckg.get("claim", cid)

    def claims(self, ids) -> list[dict]:
        return [c for c in (self.claim(i) for i in ids) if c]

    def entity_name(self, eid: str) -> str:
        ent = self.ckg.get("entity", eid) or {}
        return ent.get("name_ja") or ent.get("name_en") or ""

    def entity_names(self, claims: list[dict]) -> dict[str, str]:
        out = {}
        for c in claims:
            for e in c.get("entities", []) or []:
                out[e["entity_id"]] = self.entity_name(e["entity_id"])
        return dict(sorted(out.items()))

    def page_claim_ids(self, page: str) -> list[str]:
        ids = [u["claim_id"] for u in self.article.get("claim_usage", []) or [] if u.get("page") == page]
        return list(dict.fromkeys(ids))

    def template(self, name: str):
        return self.env.get_template(name)

    def render(self, name: str, **context) -> Markup:
        return Markup(self.template(name).render(**context))

    # -- citations ---------------------------------------------------------
    def start_page(self, *, defer: bool = False, top: bool = False) -> None:
        self.on_top = top
        self.page_cites = set()
        self.page_quotes = {}
        self.defer = defer
        self.section_numbers = []
        self.section_individual = set()
        self.tags_seen = set()

    def begin_section(self) -> None:
        self.section_numbers = []
        self.section_individual = set()

    def end_section(self, slot: str) -> Markup:
        """The chapter's gathered citations, once, at its end (D-68). Numbers already shown
        individually inside the chapter are not repeated."""
        numbers = sorted(n for n in dict.fromkeys(self.section_numbers)
                         if n != "?" and n not in self.section_individual)
        unknown = "?" in self.section_numbers
        self.section_numbers = []
        self.section_individual = set()
        if not numbers and not unknown:
            return Markup("")
        return (Markup('<p class="section-cites" data-section-cites="{0}">出典 ').format(slot)
                + self._cite_markup(numbers, ["?"] if unknown else []) + Markup("</p>"))

    def _cite_markup(self, known: list, unknown: list) -> Markup:
        links = [Markup('<a href="#ref-{0}" data-cite="{0}">{0}</a>').format(n) for n in known]
        links += [Markup('<span data-cite="?">?</span>') for _ in unknown]
        return Markup('<sup class="cite">[') + Markup(",").join(links) + Markup("]</sup>")

    def cite(self, claim_ids, *, individual: bool = False) -> Markup:
        """Citation marker of the claims' sources. In deferred mode (top page) the numbers go
        to the chapter's list instead, unless ``individual`` (key numbers, decisive sentences)."""
        numbers: list = []
        for cid in claim_ids or []:
            claim = self.claim(cid)
            if not claim:
                self.problems.append(f"unknown claim {cid}")
                continue
            for snp_id in claim.get("evidence", []) or []:
                snp = self.ckg.get("snippet", snp_id)
                if not snp:
                    continue
                sv_id = snp.get("source_version_id")
                n = self.cite_numbers.get(sv_id)
                if n is None:
                    numbers.append("?")
                    continue
                if n not in numbers:
                    numbers.append(n)
                self.page_quotes.setdefault(n, snp.get("text") or "")
        if not numbers:
            return Markup("")
        known = sorted(n for n in numbers if n != "?")
        unknown = [n for n in numbers if n == "?"]
        self.page_cites.update(known)
        if self.defer and not individual:
            self.section_numbers.extend(numbers)
            return Markup("")
        if self.defer:
            self.section_individual.update(known)
        return self._cite_markup(known, unknown)

    # -- numbers -----------------------------------------------------------
    def number(self, cid: str, path: str) -> Markup:
        claim = self.claim(cid)
        if claim is None:
            return Markup('<span class="num num--error" data-claim-id="{0}" data-field="{1}" '
                          'data-error="unknown-claim">?</span>').format(cid, path)
        if D.is_disagree(claim):
            ref = self.withheld_ref(cid)
            return (Markup('<span class="num num--withheld" data-claim-id="{0}" data-field="{1}" '
                           'data-withheld="disagree">（{2}</span>').format(cid, path, WITHHELD_TEXT)
                    + (Markup("。") + ref + Markup("を参照）") if ref else Markup("）")))
        if path == "numeric.ci":
            # Two elements so that figure/number checks see plain payload fields (MC-2, MC-11).
            try:
                DR.resolve_path(claim, path)
            except DR.NumRefError:
                return Markup('<span class="num num--error" data-claim-id="{0}" data-field="{1}" '
                              'data-error="bad-path">?</span>').format(cid, path)
            return self.number(cid, "numeric.ci_low") + Markup("–") + self.number(cid, "numeric.ci_high")
        try:
            value, shown = DR.resolve_path(claim, path)
        except DR.NumRefError:
            return Markup('<span class="num num--error" data-claim-id="{0}" data-field="{1}" '
                          'data-error="bad-path">?</span>').format(cid, path)
        if self.in_figure_table and isinstance(value, str) and not _finite_number(value) \
                and ".value_part." not in path:
            # D-72: inside a figure (MC-11 reads scalars there) a value that is not a number is
            # shown in the source wording without numeric provenance; MC-2 still checks it
            # against the snippets from the claim payload.
            return Markup('<span class="num-text" data-claim-id="{0}">{1}</span>').format(cid, shown)
        return Markup('<span class="num" data-claim-id="{0}" data-field="{1}" data-value="{2}">{3}</span>'
                      ).format(cid, path, _num_attr(value), shown)

    def text(self, text: str, *, cite_numbers: bool = False, cite_only=None, skip=()) -> Markup:
        """Text with number references resolved. With ``cite_numbers`` each claim whose number
        appears is cited right after its last number in the text (D-68: a key number carries
        its own citation); ``cite_only`` limits that to some claims, ``skip`` excludes some."""
        order: list[str] = []

        def repl(cid: str, path: str) -> str:
            order.append(cid)
            return str(self.number(cid, path))

        pieces = DR.substitute(text or "", repl)
        last = {cid: k for k, cid in enumerate(order)}
        out, k = Markup(""), 0
        pending = Markup("")
        for markup, p in pieces:
            if not markup:
                if pending:
                    # The citation goes after the number's unit, at the next clause boundary
                    # ("7837人[2]、" rather than "7837[2]人、"); right after the number if none is near.
                    m = _CITE_BOUNDARY.search(p[:CITE_UNIT_SPAN + 1])
                    cut = m.start() if m else (len(p) if len(p) <= CITE_UNIT_SPAN else 0)
                    out += escape(p[:cut]) + pending + escape(p[cut:])
                    pending = Markup("")
                else:
                    out += escape(p)
                continue
            out += pending + Markup(p)
            pending = Markup("")
            cid = order[k]
            if (cite_numbers and last[cid] == k and cid not in skip
                    and (cite_only is None or cid in cite_only)):
                pending = self.cite([cid], individual=True)
            k += 1
        return out + pending

    def recorded_disagree(self) -> set:
        """Disagreeing claims used on the top page: they are listed in its number record."""
        if self._recorded is None:
            self._recorded = {c["id"] for c in self.claims(DR.claim_ids_in(self.body, "top"))
                              if D.is_disagree(c)}
        return self._recorded

    def withheld_ref(self, cid: str) -> Markup:
        """Short link to the number record (top page: its end; detail pages: the top page's end)."""
        if cid not in self.recorded_disagree():
            return Markup("")
        if self.on_top:
            return Markup('<a class="withheld-ref" href="#{0}">ページ末尾の記録</a>').format(RECORD_ANCHOR)
        return Markup('<a class="withheld-ref" href="../#{0}">記事トップの末尾の記録</a>').format(RECORD_ANCHOR)

    def number_claims(self, text: str) -> list[str]:
        return list(dict.fromkeys(m.group(1) for m in DR.NUM_REF_RE.finditer(text or "")))

    # -- figures -----------------------------------------------------------
    def figure(self, kind: str, claims: list[dict], title: str) -> Markup:
        claims = [c for c in claims if not D.is_disagree(c)]
        fn = None
        try:
            module = importlib.import_module(FIGURES_MODULE)
            fn = getattr(module, kind, None)
        except ImportError:
            fn = None
        claim_ids = [c["id"] for c in claims]
        if fn is not None and claims:
            try:
                fig = self._draw(fn, kind, claims, title)
            except FIGURE_SHAPE_ERRORS as exc:
                # D-72 safety net: never a guessed number; the claims stay in the fallback table.
                self.diagnose("figure_replaced_by_table", kind, title, claim_ids,
                              reason="figure_error", error=f"{type(exc).__name__}: {exc}")
                log.warning("figure %s on %s replaced by its table: %s: %s",
                            kind, self.page, type(exc).__name__, exc)
                return self._fallback(kind, claims, title, table_only=True)
            omitted = list(getattr(fig, "omitted", None) or [])
            if omitted:
                self.diagnose("figure_points_omitted", kind, title, claim_ids, omitted=omitted)
            self.figures_used = True
            if getattr(fig, "drawn", True) is False:
                # D-72: no drawable point -> no figure; the figure's own table, shown open.
                self.diagnose("figure_replaced_by_table", kind, title, claim_ids, reason="no_drawable_point")
                return _table_figure(title, Markup(getattr(fig, "primary_table", "") or fig.table_html),
                                     claim_ids)
            return self.render("figure.html", title=title, svg=Markup(fig.svg),
                               table=Markup(fig.table_html), fallback=False,
                               claim_ids=",".join(claim_ids))
        return self._fallback(kind, claims, title)

    def diagnose(self, kind: str, figure: str, title: str, claim_ids: list[str], **extra) -> None:
        self.diagnostics.append({"kind": kind, "page": self.page, "figure": figure, "title": title,
                                 "claim_ids": list(claim_ids), **extra})

    def _fallback(self, kind: str, claims: list[dict], title: str, *, table_only: bool = False) -> Markup:
        self.in_figure_table = True
        try:
            table = M.fallback_table(kind, claims, self)
        except FIGURE_SHAPE_ERRORS as exc:
            if not table_only:
                raise
            # D-72: the fallback table itself cannot read the claims; their text is listed instead.
            self.diagnose("figure_table_replaced_by_claim_list", kind, title, [c["id"] for c in claims],
                          error=f"{type(exc).__name__}: {exc}")
            table = M._claim_list(claims, self)
        finally:
            self.in_figure_table = False
        if table_only:
            return _table_figure(title, table, [c["id"] for c in claims])
        return self.render("figure.html", title=title, svg=Markup(""), table=table, fallback=True,
                           claim_ids=",".join(c["id"] for c in claims))

    def _draw(self, fn, kind: str, claims: list[dict], title: str):
        if kind == "effect_chart":
            return fn(claims, title=title, entity_names=self.entity_names(claims),
                      text_verified=self.text_value_in_evidence)
        if kind == "criteria_flowchart":
            return fn(claims, title=title)
        if kind == "evidence_timeline":  # WP-M2-02
            names = self.entity_names(claims)
            return fn(claims, title=title, entity_names=names,
                      entity_types={e: (self.ckg.get("entity", e) or {}).get("entity_type", "") for e in names})
        if kind in M.M2_FIGURES:  # WP-M2-02
            return fn(claims, title=title, entity_names=self.entity_names(claims))
        return fn(claims, title=title, source_labels=self.source_labels(claims),
                  entity_names=self.entity_names(claims))

    def text_value_in_evidence(self, claim: dict) -> bool:
        """Every number of a text value occurs in one evidence snippet (D-67: a text value is
        shown in the figure table only then; a converted or unverifiable one stays hidden)."""
        nums = util.numbers_in(str((claim.get("numeric") or {}).get("value") or ""))
        texts = [(self.ckg.get("snippet", sid) or {}).get("text") or "" for sid in claim.get("evidence") or []]
        return bool(nums) and any(all(util.number_in_text(n, t) for n in nums) for t in texts)

    def source_labels(self, claims: list[dict]) -> dict[str, str]:
        out = {}
        for c in claims:
            for sv_id in D.evidence_source_versions(c, self.ckg):
                sv = self.ckg.get("source_version", sv_id)
                if sv:
                    out[sv_id] = D.source_label(sv, self.ckg)
        return dict(sorted(out.items()))

    # -- blocks ------------------------------------------------------------
    def claim_tags(self, claim_ids) -> Markup:
        """Jurisdiction tags, each label only at its first occurrence on the page (D-68); the
        sources list shows every source's jurisdiction."""
        tags = []
        for c in self.claims(claim_ids or []):
            jur = c.get("jurisdiction")
            if jur and jur != "JP":
                label = f"海外（{D.JURISDICTION_LABELS.get(jur, jur)}）"
                ja = (c.get("japan_applicability") or {}).get("value")
                if ja:
                    label += " · " + D.JAPAN_APPLICABILITY[ja]
                if label not in tags and label not in self.tags_seen:
                    tags.append(label)
        self.tags_seen.update(tags)
        if not tags:
            return Markup("")
        return Markup('<span class="claim-tags">') + escape("／".join(tags)) + Markup("</span>")

    def is_decisive(self, block: dict, index: int) -> bool:
        """A decisive sentence of the conclusion (D-68): the first block, or one that states a
        conclusion / recommendation claim. It keeps its own citation."""
        if index == 0:
            return True
        return any(c.get("claim_type") in DECISIVE_TYPES for c in self.claims(block.get("claim_ids") or []))

    def block(self, block: dict, *, slot: str = "", index: int = 0) -> dict:
        kind = block.get("type")
        ids = list(block.get("claim_ids", []) or [])
        ids_attr = " ".join(ids)
        if kind == "prose":
            return {"kind": "prose", "html": self.text(block.get("text", "")), "extra": Markup(""),
                    "claim_ids": ids_attr}
        if kind == "claim":
            text = block.get("text", "")
            extra = Markup("")
            if not self.defer:
                html = self.text(text) + self.cite(ids) + self.claim_tags(ids)
                if slot == "key_numbers":
                    extra = M.key_number_details(block, self)
            elif slot == "conclusion" and self.is_decisive(block, index):
                html = self.text(text) + self.cite(ids, individual=True) + self.claim_tags(ids)
            else:
                detail_ids = set()
                if slot == "key_numbers":
                    detail_ids = {c["id"] for c in self.claims(ids) if c.get("claim_type") == "key_number"}
                html = self.text(text, cite_numbers=True, skip=detail_ids)
                shown = set(self.number_claims(text)) | detail_ids
                html += self.cite([c for c in ids if c not in shown])
                html += self.claim_tags(ids)
                if slot == "key_numbers":
                    extra = M.key_number_details(block, self)
            return {"kind": "claim", "html": html, "extra": extra, "claim_ids": ids_attr}
        if kind == "table":
            columns = [str(c) for c in block.get("columns", []) or []]
            raw = [[str(cell) for cell in row] for row in block.get("rows", []) or []]
            if self.defer and not numeric_table(block):
                return self._table_as_list(block, columns, raw)
            if self.defer:
                rows, shown = [], set()
                for row in raw:
                    last: dict[str, int] = {}
                    for j, cell in enumerate(row):
                        for cid in self.number_claims(cell):
                            last[cid] = j
                    shown.update(last)
                    rows.append([self.text(cell, cite_numbers=True,
                                           cite_only={c for c, j2 in last.items() if j2 == j})
                                 for j, cell in enumerate(row)])
                self.cite([c for c in ids if c not in shown])
                cites = Markup("")
            else:
                rows = [[self.text(cell) for cell in row] for row in raw]
                cites = self.cite(ids)
            return {"kind": "table", "caption": block.get("caption", ""), "columns": columns,
                    "rows": rows, "cites": cites, "claim_ids": ids_attr}
        if kind == "figure":
            claims = self.claims(ids)
            html = self.figure(block.get("figure", ""), claims, block.get("title") or "図")
            return {"kind": "figure", "html": html + self.cite(ids, individual=True),
                    "claim_ids": ids_attr}
        return {"kind": "prose", "html": escape(""), "extra": Markup(""), "claim_ids": ""}

    def _table_as_list(self, block: dict, columns: list[str], raw: list[list[str]]) -> dict:
        """An item->description table of the top page as a list (D-68): the first column is the
        item, the other columns its description (labelled by the column name when there are
        several). Nothing is dropped; numbers keep their own citations."""
        ids = list(block.get("claim_ids", []) or [])
        lead = block.get("caption") or ""
        if not lead and columns:
            lead = columns[0] + ("：" + "・".join(c for c in columns[1:] if c) if len(columns) > 1 else "")
        items, shown = [], set()
        for row in raw:
            for cell in row:
                shown.update(self.number_claims(cell))
            cells = [self.text(cell, cite_numbers=True) for cell in row]
            term = cells[0] if cells else Markup("")
            rest = [(columns[j] if j < len(columns) else "", cells[j]) for j in range(1, len(cells))
                    if row[j].strip()]
            if len(columns) > 2:
                parts = [escape(f"{label}: ") + html if label else html for label, html in rest]
                items.append({"term": term, "desc": Markup(""), "parts": parts})
            else:
                items.append({"term": term, "desc": Markup("、").join(h for _, h in rest), "parts": []})
        self.cite([c for c in ids if c not in shown])
        return {"kind": "list", "lead": lead, "entries": items, "claim_ids": " ".join(ids)}

    def blocks(self, blocks: list, *, slot: str = "") -> list[dict]:
        return [self.block(b, slot=slot, index=i) for i, b in enumerate(blocks or [])]

    # -- references list ---------------------------------------------------
    def references(self) -> list[dict]:
        by_n = {c["n"]: c["source_version_id"] for c in self.article.get("citations", []) or []}
        out = []
        for n in sorted(self.page_cites):
            sv_id = by_n.get(n)
            sv = self.ckg.get("source_version", sv_id) if sv_id else None
            if not sv:
                continue
            src = D.source_of(sv, self.ckg) or {}
            quote = (self.page_quotes.get(n) or "").strip()
            if len(quote) > self.quote_max:
                quote = quote[: self.quote_max - 1] + "…"
            jur = src.get("jurisdiction")
            out.append({
                "n": n, "label": D.source_label(sv, self.ckg), "publisher": src.get("publisher") or "",
                "jurisdiction": jurisdiction_label(jur) if jur else "",
                "link": M.source_link(src), "quote": quote,
                "freshness": D.freshness_label(sv)[1],
            })
        return out


# ---------------------------------------------------------------------------
# Top page
# ---------------------------------------------------------------------------

def jurisdiction_label(jur: str) -> str:
    """「日本」 or 「海外（国際）」 etc., the wording of the claim tags (D-68: sources list)."""
    return "日本" if jur == "JP" else f"海外（{D.JURISDICTION_LABELS.get(jur, jur)}）"


# D-68: the top page reads as chapters after the conclusion. Chapter names may differ by type
# (``[chapters]`` of templates/types/<type>.toml); these are the defaults.
CHAPTER_SLOTS = ("summary", "key_numbers", "japan_box", "caveats")
CHAPTER_DEFAULTS = {"summary": "要点", "key_numbers": "キーナンバー", "japan_box": "日本での扱い",
                    "caveats": "まだ分からないこと・留保"}
CHAPTER_ANCHORS = {"summary": "summary", "key_numbers": "key-numbers", "japan_box": "japan",
                   "caveats": "caveats"}


def chapter_titles(type_def: dict | None) -> dict[str, str]:
    custom = (type_def or {}).get("chapters") or {}
    return {slot: str(custom.get(slot) or CHAPTER_DEFAULTS[slot]).strip() for slot in CHAPTER_SLOTS}


def _slot_present(body: dict, article: dict, slot: str) -> bool:
    top = body.get("top", {})
    if slot == "glossary":
        return bool(top.get("glossary"))
    if slot == "cards":
        return any(p != "top" for p in article.get("pages", []))
    if slot in ("sources", "caveats"):
        return True
    return bool(top.get(slot))


def omitted_slots(article: dict, body: dict, type_def: dict | None) -> list[str]:
    """Optional slots without content, in fixed slot order (D-37)."""
    rules = M.slot_rules(type_def)
    out = []
    for slot in DR.TOP_SLOTS:
        if rules.get(slot) == "required":
            continue
        if not _slot_present(body, article, slot):
            out.append(slot)
    return out


def _number_record(rc: RenderContext, used_top: list[dict]) -> list[dict]:
    """Disagreeing double-extracted numbers of the top page, with both values (D-10). Shown in a
    back-matter part before the disclosure panel, not in the caveats chapter (WS-6, G2 の 10)."""
    items = []
    seen = set()
    for c in used_top:
        if D.is_disagree(c) and c["id"] not in seen:
            seen.add(c["id"])
            items.append({"claim": c,
                          "first": M.value_text(c.get("numeric") or {}),
                          "second": M.value_text((c.get("double_extraction") or {}).get("second_value") or {}),
                          "cites": rc.cite([c["id"]], individual=True)})
    return items


def _caveat_items(rc: RenderContext, used_top: list[dict]) -> list[dict]:
    """Caveats the reader needs: harm information gaps, unreached primary sources, a conclusion
    based on secondary sources. (The disagreeing numbers are in the number record.)"""
    items = []
    unmet = D.harm_unmet(rc.article.get("disclosure") or {})
    if unmet:
        items.append({"kind": "harm", "unmet": [
            {"id": i["id"], "label": D.HARM_ITEMS.get(i["id"], i["id"]), "note": i.get("note", "")}
            for i in unmet]})
    d = (rc.article.get("disclosure") or {}).get("d") or {}
    if int(d.get("unreached") or 0) > 0:
        items.append({"kind": "unreached", "count": int(d["unreached"]),
                      "has_module": "unreached" in rc.article.get("pages", [])})
    if d.get("secondary_conclusion"):
        items.append({"kind": "secondary"})
    return items


def _render_top(rc: RenderContext) -> str:
    rc.start_page(defer=True, top=True)
    rc.page = "index.html"
    body, article = rc.body, rc.article
    top = body.get("top", {})
    used_ids = DR.claim_ids_in(body, "top")
    used_top = rc.claims(used_ids)
    conclusion_ids = []
    for b in top.get("conclusion", []) or []:
        for cid in b.get("claim_ids", []) or []:
            if cid not in conclusion_ids:
                conclusion_ids.append(cid)
    conclusion_claims = [c for c in rc.claims(conclusion_ids) if c.get("claim_type") == "conclusion"]
    if not conclusion_claims:
        conclusion_claims = rc.claims(conclusion_ids)

    # Header: main sources, last revision, freshness (R-7-8, R-11-12).
    main_svs = []
    for c in conclusion_claims:
        for sv_id in D.evidence_source_versions(c, rc.ckg):
            sv = rc.ckg.get("source_version", sv_id)
            if sv and sv not in main_svs:
                main_svs.append(sv)
    if not main_svs:
        for cit in sorted(article.get("citations", []) or [], key=lambda x: x["n"])[:3]:
            sv = rc.ckg.get("source_version", cit["source_version_id"])
            if sv:
                main_svs.append(sv)
    header = {
        "sources": [{"label": D.source_label(sv, rc.ckg), "freshness": D.freshness_label(sv)[1]}
                    for sv in main_svs],
        "updated": D.date_of(article.get("updated_at")) or D.UNKNOWN,
        "freshness": D.worst_freshness(main_svs)[1] if main_svs else "鮮度不明",
    }

    # Conclusion box (first, so that the whole answer is on top).
    caveats = body.get("conclusion_caveats") or {}
    certainty = [{"claim_id": c["id"], "level": (c.get("certainty") or {}).get("level", ""),
                  "text": D.certainty_text(c)} for c in conclusion_claims]
    japan = []
    for c in conclusion_claims:
        if c.get("jurisdiction") == "JP":
            label = "日本の資料に基づく"
        else:
            label = D.JAPAN_APPLICABILITY[(c.get("japan_applicability") or {}).get("value", "unverified")]
        if label not in japan:
            japan.append(label)
    disc = article.get("disclosure") or {}
    rc.begin_section()
    conclusion = {
        "blocks": rc.blocks(top.get("conclusion"), slot="conclusion"),
        "certainty": certainty,
        "japan": "、".join(japan) if japan else D.JAPAN_APPLICABILITY["unverified"],
        "caveats": [(key, label, caveats.get(key)) for key, label in
                    (("population", "対象集団"), ("japan_status", "日本の承認状態"),
                     ("version_year", "基づく版の年"))],
        "secondary": bool((disc.get("d") or {}).get("secondary_conclusion")),
    }
    conclusion["cites"] = rc.end_section("conclusion")

    # Chapters, in the fixed slot order (D-68: chapters, citations once per chapter).
    rules = M.slot_rules(rc.type_def)
    present = {slot: _slot_present(body, article, slot) or rules.get(slot) == "required"
               for slot in DR.TOP_SLOTS}
    titles = chapter_titles(rc.type_def)
    chapters = []
    for slot in CHAPTER_SLOTS:
        if not present.get(slot):
            continue
        rc.begin_section()
        blocks = rc.blocks(top.get(slot), slot=slot)
        items = _caveat_items(rc, used_top) if slot == "caveats" else []
        chapters.append({"slot": slot, "anchor": CHAPTER_ANCHORS[slot], "no": len(chapters) + 1,
                         "title": titles[slot], "blocks": blocks, "caveat_items": items,
                         "cites": rc.end_section(slot)})

    cards = [{"href": f"{M.module_dir(p)}/", "title": M.module_title(p, body), "desc": M.CATALOG.get(p, {}).get("desc", "")}
             for p in article.get("pages", []) if p != "top"]

    # Glossary at the end of the page, as a definition list (D-68).
    rc.begin_section()
    glossary = [{"term": g.get("term", ""), "reading": g.get("reading", ""),
                 "definition": rc.text(g.get("definition", "")), "cites": rc.cite(g.get("claim_ids"))}
                for g in top.get("glossary", []) or []]
    glossary_cites = rc.end_section("glossary")

    # The record of disagreeing numbers: back matter, before the disclosure panel (WS-6).
    rc.begin_section()
    number_record = _number_record(rc, used_top)
    rc.end_section("number_record")

    omitted = omitted_slots(article, body, rc.type_def)
    refs = rc.references()
    panel = disclosure_view(article, omitted)
    return str(rc.render(
        "top.html", title=article.get("title", ""), header=header, conclusion=conclusion,
        glossary=glossary, glossary_cites=glossary_cites, chapters=chapters, cards=cards,
        present=present, slot_titles=DR.SLOT_TITLES, refs=refs, panel=panel,
        number_record=number_record, record_anchor=RECORD_ANCHOR,
        tts={"root": TTS_ROOT, "blocks": TTS_BLOCKS, "exclude": TTS_EXCLUDE, "assets": TTS_ASSETS}))


def disclosure_view(article: dict, omitted: list[str]) -> dict:
    """Display data of the disclosure panel (fixed format, R-7-12)."""
    disc = article.get("disclosure") or {}
    a, b, c, d, e = (disc.get(k) for k in D.DISCLOSURE_KEYS)
    view: dict = {"present": {k: isinstance(disc.get(k), dict) for k in D.DISCLOSURE_KEYS}}
    if isinstance(a, dict):
        name = a.get("type_name") or a.get("type_id") or D.UNKNOWN
        view["a"] = f"{name}（{a.get('type_id', '')}）" + ("・仮の型で処理" if a.get("provisional") else "")
        view["a_note"] = a.get("note") or ""
    if isinstance(b, dict):
        slots = list(b.get("omitted_slots") or [])
        known = {s.get("slot") for s in slots if isinstance(s, dict)}
        for slot in omitted:
            if slot not in known:
                slots.append({"slot": slot, "reason": "任意のスロットで該当する内容がない"})
        order = {s: i for i, s in enumerate(DR.TOP_SLOTS)}
        slots.sort(key=lambda s: order.get(s.get("slot"), 99))
        view["b_modules"] = [{"label": M.MODULE_NAMES.get(r.get("module"), r.get("module")),
                              "reason": r.get("reason", "")} for r in b.get("rejected_modules") or []]
        view["b_slots"] = [{"label": DR.SLOT_TITLES.get(s.get("slot"), s.get("slot")),
                            "reason": s.get("reason", "")} for s in slots]
    if isinstance(c, dict):
        if not c.get("searched"):
            text = "探索していない"
        elif c.get("found") is True:
            text = "探索した（反対の知見あり）"
        elif c.get("found") is False:
            text = "探索した（反対の知見は見つからなかった）"
        else:
            text = "探索した"
        view["c"] = text + (f"。{c['note']}" if c.get("note") else "")
    if isinstance(d, dict):
        view["d"] = {"searches": d.get("searches", 0), "fetches": d.get("fetches", 0),
                     "unreached": d.get("unreached", 0),
                     "secondary": "二次情報に基づく" if d.get("secondary_conclusion") else "一次情報に基づく"}
    if isinstance(e, dict):
        if not e.get("applicable"):
            view["e"] = [{"label": "害の十分性", "status": D.NOT_APPLICABLE, "note": e.get("note", "")}]
        else:
            view["e"] = [{"label": f"{i['id']} {D.HARM_ITEMS.get(i['id'], '')}".strip(),
                          "status": "達成" if i.get("passed") else (D.NOT_APPLICABLE if i.get("passed") is None else "未達"),
                          "note": i.get("note", "")} for i in e.get("items", [])]
    # D-130: S9's residual checks (NP-1T, NP-2) kept with the article; shown only when present.
    view["residuals"] = D.residual_view(disc.get(D.RESIDUALS_KEY))
    view["residuals_title"] = D.RESIDUALS_TITLE
    return view


# ---------------------------------------------------------------------------
# Module pages
# ---------------------------------------------------------------------------

def _render_module(rc: RenderContext, mid: str) -> str:
    rc.start_page()
    rc.page = f"{M.module_dir(mid)}/index.html"
    body = rc.body
    mod = body.get("modules", {}).get(mid) or {}
    blocks = rc.blocks(mod.get("blocks"))
    machine = M.render_machine(mid, rc)
    refs = rc.references()
    siblings = [{"href": f"../{M.module_dir(p)}/", "title": M.module_title(p, body)}
                for p in rc.article.get("pages", []) if p not in ("top", mid)]
    return str(rc.render("module.html", article_title=rc.article.get("title", ""),
                         title=M.module_title(mid, body), module_id=mid, blocks=blocks,
                         machine=machine, refs=refs, siblings=siblings))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _body_of(draft: dict) -> dict:
    if isinstance(draft, dict) and draft.get("record_type") == "draft":
        return draft["body"]
    return draft


def index_entries(article: dict, ckg: Any) -> list[dict]:
    entries: dict[tuple[str, str], None] = {}
    title = article.get("title")
    if title:
        entries[(title, "title")] = None
    for ref in article.get("entities", []) or []:
        if ref.get("role") not in ("subject", "primary"):
            continue
        ent = ckg.get("entity", ref["entity_id"]) or {}
        for name in (ent.get("name_ja"), ent.get("name_en")):
            if name:
                entries.setdefault((name, "entity"), None)
        for alias in ent.get("aliases", []) or []:
            if alias.get("text"):
                entries.setdefault((alias["text"], "alias"), None)
    seen: set = set()
    out = []
    for term, kind in entries:
        if term in seen:
            continue
        seen.add(term)
        out.append({"term": term, "kind": kind})
    return out


def render_article(article: dict, draft: dict, ckg_view: Any, config: dict, *,
                   type_def: dict | None = None, diagnostics: list | None = None) -> RenderedArticle:
    """``diagnostics``: when a list is given, the render diagnostics (D-72: figures replaced by a
    table, points left out of a figure) are appended to it. They do not change the pages."""
    body = _body_of(draft)
    rc = RenderContext(article, body, ckg_view, config, type_def)
    pages = {"index.html": _render_top(rc)}
    for mid in article.get("pages", []):
        if mid == "top":
            continue
        pages[f"{M.module_dir(mid)}/index.html"] = _render_module(rc, mid)
    if diagnostics is not None:
        diagnostics.extend(rc.diagnostics)
    entries = index_entries(article, rc.ckg)
    used = {f"{rt}/{rid}": rec for (rt, rid), rec in sorted(rc.ckg.used.items())}
    input_hash = util.sha256_json({
        "renderer": RENDERER_VERSION, "templates": _templates_hash(str(TEMPLATE_DIR)),
        "figures": rc.figures_used, "article": article, "draft": body, "records": used,
        "type_def": M.slot_rules(type_def),
    })
    return RenderedArticle(
        slug=article["slug"], title=article.get("title", ""), article_type=article.get("article_type", ""),
        pages=dict(sorted(pages.items())), index_entries=entries,
        updated=D.date_of(article.get("updated_at")) or "", input_hash=input_hash)
