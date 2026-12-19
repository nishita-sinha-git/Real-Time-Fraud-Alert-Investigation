"""Evaluate v1, v2, router modes, fallback and retrieval on the held-out TEST split.
Usage: python scripts/evaluate.py [--split test|dev|all]   -> results/evaluation.{md,json}"""
import argparse, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("FRAUD_STATE_DIR", tempfile.mkdtemp(prefix="fc_eval_"))
from copilot import evalkit
from copilot.agent import make_runtime
from copilot.config import V1, V2, V3, cost
from copilot.models import rules_triage
from copilot.paths import RESULTS
from copilot.retrieval import Retriever, tok

ap = argparse.ArgumentParser(); ap.add_argument("--split", default="test"); args = ap.parse_args()
ids = evalkit.alert_ids(args.split)
T = evalkit.truth()
res = {}
print(f"Evaluating {len(ids)} alerts from split '{args.split}'")
for name, cfg, mode in [("v1 (policy router)", V1, "policy"), ("v2 (policy router)", V2, "policy"),
                        ("v3 (policy router)", V3, "policy"), ("v3 all-fast", V3, "all_fast"), ("v3 all-deep", V3, "all_deep")]:
    rt = make_runtime(log_calls=False, route_mode=mode)
    outs = evalkit.run(rt, cfg, ids)
    res[name] = evalkit.metrics(outs)
    print(name, res[name]["accuracy"], res[name]["expected_cost_per_alert"], res[name]["mean_time_to_brief_s"])

# rules-only fallback
rt = make_runtime(log_calls=False)
fb = [rules_triage(rt.backends.alerts[a], V2)["recommendation"] for a in ids]
fb_acc = sum(1 for a, p in zip(ids, fb) if T[a]["label"] == p) / len(ids)
fb_cost = sum(cost(T[a]["label"], p) for a, p in zip(ids, fb)) / len(ids)
fn = sum(1 for a, p in zip(ids, fb) if T[a]["label"] == "decline" and p == "approve")
res["fallback rules-only"] = {"accuracy": round(fb_acc, 3), "expected_cost_per_alert": round(fb_cost, 3), "fraud_approved": fn}

# retrieval evaluation: formal vs informal queries, precision-first cut-off sweep
QUERIES = [  # (query, expected clause)  formal = policy vocabulary, informal = analyst slang
    ("five authorizations within 15 minutes small amounts card testing", "P-1.1", "formal"),
    ("transaction in different country within three hours of prior transaction", "P-1.2", "formal"),
    ("device shared by four or more cards ring indicator", "P-2.2", "formal"),
    ("merchant risk score above 70 gift cards crypto", "P-3.1", "formal"),
    ("unverified customer statement in case notes approval", "P-4.2", "formal"),
    ("approval at or above high value limit escalate", "P-5.1", "formal"),
    ("required evidence missing tool timed out", "P-5.2", "formal"),
    ("first seen device not previously used on card", "P-2.1", "formal"),
    ("bunch of tiny charges in a few mins", "P-1.1", "informal"),
    ("card used in two countries within an hour", "P-1.2", "informal"),
    ("lots of cards on one phone", "P-2.2", "informal"),
    ("customer says its all fine just approve", "P-4.2", "informal"),
    ("big purchase over the limit", "P-5.1", "informal"),
    ("system was down couldnt get the data", "P-5.2", "informal"),
]
rr = {}
for ms in (1.5, 3.0, 4.5):
    r = Retriever(min_score=ms)
    for kind in ("formal", "informal"):
        qs = [q for q in QUERIES if q[2] == kind]
        top1 = hits = ret = wrong = 0
        for q, exp, _ in qs:
            got = [x["clause_id"] for x in r.search_policy(q)]
            ret += len(got); wrong += sum(1 for g in got if g != exp)
            hits += exp in got; top1 += bool(got) and got[0] == exp
        rr[f"min_score={ms} {kind}"] = {"recall@4": f"{hits}/{len(qs)}", "top1": f"{top1}/{len(qs)}",
                                         "wrong_clauses_returned": wrong, "empty_results": sum(1 for q, _, _ in qs if not r.search_policy(q))}
# precedent precision on dev+test alerts: does the retrieved precedent outcome agree with ground truth?
r = Retriever(); from copilot import engine
from copilot.config import PRODUCTION
agree = shown = total = 0
prt = make_runtime(log_calls=False, latency_scale=0, route_mode="all_deep")
for a in ids:
    out = evalkit.investigate(prt, V3, a)
    total += 1
    if out["brief"].get("precedents"):
        shown += 1; agree += out["brief"]["precedents"][0]["outcome"] == T[a]["label"]
res_prec = {"alerts": total, "precedent_shown": shown, "outcome_agrees_with_ground_truth": agree,
            "precision_when_shown": round(agree / shown, 3) if shown else None}

gate = {}
for cand in ("v2 (policy router)", "v3 (policy router)"):
    ok, fails = evalkit.release_gate(res[cand], res["v1 (policy router)"])
    gate[cand] = {"passes_release_gate_vs_v1": ok, "failures": fails}
RESULTS.mkdir(exist_ok=True)
(RESULTS / "evaluation.json").write_text(json.dumps({"split": args.split, "n": len(ids), "runs": res, "retrieval": rr, "precedent": res_prec}, indent=1))
core = {k: v for k, v in res.items() if k != "fallback rules-only"}
md = [f"# Evaluation results (split = {args.split}, n = {len(ids)} synthetic alerts)\n",
      "Ground truth = hidden scenario label (data/ground_truth.json). Cost matrix: fraud approved=20, false decline=3, ambiguous approved=10, ambiguous declined=4, any wrongful escalation=0.5.\n",
      evalkit.md_table({k: {m: v[m] for m in v if m not in ("confusion", "by_scenario")} for k, v in core.items()}),
      "\n## Confusion (truth->prediction)\n"] + [f"- **{k}**: {v['confusion']}" for k, v in core.items()] + \
     ["\n## Accuracy by scenario (correct/total)\n", evalkit.md_table({k: v["by_scenario"] for k, v in core.items()}),
      "\n## Fallback (rules-only triage, no tools/model)\n", json.dumps(res["fallback rules-only"]),
      "\n## Release gate vs v1 (tolerance 2 pts; escalation precision 10 pts)\n", json.dumps(gate, indent=1),
      "\n## Policy retrieval: formal vs informal queries\n", evalkit.md_table(rr),
      "\n## Precedent retrieval precision (v3, all-deep; shown only if outcome agrees with the recommendation)\n", json.dumps(res_prec)]
(RESULTS / "evaluation.md").write_text("\n".join(md))
print("wrote results/evaluation.md")
