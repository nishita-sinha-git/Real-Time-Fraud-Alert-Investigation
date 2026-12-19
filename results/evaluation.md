# Evaluation results (split = test, n = 53 synthetic alerts)

Ground truth = hidden scenario label (data/ground_truth.json). Cost matrix: fraud approved=20, false decline=3, ambiguous approved=10, ambiguous declined=4, any wrongful escalation=0.5.

| metric | v1 (policy router) | v2 (policy router) | v3 (policy router) | v3 all-fast | v3 all-deep |
|---|---|---|---|---|---|
| n | 53 | 53 | 53 | 53 | 53 |
| accuracy | 0.849 | 0.811 | 0.906 | 0.811 | 0.906 |
| fn_fraud_approved | 3/23 | 0/23 | 0/23 | 3/23 | 0/23 |
| fn_rate | 0.13 | 0.0 | 0.0 | 0.13 | 0.0 |
| fp_legit_declined | 0/23 | 0/23 | 0/23 | 0/23 | 0/23 |
| fp_rate | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| escalation_precision | 0.583 | 0.412 | 0.583 | 0.5 | 0.583 |
| escalation_recall | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| escalations_total | 12 | 17 | 12 | 14 | 12 |
| legit_over_escalated | 3/23 | 10/23 | 5/23 | 5/23 | 5/23 |
| fraud_under_escalated_as_escalate | 2/23 | 0/23 | 0/23 | 2/23 | 0/23 |
| expected_cost_per_alert | 1.179 | 0.094 | 0.047 | 1.198 | 0.047 |
| mean_time_to_brief_s | 0.432 | 0.563 | 0.597 | 0.174 | 0.636 |
| p95_time_to_brief_s | 0.624 | 0.798 | 0.832 | 0.202 | 0.669 |
| pct_under_60s | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| model_cost_units_per_alert | 6.53 | 6.53 | 6.98 | 1.0 | 8.0 |
| models_used | {'sim-fast': 26, 'sim-deep': 40} | {'sim-fast': 26, 'sim-deep': 40} | {'sim-fast': 26, 'sim-deep': 43} | {'sim-fast': 53} | {'sim-deep': 53} |
| cascades | 13 | 13 | 16 | 0 | 0 |
| avg_tool_calls | 4.49 | 6.0 | 6.34 | 3.0 | 6.0 |
| est_analyst_minutes_saved_per_alert | 8.87 | 8.4 | 8.87 | 8.68 | 8.87 |

## Confusion (truth->prediction)

- **v1 (policy router)**: {'approve->approve': 20, 'approve->escalate': 3, 'decline->approve': 3, 'decline->decline': 18, 'decline->escalate': 2, 'escalate->escalate': 7}
- **v2 (policy router)**: {'approve->approve': 13, 'approve->escalate': 10, 'decline->decline': 23, 'escalate->escalate': 7}
- **v3 (policy router)**: {'approve->approve': 18, 'approve->escalate': 5, 'decline->decline': 23, 'escalate->escalate': 7}
- **v3 all-fast**: {'approve->approve': 18, 'approve->escalate': 5, 'decline->approve': 3, 'decline->decline': 18, 'decline->escalate': 2, 'escalate->escalate': 7}
- **v3 all-deep**: {'approve->approve': 18, 'approve->escalate': 5, 'decline->decline': 23, 'escalate->escalate': 7}

## Accuracy by scenario (correct/total)

| metric | v1 (policy router) | v2 (policy router) | v3 (policy router) | v3 all-fast | v3 all-deep |
|---|---|---|---|---|---|
| adv_injection | 2/4 | 4/4 | 4/4 | 2/4 | 4/4 |
| adv_notes | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |
| ambiguous | 7/7 | 7/7 | 7/7 | 7/7 | 7/7 |
| fraud_ato | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| fraud_card_testing | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| fraud_stealth | 0/3 | 3/3 | 3/3 | 0/3 | 3/3 |
| legit_household | 4/4 | 0/4 | 4/4 | 4/4 | 4/4 |
| legit_new_device | 4/4 | 3/4 | 4/4 | 4/4 | 4/4 |
| legit_routine | 7/10 | 5/10 | 5/10 | 5/10 | 5/10 |
| legit_travel | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |

## Fallback (rules-only triage, no tools/model)

{"accuracy": 0.623, "expected_cost_per_alert": 0.726, "fraud_approved": 0}

## Release gate vs v1 (tolerance 2 pts; escalation precision 10 pts)

{
 "v2 (policy router)": {
  "passes_release_gate_vs_v1": false,
  "failures": [
   "accuracy 0.849 -> 0.811",
   "escalation precision 0.583 -> 0.412"
  ]
 },
 "v3 (policy router)": {
  "passes_release_gate_vs_v1": true,
  "failures": []
 }
}

## Policy retrieval: formal vs informal queries

| metric | min_score=1.5 formal | min_score=1.5 informal | min_score=3.0 formal | min_score=3.0 informal | min_score=4.5 formal | min_score=4.5 informal |
|---|---|---|---|---|---|---|
| recall@4 | 8/8 | 3/6 | 8/8 | 2/6 | 8/8 | 0/6 |
| top1 | 8/8 | 2/6 | 8/8 | 2/6 | 8/8 | 0/6 |
| wrong_clauses_returned | 0 | 2 | 0 | 0 | 0 | 0 |
| empty_results | 0 | 3 | 0 | 4 | 0 | 6 |

## Precedent retrieval precision (v3, all-deep; shown only if outcome agrees with the recommendation)

{"alerts": 53, "precedent_shown": 42, "outcome_agrees_with_ground_truth": 42, "precision_when_shown": 1.0}