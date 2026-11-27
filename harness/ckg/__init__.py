"""CKG: schemas, validator, store, job diffs, atomic merge, derived index (WP-M1-01).

    from harness.ckg import CKGStore, CKGView, DiffWriter
    store = CKGStore(data_dir / "ckg")
    w = DiffWriter(data_dir / "jobs" / job_id, base=store)
    w.add(record); w.add_aliases(entity_id, ["略称"], alias_type="abbr")
    result = store.merge(w.dir, cache.get_text)      # MergeRejected on any violation
"""

from harness.ckg.diff import DiffWriter
from harness.ckg.merge import MergeResult
from harness.ckg.schema import RECORD_TYPES, RecordInvalid, record_errors, validate, validate_record
from harness.ckg.store import CKGStore, CKGView

__all__ = [
    "CKGStore", "CKGView", "DiffWriter", "MergeResult", "RECORD_TYPES", "RecordInvalid",
    "record_errors", "validate", "validate_record",
]
