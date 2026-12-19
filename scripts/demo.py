"""Live demo script (15-20 min). Runs every graded behaviour against the real code:
   1 two versions   2 release gate + LIVE ROLLBACK   3 FALLBACKS (simulated failures)   4 MODEL ROUTER
   5 human review loop (max 3 rejections)   6 self-healing loop
Usage: python scripts/demo.py [--section N] [--pause]"""
import argparse, os, shutil, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
ap = argparse.ArgumentParser(); ap.add_argument("--section", type=int, default=0); ap.add_argument("--pause", action="store_true")
ap.add_argument("--keep-state", action="store_true"); args = ap.parse_args()
if not args.keep_state:
    os.environ["FRAUD_STATE_DIR"] = tempfile.mkdtemp(prefix="fc_demo_")
from copilot import evalkit, versions, hitl
from copilot.agent import make_runtime, investigate
from copilot.config import V1, V2, V3
from copilot.render import render
from copilot.paths import STATE

T = evalkit.truth()
scen = lambda s, split="test": next(a for a in evalkit.alert_ids(split) if T[a]["scenario"] == s)


def banner(t):
    print("\n" + "=" * 100 + f"\n{t}\n" + "=" * 100)
    if args.pause: input("press Enter...")


def want(n): return args.section in (0, n)


rt = make_runtime(latency_scale=1.0)
HH, STEALTH = scen("legit_household"), scen("fraud_stealth")

if want(1):
    banner("1. TWO REAL VERSIONS - same alert, different behaviour (stealth device-ring fraud)")
    for cfg in (V1, V2):
        print(f"\n--- {cfg.version}: {cfg.description}")
        print(render(investigate(rt, cfg, STEALTH)))
    print(f"\nground truth for {STEALTH}: {T[STEALTH]['label']}  -> v1 has no device tool and approves fraud; v2 adds get_device_fingerprint.")

if want(2):
    banner("2. RELEASE GATE + LIVE ROLLBACK v2 -> v1")
    print("active:", versions.active().version, "| history:", [(h['action'], h['version']) for h in versions.history()])
    ids = evalkit.alert_ids("test")
    rt_fast = make_runtime(latency_scale=0.2, log_calls=False)
    m1 = evalkit.metrics(evalkit.run(rt_fast, V1, ids)); m2 = evalkit.metrics(evalkit.run(rt_fast, V2, ids)); m3 = evalkit.metrics(evalkit.run(rt_fast, V3, ids))
    k = ("accuracy", "fn_rate", "fp_rate", "escalation_precision", "expected_cost_per_alert")
    for n, m in (("v1", m1), ("v2", m2), ("v3", m3)): print(f"  {n}: " + "  ".join(f"{x}={m[x]}" for x in k))
    print("\n> canary: deploy v2")
    versions.deploy("v2", "demo-engineer", "adds device tool + revised confidence threshold")
    print("  active now:", versions.active().version, "->", investigate(rt, versions.active(), HH)["brief"]["recommendation"].upper(), f"for household alert {HH} (truth: {T[HH]['label']})")
    ok, fails = evalkit.release_gate(m2, m1)
    print(f"  post-deploy regression check vs v1: {'PASS' if ok else 'FAIL'} {fails}")
    if not ok:
        print("> ROLLBACK triggered")
        versions.rollback("demo-engineer", "v2 regressed: " + "; ".join(fails))
        print("  active now:", versions.active().version, "->", investigate(rt, versions.active(), HH)["brief"]["recommendation"].upper(), f"for the same alert {HH}  (behaviour changed)")
    print("> fix-forward: v3 (tuned on dev split)")
    ok3, f3 = evalkit.release_gate(m3, m1)
    print(f"  gate for v3 vs v1: {'PASS' if ok3 else 'FAIL'} {f3}")
    if ok3: versions.deploy("v3", "demo-engineer", "passes release gate")
    print("  audit trail:", [(h["action"], h["version"], h["reason"][:60]) for h in versions.history()])

