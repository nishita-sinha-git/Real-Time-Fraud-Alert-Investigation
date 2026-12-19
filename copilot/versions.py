"""Version registry + deployment pointer. A version is an immutable AgentConfig; deploy/rollback only
move the pointer and append to an audit history, so rollback is instant and leaves a trail."""
import json
import time
from . import paths
from .config import V1, V2, V3

REGISTRY = {"v1": V1, "v2": V2, "v3": V3}


def _f():
    return paths.STATE / "active_version.json"


def _load():
    if not _f().exists():
        return {"active": "v1", "history": [{"ts": time.time(), "action": "init", "version": "v1", "by": "system", "reason": "initial deploy"}]}
    return json.loads(_f().read_text())


def _save(s):
    paths.STATE.mkdir(parents=True, exist_ok=True)
    _f().write_text(json.dumps(s, indent=1))


def active():
    return REGISTRY[_load()["active"]]


def history():
    return _load()["history"]


def deploy(version, by, reason):
    s = _load()
    if version not in REGISTRY:
        raise ValueError(f"unknown version {version}")
    s["history"].append({"ts": time.time(), "action": "deploy", "version": version, "from": s["active"], "by": by, "reason": reason})
    s["active"] = version
    _save(s)
    return REGISTRY[version]


def rollback(by, reason):
    s = _load()
    deploys = [h for h in s["history"] if h["action"] in ("init", "deploy", "rollback")]
    prev = None
    for h in reversed(deploys):
        if h["version"] != s["active"]:
            prev = h["version"]; break
    if prev is None:
        raise RuntimeError("no earlier version to roll back to")
    s["history"].append({"ts": time.time(), "action": "rollback", "version": prev, "from": s["active"], "by": by, "reason": reason})
    s["active"] = prev
    _save(s)
    return REGISTRY[prev]
