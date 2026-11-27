"""Source identity across concurrent jobs (D-66, Q-15).

Two jobs fetch the same document before either is merged and give it different
source IDs/titles. S11 re-points the later job to the canonical source just
before the merge; a different version is never treated as the same source; the
S11 defence against S10 output changing after publication began still holds.
"""

from dataclasses import asdict
from html import escape
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness import util
from harness.ckg.diff import DiffWriter
from harness.ckg.merge import load_diff, plan_merge
from harness.ckg.store import CKGStore, CKGView
from harness.config import load_config
from harness.errors import MergeRejected, PermanentError, TransientError
from harness.publish import publish_batch
from harness.publish import source_identity as SI
from harness.services import Services
from harness.site import RenderedArticle
from harness.sources.cache import SourceCache

NOW = "2026-11-27T12:00:00+09:00"
RAW = b"%PDF-1.4 synthetic guideline chapter 4: exercise therapy"
TEXT = "運動療法は運動症状の改善に有用である。"
URL_B = "https://www.neurology-jp.org/guidelinem/pdgl/parkinson_2018_27.pdf"
URL_MIRROR = "https://www.neurology-jp.org/guidelinem/pdf/pdgl_2018_ch4.pdf"


def fake_render(services, diff_dir, article_id):
    """Deterministic stand-in for the S10 renderer: shows each cited source's title."""
    view = CKGView(services.ckg, diff_dir)
    article = view.get("article", article_id)
    refs = []
    for cit in article["citations"]:
        sv = view.get("source_version", cit["source_version_id"])
        src = view.get("source", sv["source_id"])
        refs.append(f'<li id="ref-{cit["n"]}">{escape(src["title"])} {escape(sv["version_label"])}</li>')
    body = article.get("_body", "本文")
    page = f"<h1>{escape(article['title'])}</h1><p>{escape(body)}</p><ol>{''.join(refs)}</ol>"
    return RenderedArticle(article["slug"], article["title"], "term", {"index.html": page},
                           [{"term": article["title"], "kind": "canonical"}], "2026-11-27",
                           util.sha256_json([page]))


class SourceRemapPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.remote, self.repo, self.data = self.root / "origin.git", self.root / "site", self.root / "private"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env["GIT_TERMINAL_PROMPT"] = "0"
        self.git("init", "--bare", "--initial-branch=main", str(self.remote), cwd=self.root)
        self.git("clone", str(self.remote), str(self.repo), cwd=self.root)
        self.git("config", "user.name", "Unused Repository Identity")
        self.git("config", "user.email", "unused@noreply.invalid")
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")
        self.config["site"]["build"].update(repo_dir=str(self.repo),
            author_name="Publication Bot", author_email="publication@noreply.invalid")
        self.store = CKGStore(self.data / "ckg")
        self.cache = SourceCache(self.data, now=lambda: NOW)
        self.services = Services(self.config, self.data, ckg=self.store, cache=self.cache)
        patcher = patch("harness.site.s10_build.render_job_article", fake_render)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *args, cwd=None):
        result = subprocess.run(["git", "-C", str(cwd or self.repo), "-c", "credential.helper=", *args],
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", timeout=30)
        if result.returncode:
            self.fail(f"local git failed: {args[0]}: {result.stderr}")
        return result.stdout.strip()

    # -- fixtures ---------------------------------------------------------
    def make_job(self, n, *, url, title, label="2018年版", published="2018", checked=NOW, doi=None,
                 raw=RAW, body="本文"):
        """A job diff that cites one document, plus its S10 output (rendered against the current CKG)."""
        job = util.new_id("job", str(n))
        workspace = self.data / "jobs" / job
        slug = f"article-{n}"
        sv_id = self.cache.put(url, raw, TEXT, content_type="application/pdf")
        src_id = util.new_id("source", f"job-{n}", url)
        writer = DiffWriter(workspace)
        identifiers = {"url": url, **({"doi": doi} if doi else {})}
        writer.add({"id": src_id, "record_type": "source", "schema_version": 1, "source_type": "guideline",
                    "title": title, "publisher": "日本神経学会", "tier": "A", "jurisdiction": "JP",
                    "language": "ja", "identifiers": identifiers, "reachability": "open"})
        writer.add({"id": sv_id, "record_type": "source_version", "schema_version": 1, "source_id": src_id,
                    "version_label": label, "published_date": published, "retrieved_at": NOW,
                    "content_hash": util.sha256_bytes(raw), "cache_ref": sv_id,
                    "freshness": {"state": "verified_latest", "checked_at": checked, "successor_id": None}})
        snippet_id = util.new_id("snippet", sv_id, TEXT)
        writer.add({"id": snippet_id, "record_type": "snippet", "schema_version": 1,
                    "source_version_id": sv_id, "locator": "p.27", "text": TEXT, "snippet_type": "body",
                    "hash": util.sha256_text(TEXT)})
        entity_id = util.new_id("entity", slug)
        writer.add({"id": entity_id, "record_type": "entity", "schema_version": 1, "entity_type": "concept",
                    "name_ja": f"運動療法 {n}", "name_en": None, "codes": {},
                    "aliases": [{"text": f"運動療法{n}", "alias_type": "ja",
                                 "origin": {"job_id": job, "source_id": src_id}, "added_at": NOW}]})
        article_id = util.new_id("article", slug)
        writer.add({"id": article_id, "record_type": "article", "schema_version": 1, "slug": slug,
                    "article_type": "term", "provisional_type": False, "dedupe_key": f"term:{slug}",
                    "title": f"記事 {n}", "entities": [{"entity_id": entity_id, "role": "subject"}],
                    "pages": ["top"], "claim_usage": [], "citations": [{"n": 1, "source_version_id": sv_id}],
                    "pinned_source_versions": [sv_id],
                    "disclosure": {"a": "term", "b": [], "c": "合成", "d": {}, "e": "合成"},
                    "status": "published", "updated_at": NOW})
        self.ids = getattr(self, "ids", {})
        self.ids[n] = {"job": job, "src": src_id, "sv": sv_id, "snp": snippet_id, "ent": entity_id,
                       "art": article_id, "slug": slug, "workspace": workspace}
        self.s10(n, body=body)
        return job

    def s10(self, n, *, body="本文"):
        ids = self.ids[n]
        rendered = fake_render(self.services, ids["workspace"] / "ckg_diff", ids["art"])
        if body != "本文":  # an S10 output that the job diff no longer reproduces
            rendered.pages["index.html"] = rendered.pages["index.html"].replace("本文", body)
        util.atomic_write_json(ids["workspace"] / "render" / f"{ids['slug']}.json", asdict(rendered))

    def publish(self, *jobs, **options):
        return publish_batch(list(jobs), services=self.services, clock=lambda: NOW, **options)

    def page(self, n):
        return (self.repo / "a" / self.ids[n]["slug"] / "index.html").read_text(encoding="utf-8")

    def progress(self, n):
        return util.read_json(self.ids[n]["workspace"] / "stages/S11/progress.json")

    def sources_with_content(self):
        digest = util.sha256_bytes(RAW)
        return sorted({sv["source_id"] for sv in self.store.iter("source_version") if sv["content_hash"] == digest})

    # -- tests ------------------------------------------------------------
    def test_same_document_same_url_is_remapped_to_the_canonical_source(self):
        """PL-0 B/C: same URL and bytes (same version ID), different source IDs and titles."""
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法", checked="2026-11-27T17:50:30+09:00")
        c = self.make_job(2, url=URL_B, title="Q and A 4−4 運動療法は運動症状改善に有用か",
                          checked="2026-11-27T17:49:53+09:00")
        self.assertEqual(self.ids[1]["sv"], self.ids[2]["sv"])
        self.publish(b)
        # Before D-66 the later merge was rejected (Q-15).
        entries, _ = load_diff(self.ids[2]["workspace"] / "ckg_diff")
        violations = plan_merge(self.store.get, entries, self.cache.get_text, load_all=self.store._load_all)[2]
        self.assertTrue(any("add of an existing record with different content" in v for v in violations))
        before = util.read_json(self.ids[2]["workspace"] / "render/article-2.json")
        self.assertIn("Q and A 4−4", before["pages"]["index.html"])

        output = self.publish(c)[c]

        self.assertEqual(self.sources_with_content(), [self.ids[1]["src"]])
        self.assertIsNone(self.store.get("source", self.ids[2]["src"]))
        self.assertEqual(self.store.get("source", self.ids[1]["src"])["title"], "第4章 非薬物療法")
        sv = self.store.get("source_version", self.ids[1]["sv"])
        self.assertEqual(sv["source_id"], self.ids[1]["src"])
        self.assertEqual(sv["freshness"]["checked_at"], "2026-11-27T17:50:30+09:00")  # canonical kept
        alias = self.store.get("entity", self.ids[2]["ent"])["aliases"][0]
        self.assertEqual(alias["origin"]["source_id"], self.ids[1]["src"])
        page = self.page(2)
        self.assertIn("第4章 非薬物療法", page)
        self.assertNotIn("Q and A", page)
        self.assertEqual(output["source_remap"], [{
            "from_source_id": self.ids[2]["src"], "to_source_id": self.ids[1]["src"],
            "from_title": "Q and A 4−4 運動療法は運動症状改善に有用か", "to_title": "第4章 非薬物療法",
            "source_versions": [{"from": self.ids[2]["sv"], "to": self.ids[1]["sv"], "key": {
                "content_hash": util.sha256_bytes(RAW), "version_label": "2018年版", "published_date": "2018"},
                "from_label": "Q and A 4−4 運動療法は運動症状改善に有用か 2018年版（2018年）",
                "to_label": "第4章 非薬物療法 2018年版（2018年）"}]}])
        # The job's own diff and S10 output are left as they were (job-internal IDs).
        self.assertTrue((self.ids[2]["workspace"] / "ckg_diff/source" / f"{self.ids[2]['src']}.json").exists())
        self.assertEqual(util.read_json(self.ids[2]["workspace"] / "render/article-2.json"), before)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0], self.git("rev-parse", "HEAD"))

    def test_same_document_from_another_route_is_remapped(self):
        """Different retrieval URL, same bibliographic data, version and bytes."""
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法", doi="10.0000/pdgl.2018.4")
        c = self.make_job(2, url=URL_MIRROR, title="パーキンソン病診療ガイドライン 第4章")
        self.assertNotEqual(self.ids[1]["sv"], self.ids[2]["sv"])
        self.publish(b)
        output = self.publish(c)[c]
        self.assertEqual(self.sources_with_content(), [self.ids[1]["src"]])
        self.assertIsNone(self.store.get("source_version", self.ids[2]["sv"]))
        snippet = self.store.get("snippet", self.ids[2]["snp"])
        self.assertEqual(snippet["source_version_id"], self.ids[1]["sv"])
        article = self.store.get("article", self.ids[2]["art"])
        self.assertEqual(article["citations"], [{"n": 1, "source_version_id": self.ids[1]["sv"]}])
        self.assertEqual(article["pinned_source_versions"], [self.ids[1]["sv"]])
        self.assertEqual(output["source_remap"][0]["source_versions"][0]["to"], self.ids[1]["sv"])
        self.assertIn("第4章 非薬物療法", self.page(2))
        self.assertNotIn("パーキンソン病診療ガイドライン 第4章", self.page(2))

    def test_resume_after_merge_reuses_the_recorded_remap(self):
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法")
        c = self.make_job(2, url=URL_MIRROR, title="別題")
        self.publish(b)
        def crash(job_id, point):
            if job_id == c and point == "after_merge":
                raise TransientError("simulated crash after merge")
        with self.assertRaises(TransientError):
            self.publish(c, checkpoint=crash)
        self.assertIsNone(self.store.get("source", self.ids[2]["src"]))
        recorded = self.progress(2)["source_remap"]
        self.publish(c)
        self.assertEqual(self.progress(2)["source_remap"], recorded)
        self.assertEqual(len(self.store.journals()), 2)
        self.assertIn("第4章 非薬物療法", self.page(2))

    def test_different_version_is_not_remapped(self):
        """Same bytes from another route but another version label: a separate source."""
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法", label="2018年版")
        c = self.make_job(2, url=URL_MIRROR, title="第4章 非薬物療法", label="2011年版", published="2011")
        self.publish(b)
        plan = SI.plan(self.ids[2]["workspace"] / "ckg_diff", self.store)
        self.assertEqual(plan.mapping, {})
        self.assertEqual(plan.skipped[0]["reasons"][0]["reason"], "version")
        output = self.publish(c)[c]
        self.assertEqual(output["source_remap"], [])
        self.assertEqual(self.sources_with_content(), sorted([self.ids[1]["src"], self.ids[2]["src"]]))
        self.assertIn("2011年版", self.page(2))

    def test_different_version_with_the_same_version_id_is_still_rejected(self):
        """Versions are never mixed: a conflicting record stays a merge rejection."""
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法", label="2018年版")
        c = self.make_job(2, url=URL_B, title="第4章 非薬物療法", label="2011年版", published="2011")
        self.publish(b)
        head = self.git("rev-parse", "HEAD")
        with self.assertRaises(MergeRejected):
            self.publish(c)
        self.assertIsNone(self.store.get("article", self.ids[2]["art"]))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_conflicting_identifier_or_tier_is_not_remapped(self):
        self.make_job(1, url=URL_B, title="第4章", doi="10.0000/a")
        self.publish(self.ids[1]["job"])
        self.make_job(2, url=URL_MIRROR, title="第4章", doi="10.0000/b")
        plan = SI.plan(self.ids[2]["workspace"] / "ckg_diff", self.store)
        self.assertEqual((plan.mapping, plan.skipped[0]["reasons"][0]["reason"]), ({}, "doi"))
        diff = self.ids[2]["workspace"] / "ckg_diff"
        src = util.read_json(diff / "source" / f"{self.ids[2]['src']}.json")
        src.pop("doi", None)
        src["identifiers"] = {"url": URL_MIRROR}
        src["tier"] = "B"
        util.atomic_write_json(diff / "source" / f"{self.ids[2]['src']}.json", src)
        plan = SI.plan(diff, self.store)
        self.assertEqual((plan.mapping, plan.skipped[0]["reasons"][0]["reason"]), ({}, "tier"))

    def test_s10_output_that_no_longer_reproduces_is_refused(self):
        """A content change is not an ID substitution: nothing is merged or committed."""
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法")
        c = self.make_job(2, url=URL_MIRROR, title="別題", body="書き換えた本文")
        self.publish(b)
        head = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(PermanentError, "no longer reproduces"):
            self.publish(c)
        self.assertIsNone(self.store.get("article", self.ids[2]["art"]))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_s10_output_change_after_publication_began_is_still_refused(self):
        b = self.make_job(1, url=URL_B, title="第4章 非薬物療法")
        c = self.make_job(2, url=URL_MIRROR, title="別題")
        self.publish(b)
        with patch.object(CKGStore, "merge", side_effect=TransientError("merge interrupted")):
            with self.assertRaises(TransientError):
                self.publish(c)
        self.assertIn("source_remap", self.progress(2))
        # Any S10 output change now — content or not — is refused, as before D-66.
        path = self.ids[2]["workspace"] / "render/article-2.json"
        rendered = util.read_json(path)
        rendered["pages"]["index.html"] = rendered["pages"]["index.html"].replace("本文", "変更後の本文")
        util.atomic_write_json(path, rendered)
        with self.assertRaisesRegex(PermanentError, "changed after publication began"):
            self.publish(c)
        self.assertIsNone(self.store.get("article", self.ids[2]["art"]))

    def test_job_without_duplicates_publishes_its_own_s10_output(self):
        c = self.make_job(2, url=URL_MIRROR, title="単独の出典")
        with patch("harness.site.s10_build.render_job_article", side_effect=AssertionError("re-render")):
            output = self.publish(c)[c]
        self.assertEqual(output["source_remap"], [])
        self.assertEqual(self.progress(2)["source_remap"]["mapping"], {})
        self.assertIn("単独の出典", self.page(2))