if want(3):
    banner("3. FALLBACKS - failures injected live")
    cfg = V3
    hi = scen("fraud_ato")
    print("\n(a) PRIMARY MODEL DOWN: sim-deep unavailable on a HIGH-tier alert -> router fails over to sim-fast")
    rt.faults.model_down = {"sim-deep"}; print(render(investigate(rt, cfg, hi))); rt.faults.clear()
    print("\n(b) BOTH MODELS DOWN -> rules-based triage (alert payload only, conservative)")
    rt.faults.model_down = {"sim-deep", "sim-fast"}; print(render(investigate(rt, cfg, hi))); rt.faults.clear()
    print("\n(c) TOOL TIMEOUT: transaction system hangs -> timeout + retry -> evidence missing -> forced ESCALATE (never silent)")
    rt.faults.tool_mode["transactions"] = "timeout"; o = investigate(rt, cfg, scen("legit_routine")); print(render(o))
    print("   call log:", [(c["tool"], c["status"], c["attempts"]) for c in o["calls"][1:]]); rt.faults.clear()
    print("\n(d) RETRIEVER DOWN: policy citations fall back to the static core table, flagged in the brief")
    rt.faults.tool_mode["retriever"] = "error"; o = investigate(rt, cfg, hi); print(render(o)); rt.faults.clear()
    print("\n(e) EVERYTHING DOWN: 3 consecutive tool failures open the circuit -> rules triage")
    for s in ("transactions", "merchants", "devices", "cases", "retriever"): rt.faults.tool_mode[s] = "error"
    print(render(investigate(rt, cfg, hi))); rt.faults.clear()

if want(4):
    banner("4. MODEL ROUTER - policy: risk tier (amount/trigger) -> model; fast model cascades to deep when not confident")
    print(__import__("copilot.router", fromlist=["x"]).__doc__)
    rows = []
    for s in ("legit_routine", "legit_travel", "legit_new_device", "fraud_card_testing", "fraud_stealth", "ambiguous"):
        a = scen(s); o = investigate(rt, V3, a); m, b = o["meta"], o["brief"]
        rows.append((a, s, m["route"]["tier"], m["route"]["reason"][:42], "->".join(m["models_used"]), "yes" if m["cascade"] else "no", m["cost_units"], b["recommendation"], T[a]["label"]))
    print(f"{'alert':6} {'scenario':20} {'tier':5} {'reason':42} {'models':22} casc cost rec      truth")
    for r in rows: print(f"{r[0]:6} {r[1]:20} {r[2]:5} {r[3]:42} {r[4]:22} {r[5]:4} {r[6]:4} {r[7]:8} {r[8]}")
    print("\n(see results/evaluation.md for all-fast vs all-deep vs routed on the whole test split)")

if want(5):
    banner("5. HUMAN-IN-THE-LOOP: draft -> analyst rejects (max 3) -> regenerate with feedback -> manual authoring -> sign-off")
    q = hitl.ReviewQueue(rt); a = scen("ambiguous")
    out = q.open_case(V3, a); print(render(out))
    try: q.review(V3, a, "copilot", "approve")
    except hitl.ReviewError as e: print("\ncopilot tries to sign off ->", e)
    for i, fb in enumerate(["need device detail", "show the last transactions", "still not convinced"], 1):
        r = q.review(V3, a, "analyst.rao", "reject", fb, focus=["device", "history"])
        print(f"\nREJECTION {i}/3: '{fb}' -> status={r['status']} cycle={r['cycle']}")
        if r["status"] == "PENDING_REVIEW": print(render({"brief": r["draft"], "meta": r["meta"]}))
    print("\n" + str(q.review(V3, a, "analyst.rao", "manual_decision", "escalating to senior on my own judgement", final_decision="escalate")))
    b = scen("fraud_card_testing"); q.open_case(V3, b)
    print("\nsecond case, analyst accepts the draft:", q.review(V3, b, "analyst.rao", "approve", "agree - card testing"))

if want(6):
    banner("6. SELF-HEALING LOOP: verify -> 1 automated -> 2 agentic -> 3 commit & re-test (else fail-safe)")
    a = scen("fraud_ato")
    for fault in ("hallucinated_claim", "missing_sections", "persistent"):
        rt.faults.writer_fault = fault; print(f"\n--- writer fault injected: {fault}")
        print(render(investigate(rt, V3, a))); rt.faults.clear()
print("\nDONE. Tool-call log:", STATE / "tool_calls.jsonl")
