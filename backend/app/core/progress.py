"""Single-worker, owner-scoped progress. Persist the final snapshot in graph state."""
from contextlib import contextmanager
from contextvars import ContextVar

active = {}
current = ContextVar("workflow_progress", default=None)
stage = ContextVar("workflow_stage", default=None)


@contextmanager
def tracking(owner, token):
    key = (owner, token)
    stages = {name: {"status": "Waiting"} for name in (
        "Finance Manager", "Document Retrieval", "Financial Analysis", "Risk Assessment",
        "Compliance", "Evidence verification", "Human review", "Report Generation")}
    if token:
        active[key] = stages
    marker = current.set(stages)
    try:
        yield
    finally:
        current.reset(marker)
        active.pop(key, None)


def update(name, status, **details):
    stages = current.get()
    if stages is not None:
        stages[name].update(status=status, **details)


def provider(name, error=None):
    stages, label = current.get(), stage.get()
    if stages is None or not label:
        return
    row = stages[label]
    if error:
        row["warning"] = error
    elif name:
        names = set(row.get("provider", "").split(", "))
        row["provider"] = ", ".join(sorted((names | {name}) - {""}))


@contextmanager
def running(label):
    marker = stage.set(label)
    update(label, "Running")
    try:
        yield
    except Exception:
        update(label, "Failed")
        raise
    else:
        update(label, "Finished")
    finally:
        stage.reset(marker)
