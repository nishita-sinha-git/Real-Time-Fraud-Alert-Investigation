"""Knowledge vault of self-healing fixes (architecture diagram: 'Learns from every fix').

Fix events are appended to state/lessons.jsonl. Detector patterns are NOT modified
automatically (no unreviewed self-modification of security controls); an analyst can
explicitly add a pattern via the review action 'report_injection'.
"""
import json
import time
from . import paths


def _file():
    return paths.STATE / "lessons.jsonl"


def record(kind: str, alert_id: str, detail: dict):
    paths.STATE.mkdir(parents=True, exist_ok=True)
    with open(_file(), "a") as f:
        f.write(json.dumps({"ts": time.time(), "kind": kind, "alert_id": alert_id, "detail": detail}) + "\n")


def load():
    if not _file().exists():
        return []
    return [json.loads(l) for l in _file().read_text().splitlines() if l.strip()]


def add_pattern(phrase: str, analyst_id: str):
    record("learned_pattern", "-", {"phrase": phrase, "approved_by": analyst_id})


def learned_patterns():
    return [r["detail"]["phrase"] for r in load() if r["kind"] == "learned_pattern"]
