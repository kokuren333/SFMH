"""Entry adapter (WP-M2-07): hub transport, outbox, reports and clarifications.

The hub bot on the VM carries #医学要約 posts here as request files and sends
the notices this package produces (docs/ENTRY_TRANSPORT.md). Reception
judgement is `harness.reception`; job creation goes through
`ports.default_job_creator` (the single swap point for WP-M2-05).
"""

from harness.entry.config import EntryConfig, EntryConfigError, load_entry_config
from harness.entry.ports import (
    ClarifyPort, Estimator, FileClarifyPort, IntakeJobCreator, JobCreator, JobOutcome,
    DetachedWorkerLauncher, SchtasksLauncher, UnmeasuredEstimator, WorkerLauncher, default_job_creator,
)
from harness.entry.service import EntryService, strip_mentions
from harness.entry.store import EntryStore

__all__ = [
    "EntryConfig", "EntryConfigError", "load_entry_config",
    "ClarifyPort", "Estimator", "FileClarifyPort", "IntakeJobCreator", "JobCreator", "JobOutcome",
    "DetachedWorkerLauncher", "SchtasksLauncher", "UnmeasuredEstimator", "WorkerLauncher", "default_job_creator",
    "EntryService", "strip_mentions", "EntryStore",
]
