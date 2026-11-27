"""Normal transitions from REQ 10.2; recovery is an explicit DB operation."""

TRANSITIONS = {
    "RECEIVED": frozenset({"QUEUED", "DUPLICATE"}),
    "QUEUED": frozenset({"RUNNING", "CANCELLED"}),
    "RUNNING": frozenset({"BUILT", "WAITING_USER", "GATE_BLOCKED", "FAILED"}),
    "WAITING_USER": frozenset({"RUNNING", "CANCELLED"}),
    "BUILT": frozenset({"PUBLISHING"}),
    "PUBLISHING": frozenset({"DONE"}),
    "DONE": frozenset(),
    "GATE_BLOCKED": frozenset(),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
    "DUPLICATE": frozenset(),
}


def allowed(source: str, target: str) -> bool:
    return target in TRANSITIONS.get(source, ())
