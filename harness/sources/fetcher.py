"""Public HTTP fetching with robots checks, persistent host pacing and cache."""
from __future__ import annotations
from pathlib import Path
import re
import threading
import time
from urllib import error, request
from urllib.parse import urljoin, urlsplit, urlunsplit

from harness import util
from harness.models.slots import FileMutex
from harness.services import FetchResult
from . import failure_page, pubmed
from .cache import SourceCache, normalize_url
from .extract_text import extract


class HostLimiter:
    def __init__(self, data_dir, interval, *, clock=time.time, sleep=time.sleep):
        self.root = Path(data_dir) / "locks" / "fetch-hosts"
        self.interval, self.clock, self.sleep = interval, clock, sleep

    def wait(self, url):
        key = util.sha256_text(urlsplit(url).netloc.lower())
        path = self.root / (key + ".json")
        with FileMutex(path.with_suffix(".lock")):
            previous = util.read_json(path)["at"] if path.exists() else None
            if previous is not None:
                delay = previous + self.interval - self.clock()
                if delay > 0:
                    self.sleep(delay)
            util.atomic_write_json(path, {"at": self.clock()})


class RobotsRules:
    """User-agent groups and longest-match Allow/Disallow, including * and $."""
    def __init__(self, text, user_agent):
        groups, agents, rules = [], [], []
        for line in text.splitlines() + ["User-agent: end-of-file"]:
            line = line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if rules:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
            elif key in {"allow", "disallow"} and agents and value:
                rules.append((key == "allow", value))
        matches = [(max((len(a) if a != "*" else 0) for a in agents
                        if a == "*" or a in user_agent.lower()), rules)
                   for agents, rules in groups if any(a == "*" or a in user_agent.lower() for a in agents)]
        best = max((score for score, _ in matches), default=-1)
        self.rules = [r for score, rules in matches if score == best for r in rules]

    def allows(self, url):
        parts = urlsplit(url)
        path = parts.path + ("?" + parts.query if parts.query else "")
        matches = []
        for allow, pattern in self.rules:
            terminal = pattern.endswith("$")
            base = pattern[:-1] if terminal else pattern
            regex = "^" + ".*".join(re.escape(p) for p in base.split("*")) + ("$" if terminal else "")
            if re.search(regex, path):
                matches.append((len(base.replace("*", "")), allow))
        return max(matches, default=(0, True))[1]


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Fetcher:
    def __init__(self, config, data_dir, *, cache=None, budget=None, opener=None,
                 sleep=time.sleep, clock=time.time, efetch_endpoint=pubmed.EFETCH_ENDPOINT):
        self.config = config["fetch"]
        self.efetch_endpoint = efetch_endpoint
        self.data_dir = Path(data_dir)
        self.cache = cache if cache is not None else SourceCache(data_dir)
        self.budget = budget
        self.opener = opener or request.build_opener(_NoRedirect()).open
        self.sleep = sleep
        self.limiter = HostLimiter(data_dir, self.config["per_host_interval_seconds"], clock=clock, sleep=sleep)
        self._robots = {}
        self._robots_lock = threading.Lock()
        # D-91: failure pages served with HTTP 2xx (error page, cookie/JS requirement).
        self.failure_rules = failure_page.rules_from_config(config)

    def _read(self, url):
        for attempt in range(self.config["retries"] + 1):
            self.limiter.wait(url)
            try:
                req = request.Request(url, headers={"User-Agent": self.config["user_agent"]})
                with self.opener(req, timeout=self.config["timeout_seconds"]) as response:
                    raw = response.read(self.config["max_bytes"] + 1)
                    if len(raw) > self.config["max_bytes"]:
                        raise ValueError("Response exceeds max_bytes")
                    return response.status, dict(response.headers.items()), raw
            except error.HTTPError as exc:
                status, headers = exc.code, dict(exc.headers.items())
                exc.close()
                if status not in {429, 500, 502, 503, 504} or attempt == self.config["retries"]:
                    return status, headers, b""
            except (error.URLError, TimeoutError, OSError):
                if attempt == self.config["retries"]:
                    raise
            self.sleep(2 ** attempt)

    def _allowed(self, url):
        parts = urlsplit(url)
        origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        with self._robots_lock:
            if origin not in self._robots:
                try:
                    status, _, raw = self._read(origin + "/robots.txt")
                    if status in {404, 410}:
                        rules = RobotsRules("", self.config["user_agent"])
                    elif 200 <= status < 300:
                        rules = RobotsRules(raw.decode("utf-8", "replace"), self.config["user_agent"])
                    else:
                        rules = None  # unavailable/forbidden/redirected robots: fail closed
                except (OSError, ValueError, TimeoutError):
                    rules = None
                self._robots[origin] = rules
            rules = self._robots[origin]
        return rules is not None and rules.allows(url)

    def fetch(self, url, *, job_id, stage, purpose="general"):
        normalized = normalize_url(url)
        lock = self.data_dir / "locks" / "source-urls" / (util.sha256_text(normalized) + ".lock")
        with FileMutex(lock):
            sv_id = self.cache.lookup_url(normalized)
            if sv_id:
                meta = self.cache.get_meta(sv_id)
                cached_text = self.cache.get_text(sv_id)
                # D-91: a failure page cached before the check existed is not reused;
                # the URL is fetched afresh (and the result checked again below).
                if failure_page.detect(cached_text, self.failure_rules) is None:
                    if self.budget:
                        self.budget.count_cache_hit(job_id)
                    return FetchResult(url, True, meta.get("status", 200), sv_id,
                                       cached_text, meta["content_type"], True)
            pmid = pubmed.article_pmid(normalized)
            if pmid:
                return self._fetch_pubmed(url, normalized, pmid, job_id, purpose)
            current, consumed = normalized, False
            for _ in range(11):
                if not self._allowed(current):
                    return FetchResult(url, False, None, None, reason="robots")
                if not consumed:
                    if self.budget:
                        self.budget.consume(job_id, "fetch", purpose)
                    consumed = True
                try:
                    status, headers, raw = self._read(current)
                except (OSError, ValueError):
                    return FetchResult(url, False, None, None, reason="error")
                headers = {k.lower(): v for k, v in headers.items()}
                if status in {301, 302, 303, 307, 308}:
                    try:
                        current = normalize_url(urljoin(current, headers["location"]))
                    except (KeyError, ValueError):
                        break
                    continue
                content_type = headers.get("content-type", "")
                if status in {401, 402, 403, 404, 410}:
                    reason = {401: "member_only", 402: "paywalled", 403: "member_only",
                              404: "broken_link", 410: "broken_link"}[status]
                    return FetchResult(url, False, status, None, content_type=content_type, reason=reason)
                if not 200 <= status < 300:
                    return FetchResult(url, False, status, None, reason="error")
                try:
                    text, metadata = extract(raw, content_type)
                except PermissionError as exc:
                    return FetchResult(url, False, status, None, content_type=content_type, reason=str(exc))
                except Exception:
                    return FetchResult(url, False, status, None, content_type=content_type, reason="unsupported_format")
                found = failure_page.detect(text, self.failure_rules)
                if found is not None:
                    # Not cached: the page is not the document (D-91).
                    return FetchResult(url, False, status, None, content_type=content_type,
                                       reason=found["reason"], detail=failure_page.detail_of(found))
                sv_id = self.cache.put(normalized, raw, text, final_url=current,
                                       content_type=content_type, status=status, **metadata)
                return FetchResult(url, True, status, sv_id, text, content_type)
            return FetchResult(url, False, None, None, reason="broken_link")

    def _fetch_pubmed(self, url, normalized, pmid, job_id, purpose):
        """A PubMed article page through E-utilities efetch (``pubmed.py``, D-124).

        The page itself is kept as the source (robots of pubmed.ncbi.nlm.nih.gov are
        honoured for it); its record is read from the E-utilities programming
        interface, as ``Biblio.lookup_pmid`` does, paced per host like every read.
        """
        if not self._allowed(normalized):
            return FetchResult(url, False, None, None, reason="robots")
        if self.budget:
            self.budget.consume(job_id, "fetch", purpose)
        source = pubmed.efetch_url(pmid, self.config.get("ncbi_tool", "sfmh"), self.efetch_endpoint)
        try:
            status, headers, raw = self._read(source)
        except (OSError, ValueError):
            return FetchResult(url, False, None, None, reason="error", detail="pubmed_efetch_unreachable")
        content_type = {k.lower(): v for k, v in headers.items()}.get("content-type", pubmed.CONTENT_TYPE)
        if not 200 <= status < 300:
            return FetchResult(url, False, status, None, content_type=content_type, reason="error",
                               detail=f"pubmed_efetch_http_{status}")
        try:
            text, metadata = pubmed.parse(raw, pmid)
        except pubmed.NoRecord:
            return FetchResult(url, False, status, None, content_type=content_type, reason="broken_link",
                               detail="pubmed_no_record")
        except pubmed.NoAbstract:
            # Citation only: nothing of the paper to read (not a paywall the harness saw). S3 may
            # record it as an unreached primary source (reason ``no_abstract``, D-124).
            return FetchResult(url, False, status, None, content_type=content_type, reason="no_abstract",
                               detail="pubmed_no_abstract")
        except ValueError:
            # An interface error or unreadable answer says nothing about the paper's reach.
            return FetchResult(url, False, status, None, content_type=content_type, reason="error",
                               detail="pubmed_efetch_unparsable")
        found = failure_page.detect(text, self.failure_rules)
        if found is not None:
            return FetchResult(url, False, status, None, content_type=content_type,
                               reason=found["reason"], detail=failure_page.detail_of(found))
        sv_id = self.cache.put(normalized, raw, text, final_url=source, content_type=content_type,
                               status=status, **metadata)
        return FetchResult(url, True, status, sv_id, text, content_type)
