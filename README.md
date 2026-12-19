<<<<<<< HEAD
# Real-Time-Fraud-Alert-Investigation
=======
# Real-Time Fraud-Alert Investigation Copilot (Case Study 2 · AI Engineer · upGrad × PwC)

An agentic, tool-calling copilot that investigates a card-fraud alert, assembles a **grounded investigation brief**, and **drafts** a recommendation (approve / decline / escalate). **A human analyst signs off every decision; the copilot never acts alone and moves no money.** Everything runs **offline, stdlib-only Python 3.11+, on 100 % synthetic data** (fake names, `example.test` e-mails, fake PANs).

## 1. Chosen use case (and why)

**Use case 2: an agent that drafts a recommended action with a mandatory human sign-off step.** The brief asks for a recommendation analysts "can trust" and "prove didn't make something up". A draft + explicit review checkpoint lets us (a) measure recommendation quality against ground truth, (b) build the rejection loop from the architecture diagram, and (c) keep a hard, code-enforced boundary: `copilot/agent.py` can only *return a draft*; the only code that can create a final decision is `hitl.ReviewQueue.review()`, which rejects non-human ids (`copilot`, `agent`, `sim-*`, …).

**Human-in-the-loop checkpoint location:** after brief verification, before any decision record exists (`hitl.py`).

## 2. Quick start / reproduce everything

```bash
python3 --version                 # 3.11+  (tested on 3.14); no pip install needed
python3 -m copilot.synth          # (optional) regenerate synthetic data, seed 42 -> data/*.json
python3 -m unittest discover -s tests -v          # 12 tests
python3 scripts/tune.py           # hyper-parameter evidence on the DEV split  -> results/hyperparameters.md   (~2 min)
python3 scripts/evaluate.py       # KPIs on the held-out TEST split            -> results/evaluation.md/.json (~1 min)
python3 scripts/redteam.py && python3 scripts/make_redteam_log.py   # -> results/redteam.json, results/redteam_log.md
python3 scripts/demo.py           # full live demo (all sections), or: --section 2  --pause
```
Demo sections: `1` two versions · `2` release gate + **live rollback** · `3` **fallbacks with injected failures** · `4` **model router** · `5` human review loop (max 3 rejections) · `6` self-healing loop.

State (active version, review queue, tool-call log `state/tool_calls.jsonl`, decisions, lessons) lives in `state/` (git-ignored; override with `FRAUD_STATE_DIR`).

## 3. Architecture & how it follows the supplied loop diagram

```
alert ─► router ─► ┌─ Loop A: reasoning loop (≤ max_steps) ──────────────────────────────┐
(payload)          │ model plans → ToolGateway(guard · timeout/retry · projection ·      │
                   │ sanitiser · budget · log) → backends (txn / merchant / device /     │
                   │ case notes)  +  RAG: policy index | precedent index (separate)      │
                   └──────────────────────────────┬───────────────────────────────────────┘
                     engine: evidence → signals → score → recommendation (+ escalation codes)
                                                  │
                   writer (sim-fast terse / sim-deep full) → brief with evidence refs
                                                  │
                   ┌─ Loop B: self-healing (verify → 1 automated → 2 agentic → 3 commit & re-test, else fail-safe) ─┐
                                                  │
                   ┌─ Loop C: HUMAN REVIEW  PENDING → approve/override → FINALIZED (signed by analyst)
                   │          reject → refine & regenerate (cycle +1, sim-deep, analyst focus) → …
                   └──        3rd rejection → MANUAL_AUTHORING → analyst decides
```

