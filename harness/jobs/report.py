"""S12: local completion report; no Discord transport in M1."""

import json

from harness.util import atomic_write_json, now_iso


def write_report(db, job_id):
    job = db.get(job_id)
    report = {"job_id": job_id, "state": job["state"], "stage": job["current_stage"],
              "error": json.loads(job["error"]) if job["error"] else None,
              "at": db.clock(), "stages": db.stages(job_id)}
    atomic_write_json(db.workspace(job_id) / "report.json", report)
    return report


def run(ctx):
    report = {"job_id": ctx.job_id, "state": "DONE", "at": getattr(ctx, "clock", now_iso)(),
              "publication": ctx.outputs("S11")}
    atomic_write_json(ctx.workspace / "report.json", report)
    return report


def format_report(report):
    return f"{report['job_id']} {report['state']}"
