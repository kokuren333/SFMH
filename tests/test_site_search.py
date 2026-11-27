import json
import shutil
import subprocess
import unittest

from harness import util
from harness.site.search_index import build_index, query_paths, term_keys
from tests.test_site_builder import article


CLIENT_RUNNER = r'''
const fs = require("node:fs"), vm = require("node:vm");
const data = JSON.parse(fs.readFileSync(0, "utf8"));
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.textContent=""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
}
const results = new Element("results"), events = {};
const form = {elements: {q:{value:""}, type:{value:""}}, addEventListener:(name,fn)=>events[name]=fn};
const document = {
  querySelector: selector => ({"#search-filters":form, "#search-results":results,
    'meta[name="sfmh-root"]':{content:"../"},
    "#search-empty":{content:{cloneNode:()=>({empty:true})}}})[selector],
  createElement: tag => new Element(tag)
};
const fetched = [];
const location = {href:"https://site.invalid/nested/project/search/?" + new URLSearchParams({q:data.query,type:data.type||""})};
vm.runInNewContext(data.script, {document, location, URL, URLSearchParams, console,
  history:{replaceState:(_,__,url)=>{location.href=String(url);}},
  window:{addEventListener:()=>{}}, setTimeout, clearTimeout,
  fetch: async url => {
    if (url.origin !== "https://site.invalid") throw Error("external origin");
    const path=url.pathname.replace("/nested/project/", ""); fetched.push(path);
    if(data.fail) throw Error("offline");
    return {status:path in data.shards ? 200 : 404, ok:path in data.shards,
      json:async()=>JSON.parse(data.shards[path])};
  }
});
(async()=>{
  for(let i=0;i<10;i++) await new Promise(setImmediate);
  process.stdout.write(JSON.stringify({children:results.children, fetched}));
})();
'''


class SearchIndexTests(unittest.TestCase):
    def test_normalized_terms_and_prefix_and_partial_routing(self):
        index = build_index([article()])
        for query in ("ＰＤ", "ぱーきんそん", "キンソン", "合成", "合"):
            paths = query_paths(query)
            self.assertEqual(len(paths), 16)
            candidates = {}
            for path in paths:
                candidates.update(json.loads(index.get(path, '{"entries":{}}'))["entries"])
            term = util.normalize_for_search(query)
            self.assertTrue(any(term in entry for entry in candidates["sample-0000"]["terms"]))

    def test_only_added_articles_postings_change(self):
        additions = []
        for count in (10, 200):
            before = build_index([article(n) for n in range(count)])
            added = article(9999)
            after = build_index([article(n) for n in range(count)] + [added])
            changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
            additions.append(changed)
            terms = {util.normalize_for_search(x["term"]) for x in added.index_entries}
            terms.add(util.normalize_for_search(added.title))
            allowed = set().union(*(term_keys(term) for term in terms)) | {"t-disease"}
            self.assertTrue(all(p.split("/")[1] in allowed for p in changed))
        self.assertEqual(additions[0], additions[1])

    def test_1000_articles_fit_shard_budget_and_order_is_deterministic(self):
        items = [article(n) for n in range(1000)]
        index = build_index(items)
        self.assertLessEqual(max(len(s.encode("utf-8")) for s in index.values()), 200_000)
        self.assertEqual(index, build_index(list(reversed(items))))


@unittest.skipUnless(shutil.which("node"), "Node is used only for dependency-free client execution tests")
class SearchClientTests(unittest.TestCase):
    def run_client(self, query, articles=None, selected="", fail=False):
        items = articles or [article(1, title="ハブ記事", hub_score=10), article(2, title="通常記事", hub_score=0)]
        payload = {"script": (util.ROOT / "templates/site/static/search.js").read_text(encoding="utf-8"),
                   "query": query, "type": selected, "fail": fail, "shards": build_index(items)}
        result = subprocess.run([shutil.which("node"), "-e", CLIENT_RUNNER],
                                input=json.dumps(payload).encode("utf-8"),
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
        return json.loads(result.stdout)

    def test_client_only_fetches_needed_shards_and_hub_ranks_first(self):
        result = self.run_client("ＰＤ")
        self.assertEqual(set(result["fetched"]), set(query_paths("ＰＤ")))
        rows = result["children"][1]["children"]
        self.assertEqual(rows[0]["children"][0]["textContent"], "ハブ記事")
        self.assertEqual(rows[0]["children"][0]["href"], "https://site.invalid/nested/project/a/sample-0001/")

    def test_client_prefix_substring_and_unicode_casefold_match_python(self):
        for term, query in (("パーキンソン病", "キンソン"), ("Straße", "STRASSE"),
                            ("ΟΣ", "ος"), ("ＰＤ", "ｐ"), ("𐐀test", "𐐨test")):
            with self.subTest(term=term):
                result = self.run_client(query, [article(1, index_entries=[{"term":term,"kind":"alias"}])])
                self.assertEqual(result["children"][0]["textContent"], "1件")
                self.assertEqual(set(result["fetched"]), set(query_paths(query)))

    def test_client_zero_results_and_load_failure(self):
        self.assertEqual(self.run_client("unknown")["children"], [{"empty":True}])
        self.assertIn("読み込めません", self.run_client("ＰＤ", fail=True)["children"][0]["textContent"])

    def test_client_empty_input_fetches_nothing_and_type_entry_works(self):
        self.assertEqual(self.run_client("")["fetched"], [])
        result = self.run_client("", selected="disease")
        self.assertEqual(result["children"][0]["textContent"], "2件")
        self.assertTrue(all(path.startswith("search/t-disease/") for path in result["fetched"]))
