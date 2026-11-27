"""One budgeted research-model call per logical web search."""
from harness.services import SearchHit

SEARCH_SCHEMA = {
    "type": "object", "required": ["hits"], "additionalProperties": False,
    "properties": {"hits": {"type": "array", "items": {
        "type": "object", "required": ["title", "url", "snippet", "source_hint"],
        "additionalProperties": False, "properties": {
            k: {"type": "string"} for k in ("title", "url", "snippet", "source_hint")}}}}}


class Searcher:
    def __init__(self, models, budget):
        self.models, self.budget = models, budget

    def search(self, query, *, job_id, stage, purpose="general"):
        self.budget.consume(job_id, "search", purpose)
        result = self.models.call("research", "search_web", input_text=query,
                                  schema=SEARCH_SCHEMA, job_id=job_id, stage=stage, web_search=True)
        return [SearchHit(**hit) for hit in result.output["hits"]]
