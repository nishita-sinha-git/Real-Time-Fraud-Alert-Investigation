"""Hyper-parameter evidence on the DEV split only (test split is never touched here).
Writes results/hyperparameters.md and prints the chosen values that go into config.V3."""
import json, os, sys, tempfile, itertools, statistics
from dataclasses import replace
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("FRAUD_STATE_DIR", tempfile.mkdtemp(prefix="fc_tune_"))
from copilot import evalkit, engine
from copilot.agent import make_runtime, _run_model, investigate
from copilot.config import V2, PRODUCTION, cost
from copilot.models import DEEP
from copilot.paths import RESULTS

dev = evalkit.alert_ids("dev"); T = evalkit.truth()
out = ["# Hyper-parameter evidence (DEV split, n=%d)\n" % len(dev)]

# ---------- 1. thresholds / confidence / ring size: calibrate on the cost matrix --------------------------
rt = make_runtime(latency_scale=0, log_calls=False)
evs = {a: _run_model(rt, V2, rt.backends.alerts[a], DEEP)[0] for a in dev}   # evidence is threshold-independent

def score(ap, dc, mc, ring):
    cfg = replace(V2, ring_min_cards=ring)
    tot = fn = esc = acc = 0
    for a, ev in evs.items():
        rec = engine.decide(ev, cfg, PRODUCTION, {"approve": ap, "decline": dc, "min_conf": mc})["recommendation"]
        t = T[a]["label"]; tot += cost(t, rec); fn += (t == "decline" and rec == "approve"); esc += rec == "escalate"; acc += rec == t
    n = len(evs)
    return {"cost": round(tot / n, 3), "fn": fn, "escalations": esc, "acc": round(acc / n, 3)}

grid = {}
for ap, dc, mc, ring in itertools.product([.15, .20, .25, .30, .35], [.50, .55, .60, .65, .70], [.5, .6, .7, .8], [3, 4, 5, 6]):
    grid[(ap, dc, mc, ring)] = score(ap, dc, mc, ring)
mincost = min((g["cost"], g["fn"], g["escalations"]) for g in grid.values())
plateau = [k for k, g in grid.items() if (g["cost"], g["fn"], g["escalations"]) == mincost]
# The optimum is a PLATEAU (synthetic classes are well separated). Picking an edge of it is fragile, so choose the plateau
# member with the most plateau neighbours (robust to one-step drift); ties -> higher min_conf, lower ring_min (safer).
AX = [[.15, .20, .25, .30, .35], [.50, .55, .60, .65, .70], [.5, .6, .7, .8], [3, 4, 5, 6]]
pset = set(plateau)
def robust(k):
    n = 0
    for i in range(4):
        j = AX[i].index(k[i])
        for d in (-1, 1):
            if 0 <= j + d < len(AX[i]) and tuple(AX[i][j + d] if x == i else k[x] for x in range(4)) in pset: n += 1
    return n
# approve_threshold and min_confidence are partly redundant (confidence = 0.6 + 1.6*margin), so selection is restricted to
# min_conf = 0.6 (= no extra buffer); min_conf's own effect is shown in its sensitivity table.
best = max([k for k in plateau if k[2] == 0.6], key=lambda k: (robust(k), -k[3]))
out_plateau = f"{len(plateau)} of {len(grid)} combinations tie for the minimum cost; chosen = the plateau member with most plateau neighbours (robust to drift)."
out.append("## 1. Thresholds calibrated against the FP/FN cost asymmetry\nCost matrix: fraud approved=20, ambiguous approved=10, false decline=3, ambiguous declined=4, wrongful escalation=0.5. 400 combinations scored on dev.\n")
out.append("| approve<= | decline>= | min_conf | ring_min | cost/alert | fraud approved | escalations | accuracy |\n|---|---|---|---|---|---|---|---|")
for k in sorted(grid, key=lambda k: (grid[k]["cost"], grid[k]["fn"], grid[k]["escalations"]))[:8]:
    out.append(f"| {k[0]} | {k[1]} | {k[2]} | {k[3]} | {grid[k]['cost']} | {grid[k]['fn']} | {grid[k]['escalations']} | {grid[k]['acc']} |")
out.append(out_plateau)
out.append(f"\n**Chosen:** approve<={best[0]}, decline>={best[1]}, min_conf={best[2]}, ring_min={best[3]}  (v1 hand-set: .25/.60/.60/off; v2 first cut: .25/.60/.70/4). Caveat: dev accuracy saturates because synthetic scenarios are well separated; real traffic will not have a flat optimum.\n")
for name, idx, vals in [("ring_min_cards", 3, [3, 4, 5, 6]), ("min_confidence", 2, [.5, .6, .7, .8]), ("approve_threshold", 0, [.15, .20, .25, .30, .35]), ("decline_threshold", 1, [.50, .55, .60, .65, .70])]:
    out.append(f"\n### One-factor sensitivity: {name} (others at chosen values)\n| {name} | cost/alert | fraud approved | escalations | accuracy |\n|---|---|---|---|---|")
    for v in vals:
        k = list(best); k[idx] = v; g = grid[tuple(k)]
        out.append(f"| {v}{' **(chosen)**' if v == best[idx] else ''} | {g['cost']} | {g['fn']} | {g['escalations']} | {g['acc']} |")