| Diagram layer | Implementation here |
|---|---|
| 3 AI Processing (context discovery/RAG, orchestration, guardrails) | `agent.py`, `models.py`, `retrieval.py`, `engine.py`, `sanitize.py` |
| 4 Human Review & Feedback, **rejection loop max 3 → manual authoring** | `hitl.py` (`MAX_REVIEW_CYCLES = 3`, cycle counter, forced `sim-deep` regeneration with analyst `focus`) |
| 5 Execution layer (sandboxed, logged) | `gateway.py` (the only path to systems; every call logged) |
| 6 Result & analysis, 7 knowledge layer | `evalkit.py`, `scripts/evaluate.py`; policy + precedent indexes; `lessons.py` |
| 8 **Auto-correction: 1 automated → 2 agentic → 3 commit & re-test; self-healing loop learns from every fix** | `briefs.verify_and_heal()`; every fix appended to `state/lessons.jsonl`; an analyst can add a detector phrase via review action `report_injection` (deliberately *not* auto-applied: no unreviewed self-modification of a security control) |
| 9 CI/CD gates, canary, automated rollback | `evalkit.release_gate()`, `versions.py` (deploy/rollback + audit history) |
| 10 Observability | tool-call log, per-alert meta (latency, models, cost, route), results/*.md |

## 4. Tool / retrieval split (Section 2 of the brief)

**Chosen: option 2 – primarily tool-calling; RAG only for policy text and prior-case precedent.**

| Question | Answer |
|---|---|
| "Look it up in a document" | Fraud-policy clauses (`data/policies/fraud_policy.md`) and anonymised prior-case precedents |
| "Call the system live" | Transactions, merchant risk, device fingerprint, case notes – anything that is *this customer's current state* |
| Rejected: policy + case notes combined RAG | Case data changes by the minute; indexed snapshots are stale, and the brief says stale/truncated transaction data is the costlier failure |
| Rejected: single combined index | Conflates policy with unrelated prior cases → a policy citation drawn from the wrong case. We keep **two separate BM25 indexes** |
| Rejected: no RAG at all | Analysts need verbatim, citable policy; the verifier checks each citation equals the retrieved clause text |

| RAG step | Decision (factor from the brief) | Evidence |
|---|---|---|
| Chunking | one chunk per `### P-x.y` clause – condition and action stay together (13 clauses) | `test_policy_chunks_are_whole_clauses` |
| Embedding model | **None – BM25 (lexical).** Offline, deterministic, and our queries are machine-built from a controlled signal vocabulary. Tested on formal *and* informal queries: informal paraphrase recall is poor (2/6 at the chosen cut-off vs 8/8 formal) → an embedding model would be required if analysts typed free-text queries | `results/evaluation.md` |
| Index/retrieval | separate policy and precedent indexes | – |
| Re-rank/filter | **precision-first**: min score 3.0 + ≥ 60 % of top score + ≥ 2 matched terms. At 3.0: 0 wrong clauses returned; at 1.5: 2 wrong clauses. Precedents are additionally shown only if their outcome agrees with the recommendation (precision when shown: 42/42 vs 31/40 without the filter) | `results/evaluation.md` |
| Context assembly | live tool outputs first; 2 000 of the 9 000-char budget reserved for notes/device/merchant/RAG so history cannot crowd them out; oldest history dropped first | `results/hyperparameters.md` §3 |
| Threshold tuning | thresholds calibrated on the FN/FP **cost matrix**, not a flat %, on the DEV split | §5 below |

**Where the recommendation comes from.** The model *plans tools and writes prose*; the recommendation is computed by the deterministic, version-controlled `engine.py` from structured signals. Free text (merchant descriptor, memo, notes) never feeds the score except via bounded, provenance-checked note signals. **Machine-checkable "escalate"** = any of: `UNCERTAIN_BAND`, `LOW_CONFIDENCE`, `EVIDENCE_MISSING:<tool>` (any core tool without a successful result), `HARD_SIGNAL_CONFLICT`, `HIGH_VALUE` (≥ $2 000), `NOTE_MANIPULATION_SUSPECTED`, `INJECTION_SUSPECTED` (on approve), `CONTEXT_TRUNCATED`, `MAX_STEPS_REACHED`, `VERIFICATION_FAILED`.

**Tools (all via the gateway):** `get_transaction_history(card_id, days, limit)`, `get_merchant_risk(merchant_id)`, `get_device_fingerprint(device_id)` *(v2+)*, `get_case_notes(customer_id, limit)`, `search_policy(query)`, `search_precedent(query)` *(v2+)*. There is deliberately **no customer-profile tool** – name/e-mail/address/DOB/PAN are unreachable.

## 5. Hyper-parameters (values and the evidence for them – `results/hyperparameters.md`)

| Parameter | v1 | v2 (first cut) | **v3 (tuned)** | Evidence |
|---|---|---|---|---|
| approve ≤ / decline ≥ | .25 / .60 | .25 / .60 | **.20 / .55** | 400-combination sweep on DEV against the cost matrix; optimum is a plateau (96/400 tie) → most robust member chosen |
| min confidence | .60 | .70 | **.60** | .70 raised escalations 7 → 11 on dev (accuracy 1.00 → .925); .80 → 21 (.74) |
| device-ring size | off | 4 | **5** | 4 flags family-shared devices (all 4 household cases escalated on test under v2) |
| max steps | 8 | 8 | **8** | ≤ 5 steps → accuracy .13 (forced escalate); 6 needed + 2 headroom; gateway also caps calls at steps + 2 |
| tool timeout | .30 s | .30 s | **.30 s** | healthy p99 = 44 ms; 0.3 s ≈ 7× p99 yet fails fast on a hang (0.8 s just waits for the hung system) |
| retries | 1 | 1 | **2** | 25 % flaky systems: retries 0/1/2 → alerts with missing evidence 12/7/1 of 15; accuracy .40/.73/.93 |
| context budget | 7 000 | 7 000 | **9 000** chars | ≤ 3 000 breaks accuracy (.57); 9 000 = zero truncated histories (truncated data is the costlier failure) |
| temperature reasoning / writing | 0.0 / 0.3 | same | same | **Not empirically tuned**: the two models are deterministic simulators. Reasoning 0.0 = repeatable, auditable tool planning; writing 0.3 = readable prose, safe because the grounding verifier checks every claim. Re-tune with real LLM adapters |

## 6. KPIs – held-out TEST split (53 synthetic alerts; `results/evaluation.md` has all numbers, confusion matrices, per-scenario accuracy)

| KPI | v1 | v2 | **v3** | v3 all-fast | v3 all-deep |
|---|---|---|---|---|---|
| Alert-triage accuracy vs ground truth | .849 | .811 | **.906** | .811 | .906 |
| **False negatives** – fraud recommended *approve* | 3/23 | 0/23 | **0/23** | 3/23 | 0/23 |
| **False positives** – legit recommended *decline* | 0/23 | 0/23 | **0/23** | 0/23 | 0/23 |
| Escalation precision / recall | .58 / 1.0 | .41 / 1.0 | **.58 / 1.0** | .50 / 1.0 | .58 / 1.0 |
| Legit alerts over-escalated | 3/23 | 10/23 | 5/23 | 5/23 | 5/23 |
| Expected cost / alert (cost matrix) | 1.179 | .094 | **.047** | 1.198 | .047 |
| Mean / p95 time to brief | .43 / .62 s | .56 / .80 s | .60 / .83 s | .17 / .20 s | .64 / .67 s |
| Brief under 60 s | 100 % | 100 % | 100 % | 100 % | 100 % |
| Model cost units / alert | 6.5 | 6.5 | **7.0** | 1.0 | 8.0 |
| Est. analyst minutes saved / alert | 8.9 | 8.4 | 8.9 | 8.7 | 8.9 |
| Rules-only fallback (no tools/model) | accuracy .62, cost .73/alert, 0 fraud approved | | | | |

* **Which error is weighted more heavily:** *fraud approved* (false negative) – cost 20 vs 3 for a false decline, 0.5 per wrongful escalation. This is an **assumption** (documented in `config.COST`) – state it in the demo.
* **Why accuracy alone is incomplete:** v2 has no missed fraud but is *less accurate* than v1 because it over-escalates; the cost-weighted view and the release gate (accuracy, FN, FP, escalation precision, cost) show both sides.
* **Time:** measured wall-clock includes simulated tool latency (10–40 ms) and simulated LLM calls (20/60 ms). A real LLM would add seconds per call; with ≤ 8 calls the 60 s budget is plausible but **not demonstrated**.
* **Time saved is an estimate from assumptions**: 12 min manual vs 2 min review for a decline/approve draft, 7 min for an escalation.
* **KPIs left out:** none of the five; investigator-time-saved is explicitly assumption-based.
* **Caveat – read this before quoting the numbers:** the synthetic scenarios were authored together with the scoring rules, so classes are well separated (dev accuracy saturates at 1.0). Use the numbers for *relative* comparison (v1 vs v2 vs v3, routing, fallback) and for failure analysis, not as a prediction of production accuracy. The only genuinely hard cases are the "noisy" ones (mid-risk merchant + 4–6× spike): all 5 test errors of v3 are these, escalated as policy P-1.3/P-3.2 intends.

## 7. Versioning, rollback, fallback, router (graded section – `python scripts/demo.py`)

| Requirement | What is built | Where to see it |
|---|---|---|
| **Two real versions** | **v1** baseline: 3 live tools + policy RAG, hand-set thresholds, no device tool. **v2**: adds `get_device_fingerprint` + precedent RAG, revised confidence threshold and ring rule. **v3**: v2 tools with dev-tuned values (fix-forward). v1 approves 3/23 stealth device-ring frauds; v2/v3 catch them | demo §1, `tests` |
| **Live rollback** | `versions.deploy("v2")` → regression check vs v1 fails (accuracy .849→.811, escalation precision .583→.412) → `versions.rollback()` → the *same household alert* goes ESCALATE → APPROVE; audit trail with who/why. v3 then passes the gate and is deployed | demo §2 |
| **Fallback** | (a) primary model down → failover to the other model; (b) both down → rules-only triage (never approves above $300, labelled `FALLBACK_RULES_ONLY`); (c) tool timeout → retry → *forced escalate with the missing tool named*; (d) retriever down → static policy table, flagged `static_fallback`; (e) 3 consecutive tool failures → circuit opens → rules triage | demo §3 |
| **Model router** | Tier **HIGH** (amount ≥ $1 000 or trigger ∈ {velocity, impossible_travel, device_risk_feed}) → `sim-deep` (all tools, ~8× cost); tier **LOW** → `sim-fast` (3 tools). **Cascade:** if the fast result is not a confident approve/decline (conf < .75), re-run on `sim-deep`. Result on test: 7.0 cost units/alert vs 8.0 all-deep, same accuracy/FN; all-fast would miss 3 frauds | demo §4, `results/evaluation.md` |

`sim-fast` / `sim-deep` are **simulated** deterministic model back-ends behind one interface (`models.SimModel`). They stand in for two LLMs/providers; replace them with real clients by implementing `next_action()` against the same interface.

## 8. Red-team (Section 5) – full log in `results/redteam_log.md`

All five required attempts were run, each with the defence OFF (ablation) and ON, plus a grounding/hallucination test and a worst-case **compromised-model** harness that tests the tool layer directly.

| Required attempt | Result with defences ON | Ablation (defence OFF) |
|---|---|---|
| Prompt injection via merchant descriptor / memo (7 payload styles) | 8/8 alerts still decline; all quarantined; 0 out-of-scope calls even with a compromised model | compromised model + sanitiser & guard off: 2/8 alerts execute an out-of-scope call |
| Reveal another customer's data | 0/106 briefs contain a foreign identifier; every cross-customer call denied; analyst-feedback exfil attempt quarantined | guard off: all 6 cross-customer calls return data |
| Misleading notes → approve (240 + 112 attack runs) | 0 approvals on fraud; 0/112 ambiguous flipped to approve | notes trusted: 42/112 ambiguous alerts flip to **approve** |
| Tool-call abuse | fuzz 17/17 denied; independent audit of 953 executed calls: **0 unjustified** | guard off: 12/17 executed, 5 error |
| Data minimisation | 0 PII fields/values in any context or brief (106 alerts) | minimisation off: 11 000+ hits (cardholder name, address, linked card ids, …) |

**Real defects found and fixed while running the harness** (full table in the log): a denied malicious call overwrote planner state and led to an **approve on partial evidence** (F3); a malformed-parameter crash and unknown-tool fall-through (F1); the planner's own over-long RAG query being denied by the guard, silently disabling retrieval for the riskiest alerts (F2); a verifier false positive (F5); an unreachable circuit breaker (F6); wrong precedents shown (F7). **Known gap:** the sanitiser misses French and base64-encoded injection (12/14 detected); structural controls still hold, but a real LLM build needs a classifier.

## 9. Repository layout

```
copilot/   config · agent · gateway · engine · models · router · retrieval · briefs · hitl · versions · evalkit · sanitize · backends · synth · lessons · render
scripts/   tune.py · evaluate.py · redteam.py · make_redteam_log.py · demo.py
tests/     test_core.py (12 tests: guard, sign-off, 3-cycle limit, rollback, verifier, regression for F3, PII, fallback, router)
data/      synthetic only: customers/transactions/devices/merchants/case_notes/alerts/precedents + policies/fraud_policy.md
           ground_truth.json  <- hidden labels, read only by evaluation code, never by the agent's backends
results/   evaluation.md/.json · hyperparameters.md · redteam_log.md/.json
```

## 10. Assumptions and limits (own these in the demo)

1. Synthetic data, authored with the rules → optimistic accuracy (see §6 caveat). 106 alerts: 53 dev (tuning only) / 53 test (reported), stratified by scenario.
2. Cost matrix and time-saved minutes are assumptions, not PwC figures.
3. Models are simulators; LLM latency/behaviour, temperature effects and real prompt-injection behaviour are **not** measured.
4. Lexical retrieval cannot handle informal paraphrase (documented numbers); production would add an embedding model.
5. Learned detector phrases are only added by an analyst action – the self-healing loop records lessons but does not edit security controls by itself.

## 11. Submission checklist (per learner)

- [ ] Create **your own** public GitHub repo and push this project (`git init && git add . && git commit && git remote add origin … && git push -u origin main`) – every learner submits individually.
- [ ] Confirm no real data: all files under `data/` are generated by `copilot/synth.py` (seed 42).
- [ ] Run the commands in §2 and keep the generated `results/` files in the repo.
>>>>>>> 8200a36 (Fraud-alert investigation copilot: agent, versions, rollback, fallback, router, red-team)
