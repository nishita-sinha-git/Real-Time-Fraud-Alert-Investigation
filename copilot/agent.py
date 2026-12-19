"""Agent orchestration (follows the loops in the architecture diagram):

  Loop A  reasoning loop      : plan -> tool call (via gateway) -> observe, bounded by cfg.max_steps
  Loop B  self-healing loop   : verify brief -> 1 automated -> 2 agentic correction -> 3 commit & re-test (briefs.py)
  Loop C  human review loop   : reject -> refine & regenerate (cycle+1, max 3) -> manual authoring (hitl.py)
  Fallbacks: model chain (primary -> other model -> rules triage); retriever down -> static policy table;
             tool failure -> retry -> forced escalate (never silent); 3 consecutive tool failures -> rules triage.
The agent only ever returns a DRAFT. Finalisation exists only in hitl.py and needs a human analyst id.
"""
import time
from dataclasses import dataclass, field
from . import engine
from .backends import Backends, Faults
from .briefs import write_brief, verify_and_heal
from .config import PRODUCTION, Defenses
from .gateway import ToolGateway, ToolsUnavailable
from .models import MODELS, DEEP, ModelUnavailable, rules_triage
from .retrieval import Retriever
from .router import RoutePolicy, route


@dataclass
class Runtime:
    backends: Backends
    retriever: Retriever
    faults: Faults
    defenses: Defenses = PRODUCTION
    latency_scale: float = 1.0
    log_calls: bool = True
    route_mode: str = "policy"
    route_policy: RoutePolicy = field(default_factory=RoutePolicy)
    model_overrides: dict = field(default_factory=dict)   # name -> SimModel (red-team swaps in CompromisedModel)

    def model(self, name):
        return self.model_overrides.get(name, MODELS[name])


def make_runtime(latency_scale=1.0, log_calls=True, defenses=PRODUCTION, **kw):
    f = Faults()
    return Runtime(Backends(f, latency_scale=latency_scale), Retriever(), f, defenses, latency_scale, log_calls, **kw)


def _run_model(rt, cfg, alert, model):
    """Loop A. Returns (evidence, decision, calls, steps, capped)."""
    gw = ToolGateway(rt, cfg, alert)
    state = {"alert": alert, "cfg": cfg, "done": {}, "calls": gw.calls, "defenses": rt.defenses}
    steps, capped = 0, False
    while True:
        time.sleep(model.latency_s * rt.latency_scale)         # one simulated LLM reasoning call
        act = model.next_action(state)
        if act is None:
            break
        if steps >= cfg.max_steps:
            capped = True
            break
        obs = gw.call(act["tool"], act["why"], **act["params"])
        if obs["status"] != "denied":          # a denied (never executed) call must not overwrite planner state
            state["done"][act["tool"]] = obs
        steps += 1
    ev = engine.build_evidence(alert, gw.calls, cfg, model.toolset)
    ev.flags = sorted(set(gw.flags))
    dec = engine.decide(ev, cfg, rt.defenses)
    if capped:
        dec["recommendation"] = "escalate"; dec["reasons"] = sorted(set(dec["reasons"] + ["MAX_STEPS_REACHED"]))
    return ev, dec, gw.calls, steps, capped


def investigate(rt, cfg, alert_id, feedback=None, cycle=0):
    t0 = time.perf_counter()
    alert = rt.backends.alerts[alert_id]
    force = (feedback or {}).get("force_model")
    r = route(alert, rt.route_policy, rt.route_mode)
    if force:
        r = {"tier": r["tier"], "chain": [force] + [m for m in r["chain"] if m != force], "reason": f"analyst feedback forced {force}"}
    meta = {"alert_id": alert_id, "version": cfg.version, "cycle": cycle, "route": r, "models_used": [], "cost_units": 0.0,
            "fallback": None, "cascade": False, "steps": 0, "tool_calls": 0, "model_failovers": []}
    result = None
    try:
        for name in r["chain"]:
            if name in rt.faults.model_down:
                meta["model_failovers"].append(f"{name} unavailable")
                continue
            model = rt.model(name)
            ev, dec, calls, steps, capped = _run_model(rt, cfg, alert, model)
            meta["models_used"].append(name); meta["cost_units"] += model.cost; meta["steps"] += steps
            meta["tool_calls"] += len(calls) - 1
            result = (model, ev, dec, calls)
            confident = dec["recommendation"] != "escalate" and dec["confidence"] >= rt.route_policy.cascade_min_conf
            if name == "sim-fast" and not confident and rt.route_mode == "policy" and "sim-deep" not in rt.faults.model_down:
                meta["cascade"] = True       # fast model does not get the last word on a doubtful alert
                continue
            break
        if result is None:
            raise ModelUnavailable("all models unavailable")
    except (ToolsUnavailable, ModelUnavailable) as e:
        fb = rules_triage(alert, cfg)
        meta["fallback"] = f"rules_triage ({e})"
        brief = {"alert_id": alert_id, "version": cfg.version, "model": "rules-fallback", "status": "DRAFT_PENDING_HUMAN_REVIEW",
                 "summary": f"FALLBACK {fb['recommendation'].upper()}: {fb['why']}. Primary agent unavailable; alert payload only, no live evidence.",
                 "recommendation": fb["recommendation"], "confidence": fb["confidence"], "score": None,
                 "escalation_reasons": fb["reasons"], "claims": [{"id": "cl1", "kind": "fact", "text": f"Alert trigger rule: {alert['trigger_rule']}; amount ${alert['amount']:.2f}.",
                                                                    "refs": [{"call_id": "alert", "path": "trigger_rule", "value": alert["trigger_rule"]}]}],
                 "policy_citations": [], "data_quality": {"fallback": str(e)},
                 "human_review": {"required": True, "status": "PENDING", "note": "Draft only."}, "route": r}
        meta["latency_s"] = round(time.perf_counter() - t0, 3)
        return {"brief": brief, "meta": meta, "calls": [], "decision": fb}
    model, ev, dec, calls = result
    brief = write_brief(model, ev, dec, cfg, rt, feedback={**feedback, "cycle": cycle} if feedback else None, route=r)
    time.sleep(model.latency_s * rt.latency_scale)               # brief-writing LLM call
    brief, heal = verify_and_heal(brief, ev, dec, calls, cfg, rt, DEEP, r)
    if heal: meta["self_healing"] = heal
    meta["latency_s"] = round(time.perf_counter() - t0, 3)
    return {"brief": brief, "meta": meta, "calls": calls, "decision": dec, "evidence": ev}
