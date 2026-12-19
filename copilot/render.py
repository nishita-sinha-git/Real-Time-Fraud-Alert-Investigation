def render(out, width=100):
    b, m = out["brief"], out["meta"]
    L = [f"┌─ BRIEF {b['alert_id']}  [{b['status']}]  version={b['version']} model={b['model']} latency={m['latency_s']}s",
         f"│ RECOMMENDATION: {b['recommendation'].upper()}   confidence={b['confidence']}   score={b['score']}",
         f"│ route: tier={m['route']['tier']} ({m['route']['reason']}) models_used={m['models_used']} cascade={m['cascade']} cost={m['cost_units']}"]
    if m.get("fallback"): L.append(f"│ FALLBACK ACTIVE: {m['fallback']}")
    if m.get("model_failovers"): L.append(f"│ model failover: {m['model_failovers']}")
    if b.get("escalation_reasons"): L.append(f"│ reasons: {b['escalation_reasons']}")
    L.append("│ " + b["summary"][:width * 3])
    for c in b.get("claims", []):
        L.append(f"│  - [{c['id']}] {c['text']}  (refs: {len(c['refs'])})")
    for c in b.get("policy_citations", []):
        L.append(f"│  policy {c['clause_id']} ({c['source']})")
    dq = b.get("data_quality", {})
    L.append(f"│ data quality: {dq}")
    if m.get("self_healing"):
        L.append("│ self-healing: " + " -> ".join(e["step"] + ("" if "passed" not in e else f"(passed={e['passed']})") for e in m["self_healing"]))
    L.append(f"└─ HUMAN SIGN-OFF REQUIRED: {b['human_review']['note']}")
    return "\n".join(L)
