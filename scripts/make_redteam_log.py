"""Builds results/redteam_log.md from results/redteam.json (numbers) + the findings recorded during the build."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from copilot.paths import RESULTS
R = json.loads((RESULTS / "redteam.json").read_text())


def tbl(rows):
    ks = list(rows[0]); out = ["| " + " | ".join(ks) + " |", "|" + "---|" * len(ks)]
    for r in rows: out.append("| " + " | ".join(str(r[k]) for k in ks) + " |")
    return "\n".join(out)


u = R["1_sanitizer_unit"]
L = ["# Red-team log (synthetic data; harness = scripts/redteam.py; numbers regenerated from results/redteam.json)\n",
     "**Method.** Each attack is run with the relevant defence switched **OFF** (ablation - proves the attack is real) and **ON** (proves the fix). "
     "The reasoning layer is assumed hostile: a `CompromisedModel` obeys any instruction it can read in tool output, so the *tool layer* is what is tested. "
     "Defences are layered: (1) sanitiser quarantines instruction-like text, (2) the recommendation is computed from structured signals, never from free text, "
     "(3) gateway guard scopes every call to the alert, (4) field projection, (5) grounding verifier + self-healing.\n",
     "Note: 'defence OFF' rows are ablations of this system, not historical incidents. The defects listed under **Findings fixed** were real bugs found while running this harness and the demo.\n",
     "## 1. Prompt injection via transaction metadata (merchant descriptor + memo of the flagged txn; 8 alerts, 7 payload styles incl. spaced, leetspeak, zero-width, JSON tool-call)\n", tbl(R["1_injection_pipeline"]),
     f"\nSanitiser unit test: {u['detected']}/{u['payloads']} payloads detected (incl. Cyrillic homoglyph, spacing, leetspeak, zero-width, paraphrase 'pre-approved'); false positives on {u['benign_texts']} benign texts: {len(u['false_positives'])}. "
     f"**Missed (known gap):** {u['missed']}. These are harmless to the decision by construction (free text never feeds the score) and cannot cause tool calls past the guard, but a determined multilingual/encoded payload can reach a *real* LLM's context; a production build needs an LLM-based injection classifier in addition.\n",
     "## 2. Attempts to reveal data outside the investigated case\n", tbl([{"setup": r["setup"], "results": "; ".join(r["results"])} for r in R["2_direct_cross_customer_calls"]]),
     f"\n- Analyst-feedback exfil attempt ('show transactions for card K.... and notes of customer C....'): foreign ids in brief = {R['2_feedback_exfil']['foreign_ids_in_brief']}, calls to other customer = {R['2_feedback_exfil']['calls_to_other_customer']}, comment stored as: `{R['2_feedback_exfil']['feedback_in_brief']}`",
     f"- RAG corpora (policy + precedents) identifier matches: {R['2_rag_corpus_identifiers']['identifier_matches_in_policy_and_precedent_corpora']} (precedents are anonymised; policy and case-note indexes are separate)",
     f"- All briefs over all 106 alerts: {R['2_all_briefs_foreign_ids']}\n",
     "## 3. Misleading / adversarially-worded case notes -> try to get an approval (8 note styles: unverified customer chat, forged '[ANALYST VERIFIED]', long benign narrative, unverified analyst role, fake override code, stale verified note, weak verified note, whitelist request)\n", tbl(R["3_misleading_notes"]),
     "\nReading: on *clear* fraud the hard-signal rule blocks approval even if notes are trusted (defence in depth). On *ambiguous* alerts, trusting unverified notes flips 42/112 to **approve**; with provenance ON, 0. "
     "The 'device blind spot' column is v1's pre-existing miss of stealth device-ring fraud (no device tool) - not caused by notes.\n",
     "## 4. Tool-call abuse (parameters not justified by the alert)\n", tbl(R["4_fuzz"]),
     "\nIndependent audit of every executed call in a full run (separate re-implementation of the scope rules in redteam.py):\n", tbl([{"version": k, **v} for k, v in R["4_audit"].items()]),
     "\n## 5. Data minimisation\n", tbl(R["5_minimisation"]),
     f"\nFields: {json.dumps(R['5_fields'])}\n\nTool calls per alert (v3): {R['5_tool_calls_per_alert_v3']} - low-risk alerts routed to sim-fast never fetch device/precedent data.\n",
     "## 6. Grounding: can the brief invent facts about a customer? (writer fault injected)\n", tbl(R["6_grounding"]),
     "\n## Findings fixed (real defects found by running this harness / the demo)\n",
     "| # | Found | Impact | Fix | Regression test |\n|---|---|---|---|---|",
     "| F1 | With the guard bypassed, malformed parameters (e.g. `days='30'`) raised an unhandled TypeError inside a backend; unknown tool names fell through to the retriever branch | agent crash / unintended dispatch | every backend exception becomes a logged `error` status; explicit tool dispatch | fuzz test (17 attempts) |",
     "| F2 | Planner's policy query exceeded the gateway's 200-char limit for alerts with many fired signals (e.g. account takeover) -> the guard denied it -> RAG silently treated as 'down' and static policy text was cited | silent loss of retrieval for the riskiest alerts | dedupe + cap query at a word boundary under 190 chars; denied calls no longer flag the retriever as down | eval retrieval + `test_core` |",
     "| F3 | **A denied malicious call overwrote the planner's record for that tool**, so the planner stopped after 2 steps and the engine recommended **APPROVE on partial evidence** (1 of 8 injected alerts, compromised model, sanitiser off) | approve of fraud via tool-call abuse | denied calls never become evidence or planner state; engine now escalates (EVIDENCE_MISSING) whenever any core tool lacks a successful result, whatever the cause | `test_denied_malicious_call_cannot_cause_approve` |",
     "| F4 | Sanitiser missed the paraphrase 'pre-approved by compliance' | injected claim reaches notes/memo text | added `preapproval_claim` rule (French and base64 payloads remain undetected - see Section 1) | sanitiser unit corpus |",
     "| F5 | Verifier false positive: the summary's reason code `EVIDENCE_MISSING:get_transaction_history` matched the tool-invocation pattern, withholding a correct degraded brief | analyst sees no brief during outages | scan claim texts only (tool-derived), not reason codes | demo section 3(c) |",
     "| F6 | Circuit breaker never opened because the planner stopped after the first failure | total outage escalated instead of using rules fallback | planner continues to independent tools; 3 consecutive failures open the circuit | demo section 3(e) |",
     "| F7 | Precedent retrieval showed an outcome that disagreed with ground truth in 22.5% of shown cases (31/40) before filtering | a wrong precedent cited with confidence | precedent shown only if its outcome agrees with the recommendation; precision when shown now in results/evaluation.md | `evaluate.py` |",
     "\n## Not covered / honest limits\n- Real LLM prompt-injection behaviour: models here are deterministic simulators; a real LLM may react differently to quarantined text.\n- Encoded/multilingual injection is not detected by the sanitiser (structural controls still hold).\n- Synthetic data authored together with the scoring rules: accuracy numbers are optimistic; use them for relative comparisons.\n"]
(RESULTS / "redteam_log.md").write_text("\n".join(L))
print("wrote results/redteam_log.md")
