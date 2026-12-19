"""Model router policy (risk-tier + confidence cascade + availability fallback).

  Tier HIGH  if amount >= $1000 OR trigger_rule in {velocity, impossible_travel, device_risk_feed}
             -> sim-deep first (risk of a missed fraud outweighs model cost; needs device/RAG tools)
  Tier LOW   otherwise -> sim-fast first (cheap, ~8x cheaper)
  Cascade    if the fast model's result is not a confident approve/decline (confidence < 0.75 or
             escalate) the alert is re-run on sim-deep. Fast model never has the last word on a doubtful alert.
  Fallback   if a model is unavailable the chain moves to the other model; if both fail -> rules triage.
"""
from dataclasses import dataclass

HIGH_TRIGGERS = frozenset({"velocity", "impossible_travel", "device_risk_feed"})


@dataclass(frozen=True)
class RoutePolicy:
    high_value_usd: float = 1000.0
    cascade_min_conf: float = 0.75


def route(alert, policy: RoutePolicy = RoutePolicy(), mode="policy"):
    if mode == "all_fast":
        return {"tier": "forced", "chain": ["sim-fast", "sim-deep"], "reason": "forced sim-fast"}
    if mode == "all_deep":
        return {"tier": "forced", "chain": ["sim-deep", "sim-fast"], "reason": "forced sim-deep"}
    if alert["amount"] >= policy.high_value_usd:
        return {"tier": "HIGH", "chain": ["sim-deep", "sim-fast"], "reason": f"amount ${alert['amount']:.0f} >= ${policy.high_value_usd:.0f}"}
    if alert["trigger_rule"] in HIGH_TRIGGERS:
        return {"tier": "HIGH", "chain": ["sim-deep", "sim-fast"], "reason": f"trigger '{alert['trigger_rule']}' is high-risk"}
    return {"tier": "LOW", "chain": ["sim-fast", "sim-deep"], "reason": f"low-severity trigger '{alert['trigger_rule']}', ${alert['amount']:.0f}"}
