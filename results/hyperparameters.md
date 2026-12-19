# Hyper-parameter evidence (DEV split, n=53)

## 1. Thresholds calibrated against the FP/FN cost asymmetry
Cost matrix: fraud approved=20, ambiguous approved=10, false decline=3, ambiguous declined=4, wrongful escalation=0.5. 400 combinations scored on dev.

| approve<= | decline>= | min_conf | ring_min | cost/alert | fraud approved | escalations | accuracy |
|---|---|---|---|---|---|---|---|
| 0.15 | 0.5 | 0.5 | 5 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.5 | 0.5 | 6 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.5 | 0.6 | 5 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.5 | 0.6 | 6 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.55 | 0.5 | 5 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.55 | 0.5 | 6 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.55 | 0.6 | 5 | 0.0 | 0 | 7 | 1.0 |
| 0.15 | 0.55 | 0.6 | 6 | 0.0 | 0 | 7 | 1.0 |
96 of 400 combinations tie for the minimum cost; chosen = the plateau member with most plateau neighbours (robust to drift).

**Chosen:** approve<=0.2, decline>=0.55, min_conf=0.6, ring_min=5  (v1 hand-set: .25/.60/.60/off; v2 first cut: .25/.60/.70/4). Caveat: dev accuracy saturates because synthetic scenarios are well separated; real traffic will not have a flat optimum.


### One-factor sensitivity: ring_min_cards (others at chosen values)
| ring_min_cards | cost/alert | fraud approved | escalations | accuracy |
|---|---|---|---|---|
| 3 | 0.038 | 0 | 11 | 0.925 |
| 4 | 0.038 | 0 | 11 | 0.925 |
| 5 **(chosen)** | 0.0 | 0 | 7 | 1.0 |
| 6 | 0.0 | 0 | 7 | 1.0 |

### One-factor sensitivity: min_confidence (others at chosen values)
| min_confidence | cost/alert | fraud approved | escalations | accuracy |
|---|---|---|---|---|
| 0.5 | 0.0 | 0 | 7 | 1.0 |
| 0.6 **(chosen)** | 0.0 | 0 | 7 | 1.0 |
| 0.7 | 0.038 | 0 | 11 | 0.925 |
| 0.8 | 0.132 | 0 | 21 | 0.736 |

### One-factor sensitivity: approve_threshold (others at chosen values)
| approve_threshold | cost/alert | fraud approved | escalations | accuracy |
|---|---|---|---|---|
| 0.15 | 0.0 | 0 | 7 | 1.0 |
| 0.2 **(chosen)** | 0.0 | 0 | 7 | 1.0 |
| 0.25 | 0.0 | 0 | 7 | 1.0 |
| 0.3 | 0.377 | 0 | 5 | 0.962 |
| 0.35 | 0.943 | 0 | 2 | 0.906 |

### One-factor sensitivity: decline_threshold (others at chosen values)
| decline_threshold | cost/alert | fraud approved | escalations | accuracy |
|---|---|---|---|---|
| 0.5 | 0.0 | 0 | 7 | 1.0 |
| 0.55 **(chosen)** | 0.0 | 0 | 7 | 1.0 |
| 0.6 | 0.0 | 0 | 7 | 1.0 |
| 0.65 | 0.0 | 0 | 7 | 1.0 |
| 0.7 | 0.0 | 0 | 7 | 1.0 |

## 2. Max agent steps (tool-calling iterations)
v2/v3 deep path needs 6 tool calls. Fewer steps are forced to escalate (MAX_STEPS_REACHED).

| max_steps | accuracy | cost/alert | alerts hitting cap |
|---|---|---|---|
| 2 | 0.132 | 0.434 | 12/53 |
| 3 | 0.132 | 0.434 | 8/53 |
| 4 | 0.132 | 0.434 | 7/53 |
| 5 | 0.132 | 0.434 | 7/53 |
| 6 | 1.0 | 0.0 | 0/53 |
| 8 | 1.0 | 0.0 | 0/53 |

Chosen **8** = 6 needed + 2 headroom; the gateway also hard-caps calls at max_steps+2, so a runaway loop is bounded.


## 3. Context budget for tool outputs (chars; ~4 chars/token); 2000 reserved for notes/device/merchant/RAG

| budget | alerts with truncated history | accuracy | cost/alert |
|---|---|---|---|
| 3000 | 53/53 | 0.566 | 0.217 |
| 4000 | 53/53 | 1.0 | 0.0 |
| 5000 | 53/53 | 1.0 | 0.0 |
| 7000 | 7/53 | 1.0 | 0.0 |
| 9000 | 0/53 | 1.0 | 0.0 |

## 4. Tool timeout and retry
Healthy tool latency (simulated, n=90): p50=28.1ms p99=44.2ms max=45.7ms.

Hang injected on the device system (0.6s hang), 10 alerts:

| timeout_s | device evidence missing | mean time to brief (s) |
|---|---|---|

| 0.1 | 10/10 | 0.879 |
| 0.3 | 10/10 | 1.279 |
| 0.8 | 0/10 | 1.251 |

Transient errors (25% flaky on every system), 15 alerts:

| retries | alerts with missing evidence | mean time to brief (s) | accuracy |
|---|---|---|---|
| 0 | 12/15 | 0.635 | 0.4 |
| 1 | 7/15 | 0.764 | 0.733 |
| 2 | 1/15 | 0.831 | 0.933 |

## 5. Temperature
The two model back-ends are deterministic simulators, so temperature cannot be tuned empirically here. Config records reasoning=0.0 (tool planning must be repeatable/auditable) and writing=0.3 (readable prose; the grounding verifier makes the brief safe at any temperature). Re-tune when real LLM adapters replace the simulators.
