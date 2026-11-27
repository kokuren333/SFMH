"""Allowlisted call metadata only; no prompt, response or error bodies."""
from collections import defaultdict
import json
from pathlib import Path

from harness import util
from .slots import FileMutex

FIELDS = {"at", "role", "model_id", "family", "job_id", "stage", "prompt_name",
          "prompt_version", "input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens",
          "seconds", "success", "attempts", "web_search", "error_type", "usage_complete"}
TOTALS = ("input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens", "seconds")


class Metrics:
    def __init__(self, data_dir, *, now=util.now_iso):
        self.root = Path(data_dir) / "logs" / "calls"
        self.now = now

    def record(self, record):
        row = {k: v for k, v in record.items() if k in FIELDS}
        row.setdefault("at", self.now())
        path = self.root / (row["at"][:10] + ".jsonl")
        with FileMutex(self.root / "append.lock"):
            previous = path.read_text(encoding="utf-8") if path.exists() else ""
            util.atomic_write_text(path, previous + json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    def rows(self):
        with FileMutex(self.root / "append.lock"):
            return [json.loads(line) for path in sorted(self.root.glob("*.jsonl"))
                    for line in path.read_text(encoding="utf-8").splitlines() if line]

    def summarize(self, job_id):
        rows = [r for r in self.rows() if r["job_id"] == job_id]
        return {"job_id": job_id, "calls": len(rows), "failures": sum(not r["success"] for r in rows),
                "usage_complete": all(r.get("usage_complete", True) for r in rows),
                **{k: sum(r.get(k, 0) for r in rows) for k in TOTALS}}

    def unit_costs(self, job_types, by="type"):
        if by != "type":
            raise ValueError("Only grouping by type is supported")
        jobs = defaultdict(list)
        for job_id, type_id in job_types.items():
            summary = self.summarize(job_id)
            if summary["calls"]:
                jobs[type_id].append(summary)
        return {type_id: {"jobs": len(values), **{
            k: sum(v[k] for v in values) / len(values) for k in TOTALS}}
            for type_id, values in jobs.items()}


def summarize(job_id, data_dir=None):
    return Metrics(data_dir or util.ROOT / "data").summarize(job_id)


def unit_costs(job_types, by="type", data_dir=None):
    return Metrics(data_dir or util.ROOT / "data").unit_costs(job_types, by)
