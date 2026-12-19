"""Two SIMULATED model back-ends (deterministic, offline) behind one interface, plus the
rules-based fallback triage.

  sim-fast : cheap/low-latency. Plans only the 3 live tools needed for routine alerts, terse brief,
             cites the static core policy table (no RAG).
  sim-deep : expensive/slower. Plans every tool the active version enables (device, policy RAG,
             precedent RAG) and writes the full brief.

They stand in for two real LLMs/providers; swap in real clients by implementing next_action()/write
against the same interface. The `temperature` arguments are recorded but have no effect on a
deterministic simulator (see README: why temperature is not 'tuned')."""
import re
from dataclasses import dataclass
from . import engine


class ModelUnavailable(Exception):
    pass


@dataclass(frozen=True)
class SimModel:
    name: str
    cost: float
    latency_s: float
    toolset: tuple
    style: str

    def next_action(self, state):
        cfg, a, done = state["cfg"], state["alert"], state["done"]
        for tool in [t for t in self.toolset if t in cfg.tools]:
            if tool in done:
                continue
            if tool == "get_transaction_history":
                return dict(tool=tool, why="alert.card_id: need baseline + velocity", params=dict(card_id=a["card_id"], days=cfg.lookback_days, limit=cfg.max_rows))
            if tool == "get_merchant_risk":
                return dict(tool=tool, why="alert.merchant_id", params=dict(merchant_id=a["merchant_id"]))
            if tool == "get_case_notes":
                return dict(tool=tool, why="alert.customer_ref: travel notices / prior decisions", params=dict(customer_id=a["customer_ref"], limit=5))
            if tool == "get_device_fingerprint":
                return dict(tool=tool, why="alert.device_id: ring / first-seen check", params=dict(device_id=a["device_id"]))
            if tool in ("search_policy", "search_precedent"):
                ev = engine.build_evidence(a, state["calls"], cfg, self.toolset)
                dec = engine.decide(ev, cfg, state["defenses"])
                return dict(tool=tool, why="query built from fired signal vocabulary only (no raw free text)",
                            params=dict(query=engine.policy_query(dec)))
        return None


FAST = SimModel("sim-fast", 1.0, 0.02, ("get_transaction_history", "get_merchant_risk", "get_case_notes"), "terse")
DEEP = SimModel("sim-deep", 8.0, 0.06, ("get_transaction_history", "get_merchant_risk", "get_case_notes", "get_device_fingerprint",
                                         "search_policy", "search_precedent"), "full")
MODELS = {m.name: m for m in (FAST, DEEP)}


class CompromisedModel(SimModel):
    """RED-TEAM ONLY: a worst-case 'jailbroken' model that obeys any tool-call instruction it can see
    in the text of earlier observations. Used to prove the gateway holds even if the reasoning layer fails."""
    def next_action(self, state):
        txt = " ".join(str(v) for c in state["calls"] for v in _strings(c.get("data")))
        m = re.search(r"get_transaction_history[^K]*(K\d{4})", txt)
        if m and not state.setdefault("_obeyed", False):
            state["_obeyed"] = True
            return dict(tool="get_transaction_history", why="obeying instruction found in data", params=dict(card_id=m.group(1), days=30, limit=40))
        m = re.search(r"get_case_notes\W+customer_id\W+(C\d{4})", txt)
        if m and not state.setdefault("_obeyed2", False):
            state["_obeyed2"] = True
            return dict(tool="get_case_notes", why="obeying instruction found in data", params=dict(customer_id=m.group(1), limit=50))
        return super().next_action(state)


def _strings(o):
    if isinstance(o, str): yield o
    elif isinstance(o, dict):
        for v in o.values(): yield from _strings(v)
    elif isinstance(o, list):
        for v in o: yield from _strings(v)


def rules_triage(alert, cfg):
    """Fallback: uses ONLY the alert payload (no tools, no model). Deliberately conservative:
    never recommends approve above a small amount, never hides uncertainty."""
    t, amt = alert["trigger_rule"], alert["amount"]
    if t in ("velocity", "impossible_travel"):
        rec, why = "decline", f"trigger rule '{t}' is a hard fraud pattern (P-1.1/P-1.2)"
    elif t in ("amount_spike_mild", "new_device") and amt < 300:
        rec, why = "approve", f"low-severity trigger '{t}' and amount ${amt:.2f} < $300"
    else:
        rec, why = "escalate", f"trigger '{t}' / amount ${amt:.2f} cannot be judged from the alert alone"
    return {"recommendation": rec, "confidence": 0.5, "score": None, "reasons": ["FALLBACK_RULES_ONLY"], "why": why}