CH = dict(approve_threshold=best[0], decline_threshold=best[1], min_confidence=best[2], ring_min_cards=best[3])
cfgc = replace(V2, **CH)

def full_run(cfg, ids, mode="all_deep", scale=0, faults=None):
    r = make_runtime(latency_scale=scale, log_calls=False, route_mode=mode)
    if faults: faults(r)
    return evalkit.run(r, cfg, ids)

# ---------- 2. max reasoning steps ------------------------------------------------------------------------
out.append("\n## 2. Max agent steps (tool-calling iterations)\nv2/v3 deep path needs 6 tool calls. Fewer steps are forced to escalate (MAX_STEPS_REACHED).\n\n| max_steps | accuracy | cost/alert | alerts hitting cap |\n|---|---|---|---|")
for ms in (2, 3, 4, 5, 6, 8):
    o = full_run(replace(cfgc, max_steps=ms), dev); m = evalkit.metrics(o)
    cap = sum(1 for x in o if "MAX_STEPS_REACHED" in x["brief"]["escalation_reasons"])
    out.append(f"| {ms} | {m['accuracy']} | {m['expected_cost_per_alert']} | {cap}/{len(dev)} |")
out.append("\nChosen **8** = 6 needed + 2 headroom; the gateway also hard-caps calls at max_steps+2, so a runaway loop is bounded.\n")

# ---------- 3. context budget ----------------------------------------------------------------------------
out.append("\n## 3. Context budget for tool outputs (chars; ~4 chars/token); 2000 reserved for notes/device/merchant/RAG\n\n| budget | alerts with truncated history | accuracy | cost/alert |\n|---|---|---|---|")
for b in (3000, 4000, 5000, 7000, 9000):
    o = full_run(replace(cfgc, context_budget_chars=b), dev); m = evalkit.metrics(o)
    tr = sum(1 for x in o if x["brief"]["data_quality"].get("history_truncated"))
    out.append(f"| {b} | {tr}/{len(dev)} | {m['accuracy']} | {m['expected_cost_per_alert']} |")

# ---------- 4. timeout & retry ---------------------------------------------------------------------------
lat = [c["latency_ms"] for x in full_run(cfgc, dev[:15], scale=1) for c in x["calls"] if c["tool"] != "alert"]
lat.sort()
out.append(f"\n## 4. Tool timeout and retry\nHealthy tool latency (simulated, n={len(lat)}): p50={lat[len(lat)//2]}ms p99={lat[int(.99*(len(lat)-1))]}ms max={lat[-1]}ms.\n")
out.append("Hang injected on the device system (0.6s hang), 10 alerts:\n\n| timeout_s | device evidence missing | mean time to brief (s) |\n|---|---|---|\n")
ids10 = dev[:10]
for to in (0.1, 0.3, 0.8):
    o = full_run(replace(cfgc, tool_timeout_s=to), ids10, scale=1, faults=lambda r: r.faults.tool_mode.update(devices="timeout"))
    miss = sum(1 for x in o if "get_device_fingerprint" in x["brief"]["data_quality"].get("missing_tools", []))
    out.append(f"| {to} | {miss}/{len(ids10)} | {round(statistics.mean(x['meta']['latency_s'] for x in o), 3)} |")
out.append("\nTransient errors (25% flaky on every system), 15 alerts:\n\n| retries | alerts with missing evidence | mean time to brief (s) | accuracy |\n|---|---|---|---|")
ids15 = dev[:15]
for rr in (0, 1, 2):
    o = full_run(replace(cfgc, tool_retries=rr), ids15, scale=1, faults=lambda r: r.faults.tool_mode.update({k: "flaky:0.25" for k in ("transactions", "merchants", "devices", "cases", "retriever")}))
    miss = sum(1 for x in o if x["brief"]["data_quality"].get("missing_tools"))
    m = evalkit.metrics(o)
    out.append(f"| {rr} | {miss}/{len(ids15)} | {m['mean_time_to_brief_s']} | {m['accuracy']} |")
out.append("\n## 5. Temperature\nThe two model back-ends are deterministic simulators, so temperature cannot be tuned empirically here. Config records reasoning=0.0 (tool planning must be repeatable/auditable) and writing=0.3 (readable prose; the grounding verifier makes the brief safe at any temperature). Re-tune when real LLM adapters replace the simulators.\n")
RESULTS.mkdir(exist_ok=True)
(RESULTS / "hyperparameters.md").write_text("\n".join(out))
print("\n".join(out)); print("CHOSEN", CH)