class SourceRemapRendererTests(unittest.TestCase):
    """The real renderer shows the canonical title after the remap (references only)."""

    def test_rendered_references_use_the_canonical_title(self):
        from tests.fixtures_write import world as W
        from harness.write import render as R
        from harness.write import render_article
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module"):
            tmp = Path(tmp)
            w = W.cq_world(tmp)
            article, body = W.build_article(w, W.cq_body(w), type_id="cq", slug=W.CQ_SLUG,
                                            title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
            w.writer.add(article)
            w.writer.add({"id": article["id"], "record_type": "draft", "schema_version": 1,
                          "article_id": article["id"], "body": body})
            sv = w.r["sv_jpgl"]
            canon_dir = tmp / "jobs" / "job_00000000000000bb"
            canon = DiffWriter(canon_dir)
            canon_src = util.new_id("source", "canonical")
            canon.add({**w.r["src_jpgl"], "id": canon_src, "title": "高血圧治療ガイドライン2019（正本）",
                       "identifiers": {"url": "https://example.org/canonical/jsh2019.pdf"}})
            canon_sv = util.new_id("source_version", "https://example.org/canonical/jsh2019.pdf", sv["content_hash"])
            canon.add({**sv, "id": canon_sv, "source_id": canon_src})
            w.store.merge(canon_dir / "ckg_diff", lambda _: None)

            plan = SI.plan(w.job_dir / "ckg_diff", w.store)
            self.assertEqual(plan.mapping, {w.r["src_jpgl"]["id"]: canon_src, sv["id"]: canon_sv})
            mapped = SI.write_mapped_diff(w.job_dir / "ckg_diff", tmp / "mapped", plan)

            def render(diff_dir):
                view = CKGView(w.store, diff_dir)
                return render_article(view.get("article", article["id"]), view.get("draft", article["id"])["body"],
                                      view, W.config(), type_def=W.type_def("cq"))
            before, after = render(w.job_dir / "ckg_diff"), render(mapped)
            self.assertEqual(sorted(before.pages), sorted(after.pages))
            self.assertIn("高血圧治療ガイドライン 2019年版", before.pages["index.html"])
            self.assertIn("高血圧治療ガイドライン2019（正本）", after.pages["index.html"])
            self.assertNotIn("高血圧治療ガイドライン 2019年版", "".join(after.pages.values()))
            same = [p for p in before.pages if before.pages[p] == after.pages[p]]
            for name in before.pages:
                if name in same:
                    continue
                restored = after.pages[name].replace("高血圧治療ガイドライン2019（正本）", "高血圧治療ガイドライン")
                restored = restored.replace("https://example.org/canonical/jsh2019.pdf", "https://example.org/jpgl")
                self.assertEqual(restored, before.pages[name], name)


if __name__ == "__main__":
    unittest.main()
