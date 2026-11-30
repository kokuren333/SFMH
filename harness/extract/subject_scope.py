"""D-73: claims of a multi-topic source that touch none of the job's subject (S4, no model).

COND1 (job_996ac0bc13590ab2) collected PMDA 医薬品・医療機器等安全性情報 No.236
for its carbamazepine article (SJS/TEN, SLE-like symptoms, porphyria). The same
issue carries articles on a coronary stent (TAXUS), ticlopidine, amiodarone,
cibenzoline and edaravone; S4 extracted 22 claims from it, 19 of them about
those other articles, and one of them broke S8.

The source itself was right to collect (S3's search hit named the
carbamazepine article), so the rule acts on the claims: for a source whose type
is listed as multi-topic (``s4_checks.toml`` [subject_scope]), a claim is kept
only when its text or the names of its extracted entities mention one of the
job's subject terms — the names and aliases of S1's PICO population,
intervention and comparator and of S1's subject entities. The claims dropped are
returned with the reason ``off_subject`` so that S4 records them. Claims of any
other source type are not judged (a label, a paper or a guideline is about one
subject; generic statements such as 「抗てんかん薬の有害事象は…」 stay).

The evidence snippets are not looked at: a snippet of a bundled issue can carry
the issue's table of contents or the neighbouring article's drug name.

COND1_FIX2 D-94 (job_77587ca239bd4578, DOAC vs warfarin): the rule also dropped
the subject's own harms written with the class word — PMDA's 「経口抗凝固薬の
『使用上の注意』の改訂」 (splenic rupture, anticoagulant-related nephropathy) — as
「経口抗凝固薬」 is not a PICO name. Two changes, both from the job's data only
(no per-subject dictionary):

(a) Superordinate terms. A name S4 extracted as an entity of the source's claims
    that is a proper part of a subject term (「経口抗凝固薬」 in
    「直接作用型経口抗凝固薬」, 「てんかん」 in 「焦点てんかん」) is a subject term for
    that source. Japanese compound names put the class word last, so such a part
    is a broader name of the subject, not another subject.
(b) Narrower drop. A claim with no subject term is dropped only when it names
    another agent: an entity of the configured types (drug, procedure) in a
    non-mention role whose name is not a subject term. A claim that names no
    agent at all (「抗凝固薬関連腎症では血尿が…」, the case-series exclusions) stays.
    A claim with no extracted entity at all is judged by its text as before.

COND1_FIX3 D-98 (job_23fe41049c9e0e7c, the same CQ): Japanese guidelines are now
collected, and a guideline carries many topics too. JCS2020/2024 (arrhythmia)
gave claims on ICD, CAST, ablation, rate control; JCS2025 (pulmonary embolism /
pulmonary hypertension) gave DOAC claims for another population (VTE: rivaroxaban
and apixaban 「CCr 30 未満は禁忌」, which is not the AF threshold). They entered
MC-6's required set. For the source types in ``guideline_source_types``, when
the guideline is long (``guideline_min_chunks`` extraction chunks or more: a
whole guideline document, not the one page or chapter S3 took for the subject)
and the subject has agents, the subject is split into its agents (S1's PICO
intervention / comparator and the subject / primary entities of an agent type)
and its context (population, disease, the guideline's own name), and a claim is
judged in this order (``judge_guideline``):

1. Other population. When the guideline's text names the population terms (the
   context without the names of guidelines and bodies, which are printed in
   every page header) less than ``guideline_population_min_per_10k`` times per
   10,000 characters, the guideline is about another population: only claims
   naming a population term can stay.
2. A claim naming an agent of the subject stays. Agents here also include the
   class words of the agent names (their kanji suffixes such as 「抗凝固薬」 of
   「直接経口抗凝固薬」, with the variants 「抗凝固療法」…), the D-94 (a) superordinate
   names, and the agents the same guideline names together with a subject agent
   in one claim (an antidote such as idarucizumab, an interacting drug).
3. A claim naming another agent (drug, procedure; not a mention) is dropped
   (ICD, CAST's flecainide). When every other agent is a class word (「I群薬」,
   「抗血栓療法」: D-94's limit, class names outside the subject name) or the
   claim names the population (ablation for AF, cardioversion for AF), it stays
   only when the evidence is near a subject agent as in 5 (the anticoagulation
   around cardioversion stays, the ablation chapter goes).
4. A claim naming the population (context) stays.
5. Otherwise the claim stays only when a subject agent is written within
   ``guideline_near_chars`` characters of its evidence in the guideline's text
   (CHADS2 in the anticoagulation chapter); the guideline's own section is its
   context, unlike a bundled PMDA issue.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from harness import util

SETTINGS_PATH = Path(__file__).resolve().parent / "s4_checks.toml"
PICO_KEYS = ("population", "intervention", "comparator")
SUBJECT_ROLES = ("subject", "primary")


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    with Path(path).open("rb") as fh:
        return tomllib.load(fh)


def settings(path: Path | str | None = None) -> dict:
    return dict(_load(str(path or SETTINGS_PATH)).get("subject_scope", {}))


def _names_of(entity: dict | None) -> list[str]:
    if not isinstance(entity, dict):
        return []
    out = [entity.get(k) for k in ("name_ja", "name_en", "name")]
    out += [a.get("text") if isinstance(a, dict) else a for a in entity.get("aliases") or []]
    return [str(n) for n in out if n and str(n).strip()]


def subject_entities(s1: dict) -> list[dict]:
    """S1's PICO P/I/C and its subject entities (the job's subject)."""
    out = []
    pico = s1.get("pico") or {}
    for key in PICO_KEYS:
        e = pico.get(key)
        if isinstance(e, dict):
            out.append(e)
    for e in s1.get("entities") or []:
        if isinstance(e, dict) and (e.get("role") in SUBJECT_ROLES or e.get("entity_id") == s1.get("subject_entity_id")):
            out.append(e)
    return out


class SubjectTerms:
    """Normalised subject terms; ASCII terms match on word boundaries (「LEV」 not in 「LEVEL」)."""

    def __init__(self, names: Iterable[str], *, min_chars: int = 2):
        self.cjk: set[str] = set()
        self.ascii: set[str] = set()
        for n in names:
            raw = unicodedata.normalize("NFKC", str(n)).strip()
            if raw.isascii():
                t = re.sub(r"\s+", " ", raw.casefold())
                if len(t) >= min_chars:
                    self.ascii.add(t)
            else:
                t = util.normalize_for_search(raw)
                if len(t) >= min_chars:
                    self.cjk.add(t)
        self.min_chars = min_chars
        self._ascii_re = None
        if self.ascii:
            alt = "|".join(re.escape(t) for t in sorted(self.ascii, key=len, reverse=True))
            self._ascii_re = re.compile(r"(?<![a-z0-9])(?:" + alt + r")(?![a-z0-9])")

    @staticmethod
    def normalise(name: str, *, min_chars: int = 2) -> str | None:
        """``name`` normalised as a term (None: empty or shorter than ``min_chars``)."""
        raw = unicodedata.normalize("NFKC", str(name or "")).strip()
        t = re.sub(r"\s+", " ", raw.casefold()) if raw.isascii() else util.normalize_for_search(raw)
        return t if len(t) >= min_chars else None

    def has(self, name: str) -> bool:
        """True when ``name`` is one of the terms (after normalisation)."""
        t = self.normalise(name, min_chars=self.min_chars)
        return t is not None and (t in self.cjk or t in self.ascii)

    def extended(self, names: Iterable[str]) -> "SubjectTerms":
        """These terms plus ``names`` (the normalisation is idempotent, so terms are re-read as names)."""
        names = list(names)
        if not names:
            return self
        return SubjectTerms(sorted(self.cjk | self.ascii) + names, min_chars=self.min_chars)

    def part_of_term(self, name: str, *, min_chars: int) -> str | None:
        """The normalised ``name`` when it is a proper part of a subject term (a broader name, D-94)."""
        raw = unicodedata.normalize("NFKC", str(name or "")).strip()
        if not raw:
            return None
        if raw.isascii():
            n = re.sub(r"\s+", " ", raw.casefold())
            if len(n) < min_chars:
                return None
            pat = re.compile(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])")
            return n if any(t != n and pat.search(t) for t in self.ascii) else None
        n = util.normalize_for_search(raw)
        if len(n) < min_chars:
            return None
        return n if any(t != n and n in t for t in self.cjk) else None

    def __bool__(self) -> bool:
        return bool(self.cjk or self.ascii)

    def matches(self, text: str) -> str | None:
        """The first subject term found in ``text`` (None: no subject term)."""
        if not text:
            return None
        if self.cjk:
            norm = util.normalize_for_search(text)
            for t in sorted(self.cjk, key=len, reverse=True):
                if t in norm:
                    return t
        if self._ascii_re is not None:
            low = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold())
            m = self._ascii_re.search(low)
            if m:
                return m.group(0)
        return None

    def sorted_terms(self) -> list[str]:
        return sorted(self.cjk | self.ascii)

    def count(self, text: str) -> int:
        """Occurrences of the terms in ``text`` (longest first, without overlaps)."""
        if not text:
            return 0
        n = 0
        if self.cjk:
            norm = util.normalize_for_search(text)
            alt = "|".join(re.escape(t) for t in sorted(self.cjk, key=len, reverse=True))
            n += len(re.findall(alt, norm))
        if self._ascii_re is not None:
            low = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold())
            n += len(self._ascii_re.findall(low))
        return n


def build_terms(s1: dict, view: Any = None, *, min_chars: int | None = None) -> SubjectTerms:
    """Subject terms from S1 (names given there) and the CKG entity records (names, aliases)."""
    cfg = settings()
    min_chars = int(cfg.get("min_term_chars", 2) if min_chars is None else min_chars)
    names: list[str] = []
    for e in subject_entities(s1):
        names += _names_of(e)
        eid = e.get("entity_id")
        if view is not None and eid:
            try:
                names += _names_of(view.get("entity", eid))
            except Exception:      # an unknown id is not a subject term
                pass
    return SubjectTerms(names, min_chars=min_chars)


def claim_mention(claim: dict, terms: SubjectTerms) -> str | None:
    """The subject term a raw extracted claim mentions (text or entity names), or None."""
    hit = terms.matches(claim.get("text") or "")
    if hit:
        return hit
    for ent in claim.get("entities") or []:
        for name in _names_of(ent):
            hit = terms.matches(name)
            if hit:
                return hit
    return None


def superordinate_terms(claims: Iterable[dict], terms: SubjectTerms, cfg: dict) -> list[str]:
    """(a) Entity names of these raw claims that are a proper part of a subject term (sorted)."""
    min_chars = int(cfg.get("superordinate_min_chars", 4))
    found: set[str] = set()
    for cand in claims:
        for ent in (cand.get("claim") or {}).get("entities") or []:
            for name in _names_of(ent):
                part = terms.part_of_term(name, min_chars=min_chars)
                if part:
                    found.add(part)
    return sorted(found)


def other_agents(claim: dict, terms: SubjectTerms, cfg: dict) -> list[str]:
    """(b) Names of the agents (drug, procedure…) a raw claim is about that are not subject terms."""
    kinds = set(cfg.get("other_agent_entity_types") or ["drug", "procedure"])
    ignore = set(cfg.get("other_agent_ignore_roles") or ["mention"])
    out = []
    for ent in claim.get("entities") or []:
        if ent.get("entity_type") not in kinds or ent.get("role") in ignore:
            continue
        names = _names_of(ent)
        if names and not any(terms.matches(n) for n in names):
            out.append(names[0])
    return out


def judge(claim: dict, terms: SubjectTerms, cfg: dict) -> tuple[bool, list[str]]:
    """(keep, other agents named). Dropped: no subject term, and another agent named
    (or, for a claim without any extracted entity, no subject term in its text)."""
    if claim_mention(claim, terms):
        return True, []
    if not claim.get("entities"):
        return False, []
    others = other_agents(claim, terms, cfg)
    return (not others), others


def filter_extract(extract: dict, source: dict | None, terms: SubjectTerms,
                   cfg: dict | None = None, *, scope: "SubjectScope | None" = None,
                   text: str | None = None, profile: dict | None = None) -> tuple[dict, list[dict], dict]:
    """(extract without off-subject claims, dropped claim records, tally) for one source version.

    Only sources whose type is multi-topic are judged; with no subject terms
    (S1 gave none) nothing is dropped. The tally lists the superordinate terms
    added for this source and how many claims stayed only because they name
    no other agent.

    D-98: a source whose type is in ``guideline_source_types`` is judged by
    ``judge_guideline`` when ``scope`` (``build_scope``) is given, the subject
    has agents and the extraction has ``guideline_min_chunks`` chunks
    (``guideline_applies``); ``text`` is the source's cached text (population
    density, the evidence's neighbourhood). ``profile`` overrides the density
    (replay tests).

    D-119 (b): in a term job, a long source that is not multi-topic is judged
    by ``judge_term`` when its text names the subject rarely (``term_applies``,
    ``term_profile``; ``profile`` overrides the density here too).
    """
    cfg = settings() if cfg is None else cfg
    stype = (source or {}).get("source_type")
    claims = list(extract.get("claims") or [])
    if claims and guideline_applies(source, int(extract.get("chunks") or 0), scope, cfg):
        return _filter_guideline(extract, stype, claims, scope, cfg, text, profile)
    if claims and stype not in set(cfg.get("multi_topic_source_types") or []) \
            and term_applies(source, int(extract.get("chunks") or 0), scope, cfg):
        return _filter_term(extract, stype, claims, scope, cfg, text, profile)
    tally = {"judged": 0, "kept": 0, "dropped": 0}
    if stype not in set(cfg.get("multi_topic_source_types") or []) or not terms or not claims:
        return extract, [], dict(tally, applied=False, source_type=stype)
    broader = superordinate_terms(claims, terms, cfg)
    scope = terms.extended(broader)
    kept, dropped, no_agent = [], [], 0
    for cand in claims:
        raw = cand.get("claim") or {}
        tally["judged"] += 1
        keep, others = judge(raw, scope, cfg)
        if keep:
            kept.append(cand)
            tally["kept"] += 1
            no_agent += 0 if claim_mention(raw, scope) else 1
        else:
            dropped.append({"reason": "off_subject", "claim_id": cand.get("id"),
                            "claim_type": raw.get("claim_type"), "text": (raw.get("text") or "")[:120],
                            "chunk": cand.get("chunk"), "other_agents": others})
            tally["dropped"] += 1
    extra = {"superordinate_terms": broader, "kept_no_other_agent": no_agent}
    if not dropped:
        return extract, [], dict(tally, applied=True, source_type=stype, **extra)
    # A new dict (the memoised phase-A data is never mutated); S4 reports the drops
    # through the extract's own discard fields, like every other discard.
    discarded = dict(extract.get("discarded") or {})
    discarded["off_subject"] = discarded.get("off_subject", 0) + len(dropped)
    out = dict(extract, claims=kept, discarded=discarded,
               discards=list(extract.get("discards") or []) + dropped)
    return out, dropped, dict(tally, applied=True, source_type=stype, **extra)


# ---------------------------------------------------------------------------
# D-98 (COND1_FIX3): multi-topic guidelines
# ---------------------------------------------------------------------------

_KANJI_ONLY_RE = re.compile(r"[㐀-䶿一-鿿々]+")


class SubjectScope:
    """The job's subject terms, split for guidelines (D-98).

    ``all``: every subject term (``build_terms``, used by D-73/D-94 as before);
    ``agent``: the names of the subject's agents (S1's PICO intervention and
    comparator, and the subject / primary entities of an agent type);
    ``context``: the other subject terms (PICO population, disease, the
    guideline's own name); ``population``: the context without the names of
    documents and bodies (``guideline_document_entity_types``: a guideline's
    name is printed in every page header of it, and says nothing of the
    population). A name of both kinds counts as an agent.

    D-119 (b): ``job_type`` is S1's type; for a term job (``term_job_types``)
    ``term`` is ``all`` plus the names the job's own extraction gives the
    subject (``with_term_terms``), used by the term rule (``judge_term``).
    """

    def __init__(self, all_terms: SubjectTerms, agent: SubjectTerms, context: SubjectTerms,
                 population: SubjectTerms | None = None, *, job_type: str | None = None):
        self.all = all_terms
        self.agent = agent
        self.context = context
        self.population = context if population is None else population
        self.job_type = job_type
        self.subject_types: list[str] = []      # entity types of S1's subject (D-119 (b) synonyms)
        self.term: SubjectTerms | None = None
        self.term_synonyms: list[str] = []

    def record(self) -> dict:
        out = {"agent_terms": self.agent.sorted_terms(), "context_terms": self.context.sorted_terms(),
               "population_terms": self.population.sorted_terms()}
        if self.term is not None:
            out["term_terms"] = self.term.sorted_terms()
            out["term_synonyms"] = list(self.term_synonyms)
        return out


def build_scope(s1: dict, view: Any = None, *, cfg: dict | None = None) -> SubjectScope:
    cfg = settings() if cfg is None else cfg
    min_chars = int(cfg.get("min_term_chars", 2))
    kinds = set(cfg.get("guideline_agent_entity_types") or ["drug", "procedure", "device"])
    documents = set(cfg.get("guideline_document_entity_types") or ["guideline", "organization"])
    pico = s1.get("pico") or {}
    agent_ids = {id(pico.get(k)) for k in ("intervention", "comparator") if isinstance(pico.get(k), dict)}
    agent_names: list[str] = []
    context_names: list[str] = []
    document_names: list[str] = []
    subject_types: set[str] = set()
    for e in subject_entities(s1):
        names = _names_of(e)
        rec = None
        eid = e.get("entity_id")
        if view is not None and eid:
            try:
                rec = view.get("entity", eid)
            except Exception:      # an unknown id is not a subject term
                rec = None
            names += _names_of(rec)
        etype = e.get("entity_type") or (rec or {}).get("entity_type")
        if etype:
            subject_types.add(etype)
        if id(e) in agent_ids or etype in kinds:
            agent_names += names
        else:
            context_names += names
            if etype in documents:
                document_names += names
    agent = SubjectTerms(agent_names, min_chars=min_chars)
    agent_set = set(agent.sorted_terms())
    context_list = [t for t in SubjectTerms(context_names, min_chars=min_chars).sorted_terms() if t not in agent_set]
    document_set = set(SubjectTerms(document_names, min_chars=min_chars).sorted_terms())
    context = SubjectTerms(context_list, min_chars=min_chars)
    population = SubjectTerms([t for t in context_list if t not in document_set], min_chars=min_chars)
    scope = SubjectScope(build_terms(s1, view, min_chars=min_chars), agent, context, population,
                         job_type=s1.get("type"))
    scope.subject_types = sorted(subject_types)
    return scope


def class_terms(agent: SubjectTerms, cfg: dict) -> list[str]:
    """The class words of the agent names: kanji suffixes and their variants (sorted).

    A Japanese compound drug name puts its class last (「直接経口抗凝固薬」 →
    「経口抗凝固薬」「抗凝固薬」), as in D-94 (a); here the suffixes come from the
    subject's own names, so a guideline's 「抗凝固薬は…」 is the subject even when
    no entity of that name was extracted. A class word ending in a configured
    suffix also stands for its variants (「抗凝固薬」 → 「抗凝固療法」).
    Only suffixes written in kanji alone are cut (katakana drug names and
    product names such as 「…錠「バイエル」」 are not compounds of a class word).
    """
    min_chars = int(cfg.get("superordinate_min_chars", 4))
    variants = cfg.get("class_word_variants") or {}
    found: set[str] = set()
    for t in agent.cjk:
        for i in range(1, len(t)):
            part = t[i:]
            if len(part) >= min_chars and _KANJI_ONLY_RE.fullmatch(part):
                found.add(part)
    out = set(found)
    for t in found | {t for t in agent.cjk if _KANJI_ONLY_RE.fullmatch(t)}:
        for suffix, alts in variants.items():
            suffix = util.normalize_for_search(suffix)
            if suffix and t.endswith(suffix):
                out |= {t[: -len(suffix)] + util.normalize_for_search(a) for a in alts}
    return sorted(n for n in out if len(n) >= min_chars and n not in agent.cjk)


def is_class_word(name: str, cfg: dict) -> bool:
    n = util.normalize_for_search(name or "")
    return any(n.endswith(util.normalize_for_search(s)) for s in cfg.get("class_word_suffixes") or [])


def population_profile(text: str | None, scope: SubjectScope, cfg: dict) -> dict:
    """How often the guideline's text names the subject's population (``scope.population``)."""
    threshold = float(cfg.get("guideline_population_min_per_10k", 2.0))
    if not scope.population or not text:
        return {"population_hits": None, "chars": len(text or ""), "per_10k": None,
                "population_on": True, "threshold_per_10k": threshold}
    hits = scope.population.count(text)
    per = hits * 10000 / max(1, len(text))
    return {"population_hits": hits, "chars": len(text), "per_10k": round(per, 2),
            "population_on": per >= threshold, "threshold_per_10k": threshold}


def agent_entities(claim: dict, terms: SubjectTerms, cfg: dict) -> bool:
    """True when a non-mention entity of an agent type of the claim is a subject agent."""
    kinds = set(cfg.get("other_agent_entity_types") or ["drug", "procedure"])
    ignore = set(cfg.get("other_agent_ignore_roles") or ["mention"])
    return any(ent.get("entity_type") in kinds and ent.get("role") not in ignore
               and any(terms.matches(n) for n in _names_of(ent))
               for ent in claim.get("entities") or [])


def adjacent_agents(claims: Iterable[dict], agent: SubjectTerms, cfg: dict) -> list[str]:
    """Agents a guideline names together with a subject agent in one claim (both not mentions).

    The antidote of a subject drug (idarucizumab with dabigatran), its comparator in
    a trial, an interacting drug: the source itself ties them to the subject.
    """
    kinds = set(cfg.get("other_agent_entity_types") or ["drug", "procedure"])
    ignore = set(cfg.get("other_agent_ignore_roles") or ["mention"])
    found: set[str] = set()
    for cand in claims:
        raw = cand.get("claim") or {}
        if not agent_entities(raw, agent, cfg):
            continue
        for ent in raw.get("entities") or []:
            if ent.get("entity_type") in kinds and ent.get("role") not in ignore:
                names = _names_of(ent)
                if names and not any(agent.matches(n) for n in names):
                    found.update(names)
    return sorted(found)


def evidence_span(snippet: str, text: str) -> tuple[int, int] | None:
    """Original offsets of ``snippet`` in ``text`` (``locate.find_span``; its index is built once per text, D-121)."""
    from harness.extract.locate import find_span
    if not snippet:
        return None
    return find_span(snippet, text)


def near_subject(cand: dict, text: str | None, terms: SubjectTerms, chars: int) -> str | None:
    """A subject agent written within ``chars`` characters of the claim's evidence in ``text``."""
    if not text or chars <= 0:
        return None
    for s in cand.get("snippets") or (cand.get("claim") or {}).get("snippets") or []:
        span = evidence_span(s.get("text") or "", text)
        if span is None:
            continue
        hit = terms.matches(text[max(0, span[0] - chars): span[1] + chars])
        if hit:
            return hit
    return None


def guideline_applies(source: dict | None, n_chunks: int, scope: "SubjectScope | None", cfg: dict) -> bool:
    """D-98 judges a guideline of the configured types that is long (at least
    ``guideline_min_chunks`` extraction chunks) when the subject has agents.

    A short guideline page that S3 took for the subject (one CQ, one chapter) is
    about it; the many topics come with a whole guideline document.
    """
    return ((source or {}).get("source_type") in set(cfg.get("guideline_source_types") or [])
            and n_chunks >= int(cfg.get("guideline_min_chunks", 4))
            and scope is not None and bool(scope.agent))


def judge_guideline(cand: dict, *, agent: SubjectTerms, context: SubjectTerms, every: SubjectTerms,
                    population_on: bool, text: str | None, cfg: dict,
                    population: SubjectTerms | None = None) -> tuple[bool, str, list[str]]:
    """(keep, rule, other agents) for one raw claim of a guideline (D-98, order in the module doc)."""
    raw = cand.get("claim") or {}
    population = context if population is None else population
    if not population_on and not (population and claim_mention(raw, population)):
        return False, "other_population", []
    on_context = claim_mention(raw, context) if context else None
    if claim_mention(raw, agent):
        return True, "agent", []
    near_chars = int(cfg.get("guideline_near_chars", 1500))
    others = other_agents(raw, every, cfg)
    if others:
        # Another agent named. Judged by the evidence's neighbourhood instead when the other
        # agents are class words only, or the claim names the population (the subject's own
        # section: anticoagulation around cardioversion); dropped otherwise.
        if all(is_class_word(o, cfg) for o in others):
            if near_subject(cand, text, agent, near_chars):
                return True, "near_subject_class", []
        elif population and claim_mention(raw, population):
            if near_subject(cand, text, agent, near_chars):
                return True, "near_subject_population", []
        return False, "other_agent", others
    if on_context:
        return True, "context", []
    if near_subject(cand, text, agent, near_chars):
        return True, "near_subject", []
    return False, "no_subject_term", []


def guideline_terms(claims: list[dict], scope: SubjectScope, cfg: dict) -> dict:
    """The agent terms of one guideline (subject agents, D-94 (a), class words, adjacent agents)."""
    broader = superordinate_terms(claims, scope.agent, cfg)
    classes = class_terms(scope.agent, cfg)
    agent = scope.agent.extended(broader + classes)
    adjacent = adjacent_agents(claims, agent, cfg)
    agent = agent.extended(adjacent)
    return {"agent": agent, "every": scope.all.extended(agent.sorted_terms()),
            "superordinate_terms": broader, "class_terms": classes, "adjacent_agents": adjacent}


def _filter_guideline(extract: dict, stype: str, claims: list[dict], scope: SubjectScope, cfg: dict,
                      text: str | None, profile: dict | None) -> tuple[dict, list[dict], dict]:
    profile = dict(profile) if profile is not None else population_profile(text, scope, cfg)
    gt = guideline_terms(claims, scope, cfg)
    rules: dict[str, int] = {}
    kept, dropped = [], []
    for cand in claims:
        raw = cand.get("claim") or {}
        keep, rule, others = judge_guideline(cand, agent=gt["agent"], context=scope.context, every=gt["every"],
                                             population_on=bool(profile.get("population_on", True)),
                                             text=text, cfg=cfg, population=scope.population)
        rules[rule] = rules.get(rule, 0) + 1
        if keep:
            kept.append(cand)
        else:
            dropped.append({"reason": "off_subject", "rule": rule, "claim_id": cand.get("id"),
                            "claim_type": raw.get("claim_type"), "text": (raw.get("text") or "")[:120],
                            "chunk": cand.get("chunk"), "other_agents": others})
    tally = {"judged": len(claims), "kept": len(kept), "dropped": len(dropped), "applied": True,
             "source_type": stype, "rule": "guideline", "rules": dict(sorted(rules.items())),
             "population": profile, "superordinate_terms": gt["superordinate_terms"],
             "adjacent_agents": gt["adjacent_agents"], "class_terms": gt["class_terms"]}
    if not dropped:
        return extract, [], tally
    discarded = dict(extract.get("discarded") or {})
    discarded["off_subject"] = discarded.get("off_subject", 0) + len(dropped)
    out = dict(extract, claims=kept, discarded=discarded,
               discards=list(extract.get("discards") or []) + dropped)
    return out, dropped, tally


# ---------------------------------------------------------------------------
# D-119 (b) (SCALE_CONTENT): long documents of a term job that are about something else
# ---------------------------------------------------------------------------
#
# job_f48a6127d461dbca (GCS, S1 type ``term``) took MHLW's 労災 report
# 「（資料）グラスゴー昏睡尺度」 (source type ``other``, 8 extraction chunks,
# 144,792 characters): GCS is its table 4-5, the rest is the certification of
# cerebrovascular / cardiac disease as work-related (overtime of 100 / 80 / 45
# hours, hypertension and diabetes risks, epidemiology). 31 of its 48 claims are
# about that; D-73 judges only multi-topic source types and D-98 only guidelines
# of a subject with agents, so nothing judged them. A term (a scale, a score, an
# abbreviation) has no agents; its subject is the term itself. The rule:
#
# * applies to a job whose S1 type is in ``term_job_types``, to a source of at
#   least ``term_min_chunks`` extraction chunks (a whole document; a page, an FAQ
#   or an aid sheet that S3 took for the term is about it) that is not
#   multi-topic (D-73 judges those) and whose text names the subject less than
#   ``term_subject_min_per_10k`` times per 10,000 characters (the MHLW report
#   0.48; GCS's NICE guideline 8.8, the GCS FAQ 20);
# * keeps a claim that names a subject term (text or entity names) or whose
#   evidence is within ``term_near_chars`` characters of a subject term in the
#   source's text (the document's own section on the term); drops the others as
#   ``off_subject`` (rule ``no_subject_term``).
#
# The subject terms of a term job are S1's names and the CKG's aliases
# (``build_terms``) plus the names the job's own extraction gives the subject:
# an extracted entity of the subject's entity type that has a subject term among
# its names brings its other names, except names the extraction also gives an
# entity of another type (to a fixed point, at most ``term_synonym_rounds``
# rounds, over every source of the job). A previous subject filter was checked against one S1
# output only and lost on-subject claims when S1 named the subject otherwise
# (D-98); with the synonyms the density and the mentions do not depend on which
# of 「GCS」「グラスゴー・コーマ・スケール」「Glasgow Coma Scale」 S1 wrote.
# The synonyms come from every source, so S4 computes them once after all
# first extractions (phase A1) and uses the same terms before the double
# extraction and in phase B.


def term_synonyms(terms: SubjectTerms, extracts: Iterable[dict], cfg: dict,
                  subject_types: Iterable[str] | None = None) -> list[str]:
    """Names of extracted entities that share a name with a subject term (sorted; not terms already).

    Rounds: an entity with a subject term among its names brings its other names;
    the next round looks again with those (``term_synonym_rounds`` at most). Each
    round reads the terms of the round before, so the order of the extracts does
    not matter.

    With ``subject_types`` (the entity types of S1's subject), only an entity of
    one of those types links, and a name the extraction also gives an entity of
    another type is not taken: the extraction wrote 「Parkinson's disease」「PD」
    as aliases of UPDRS (job_90dfba9a6e3ffe62), and 「MS・NMOSD・MOGAD」 as one
    disease with the alias 「MS」 (job_a9a9f935f19a4943); those names are the
    disease's, not the term's.
    """
    rounds = int(cfg.get("term_synonym_rounds", 3))
    min_chars = terms.min_chars
    kinds = set(subject_types or [])
    groups: list[tuple[set[str], list[str], str | None]] = []
    other_names: set[str] = set()
    for ex in extracts:
        for cand in (ex or {}).get("claims") or []:
            for ent in (cand.get("claim") or {}).get("entities") or []:
                if not isinstance(ent, dict):
                    continue
                names = _names_of(ent)
                normed = {t for t in (SubjectTerms.normalise(n, min_chars=min_chars) for n in names) if t}
                if not normed:
                    continue
                if kinds and ent.get("entity_type") not in kinds:
                    other_names |= normed
                else:
                    groups.append((normed, names, ent.get("entity_type")))
    have = set(terms.sorted_terms())
    found: dict[str, str] = {}
    for _ in range(max(0, rounds)):
        new: dict[str, str] = {}
        for normed, names, _etype in groups:
            if normed & have and not normed <= have:
                for n in names:
                    t = SubjectTerms.normalise(n, min_chars=min_chars)
                    if t and t not in have and t not in other_names:
                        new.setdefault(t, n)
        if not new:
            break
        have |= set(new)
        found.update(new)
    return sorted(found.values())


def term_job(scope: "SubjectScope | None", cfg: dict | None = None) -> bool:
    """The job is of a type the term rule judges (``term_job_types``)."""
    cfg = settings() if cfg is None else cfg
    return scope is not None and scope.job_type in set(cfg.get("term_job_types") or [])


def with_term_terms(scope: "SubjectScope | None", extracts: Iterable[dict],
                    cfg: dict | None = None) -> "SubjectScope | None":
    """``scope`` with ``term`` set for a term job (S1 / CKG terms + the extraction's synonyms)."""
    cfg = settings() if cfg is None else cfg
    if scope is None or scope.job_type not in set(cfg.get("term_job_types") or []):
        return scope
    synonyms = term_synonyms(scope.all, extracts, cfg, scope.subject_types) if scope.all else []
    scope.term = scope.all.extended(synonyms)
    scope.term_synonyms = synonyms
    return scope


def term_applies(source: dict | None, n_chunks: int, scope: "SubjectScope | None", cfg: dict) -> bool:
    """D-119 (b) looks at this source: a term job and a long source (the density decides, ``term_profile``)."""
    if scope is None or scope.job_type not in set(cfg.get("term_job_types") or []):
        return False
    terms = scope.term if scope.term is not None else scope.all
    return bool(terms) and n_chunks >= int(cfg.get("term_min_chunks", 4))


def term_profile(text: str | None, terms: SubjectTerms, cfg: dict) -> dict:
    """How often the source's text names the subject; ``sparse``: judged by the term rule."""
    threshold = float(cfg.get("term_subject_min_per_10k", 1.0))
    if not text:
        return {"subject_hits": None, "chars": 0, "per_10k": None, "sparse": False,
                "threshold_per_10k": threshold}
    hits = terms.count(text)
    per = hits * 10000 / max(1, len(text))
    return {"subject_hits": hits, "chars": len(text), "per_10k": round(per, 2), "sparse": per < threshold,
            "threshold_per_10k": threshold}


def judge_term(cand: dict, terms: SubjectTerms, text: str | None, cfg: dict) -> tuple[bool, str]:
    """(keep, rule) for one raw claim of a sparse long source of a term job."""
    if claim_mention(cand.get("claim") or {}, terms):
        return True, "mention"
    if near_subject(cand, text, terms, int(cfg.get("term_near_chars", 1500))):
        return True, "near_subject"
    return False, "no_subject_term"


def _filter_term(extract: dict, stype: str, claims: list[dict], scope: SubjectScope, cfg: dict,
                 text: str | None, profile: dict | None) -> tuple[dict, list[dict], dict]:
    terms = scope.term if scope.term is not None else scope.all
    profile = dict(profile) if profile is not None else term_profile(text, terms, cfg)
    if not profile.get("sparse"):
        return extract, [], {"judged": 0, "kept": 0, "dropped": 0, "applied": False, "source_type": stype,
                             "rule": "term", "density": profile}
    rules: dict[str, int] = {}
    kept, dropped = [], []
    for cand in claims:
        raw = cand.get("claim") or {}
        keep, rule = judge_term(cand, terms, text, cfg)
        rules[rule] = rules.get(rule, 0) + 1
        if keep:
            kept.append(cand)
        else:
            dropped.append({"reason": "off_subject", "rule": rule, "claim_id": cand.get("id"),
                            "claim_type": raw.get("claim_type"), "text": (raw.get("text") or "")[:120],
                            "chunk": cand.get("chunk"), "other_agents": []})
    tally = {"judged": len(claims), "kept": len(kept), "dropped": len(dropped), "applied": True,
             "source_type": stype, "rule": "term", "rules": dict(sorted(rules.items())), "density": profile}
    if not dropped:
        return extract, [], tally
    discarded = dict(extract.get("discarded") or {})
    discarded["off_subject"] = discarded.get("off_subject", 0) + len(dropped)
    out = dict(extract, claims=kept, discarded=discarded,
               discards=list(extract.get("discards") or []) + dropped)
    return out, dropped, tally
