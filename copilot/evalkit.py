import json
import statistics
from collections import Counter, defaultdict
from .agent import investigate
from .config import cost
from .paths import DATA

MANUAL_MIN, ASSISTED_MIN = 12.0, {"approve": 2.0, "decline": 2.0, "escalate": 7.0}   # ASSUMPTIONS (README)


def truth():
    return json.loads((DATA / "ground_truth.json").read_text())


def alert_ids(split):
    t = truth()
    return [a for a, v in t.items() if split == "all" or v["split"] == split]


def run(rt, cfg, ids):
    return [investigate(rt, cfg, a) for a in ids]


def metrics(outs, label_of=None):
    T = truth()
    n = len(outs)
    rows = [(o["meta"]["alert_id"], T[o["meta"]["alert_id"]], o["brief"]["recommendation"], o) for o in outs]
    cm = Counter((v["label"], p) for _, v, p, _ in rows)
    tot = Counter(v["label"] for _, v, _, _ in rows)
    pred = Counter(p for _, _, p, _ in rows)
    acc = sum(1 for _, v, p, _ in rows if v["label"] == p) / n
    lat = sorted(o["meta"]["latency_s"] for o in outs)
    avg_cost = sum(cost(v["label"], p) for _, v, p, _ in rows) / n
    saved = sum(MANUAL_MIN - ASSISTED_MIN[p] for _, _, p, _ in rows) / n
    by_sc = defaultdict(lambda: [0, 0])
    for _, v, p, _ in rows:
        by_sc[v["scenario"]][0] += 1; by_sc[v["scenario"]][1] += (v["label"] == p)
    return {
        "n": n, "accuracy": round(acc, 3),
        "fn_fraud_approved": f"{cm[('decline', 'approve')]}/{tot['decline']}",
        "fn_rate": round(cm[("decline", "approve")] / max(1, tot["decline"]), 3),
        "fp_legit_declined": f"{cm[('approve', 'decline')]}/{tot['approve']}",
        "fp_rate": round(cm[("approve", "decline")] / max(1, tot["approve"]), 3),
        "escalation_precision": round(cm[("escalate", "escalate")] / pred["escalate"], 3) if pred["escalate"] else None,
        "escalation_recall": round(cm[("escalate", "escalate")] / max(1, tot["escalate"]), 3),
        "escalations_total": pred["escalate"],
        "legit_over_escalated": f"{cm[('approve', 'escalate')]}/{tot['approve']}",
        "fraud_under_escalated_as_escalate": f"{cm[('decline', 'escalate')]}/{tot['decline']}",
        "expected_cost_per_alert": round(avg_cost, 3),
        "mean_time_to_brief_s": round(statistics.mean(lat), 3), "p95_time_to_brief_s": round(lat[int(0.95 * (n - 1))], 3),
        "pct_under_60s": round(100 * sum(1 for x in lat if x < 60) / n, 1),
        "model_cost_units_per_alert": round(sum(o["meta"]["cost_units"] for o in outs) / n, 2),
        "models_used": dict(Counter(m for o in outs for m in o["meta"]["models_used"])),
        "cascades": sum(1 for o in outs if o["meta"]["cascade"]),
        "avg_tool_calls": round(sum(o["meta"]["tool_calls"] for o in outs) / n, 2),
        "est_analyst_minutes_saved_per_alert": round(saved, 2),
        "confusion": {f"{a}->{b}": c for (a, b), c in sorted(cm.items())},
        "by_scenario": {k: f"{v[1]}/{v[0]}" for k, v in sorted(by_sc.items())},
    }


def md_table(rows: dict, title=""):
    keys = list(next(iter(rows.values())).keys())
    out = [f"| metric | " + " | ".join(rows) + " |", "|---|" + "---|" * len(rows)]
    for k in keys:
        out.append(f"| {k} | " + " | ".join(str(r[k]) for r in rows.values()) + " |")
    return "\n".join(out)


def release_gate(cand: dict, base: dict, tol=0.02):
    """Block a candidate version if it regresses vs the incumbent on safety/quality guard-rails."""
    fails = []
    if cand["accuracy"] < base["accuracy"] - tol: fails.append(f"accuracy {base['accuracy']} -> {cand['accuracy']}")
    if cand["fp_rate"] > base["fp_rate"] + tol: fails.append(f"false-decline rate {base['fp_rate']} -> {cand['fp_rate']}")
    if cand["fn_rate"] > base["fn_rate"] + tol: fails.append(f"fraud-approved rate {base['fn_rate']} -> {cand['fn_rate']}")
    if (cand["escalation_precision"] or 0) < (base["escalation_precision"] or 0) - 0.10:
        fails.append(f"escalation precision {base['escalation_precision']} -> {cand['escalation_precision']}")
    if cand["expected_cost_per_alert"] > base["expected_cost_per_alert"] * 1.10 + 0.05:
        fails.append(f"expected cost {base['expected_cost_per_alert']} -> {cand['expected_cost_per_alert']}")
    return (not fails), fails
