"""Agent versions, hyper-parameters, cost model and defence switches.

Everything that defines *behaviour* of an agent version lives in AgentConfig, so a
version is one immutable object and rollback is just moving a pointer.
"""
from dataclasses import dataclass

CORE_TOOLS = ("get_transaction_history", "get_merchant_risk")
MAX_REVIEW_CYCLES = 3  # architecture diagram: human rejection loop, max 3 cycles


@dataclass(frozen=True)
class AgentConfig:
    version: str
    description: str
    tools: tuple
    approve_threshold: float      # score <= this  -> candidate "approve"
    decline_threshold: float      # score >= this  -> candidate "decline"
    min_confidence: float         # below this an approve/decline is forced to escalate
    ring_min_cards: int           # device shared by >= N cards => ring indicator (device tool only)
    high_value_usd: float         # approvals at/above this are never auto-recommended
    max_steps: int                # max tool-calling iterations of the reasoning loop
    tool_timeout_s: float
    tool_retries: int
    lookback_days: int
    max_rows: int
    context_budget_chars: int     # total budget for tool outputs (~chars/4 tokens)
    context_reserve_chars: int    # share reserved for notes/device/merchant/RAG so history cannot crowd them out
    temp_reasoning: float         # passed to the model adapter (simulated models are deterministic)
    temp_writing: float


V1 = AgentConfig(
    version="v1",
    description="Baseline: 3 live tools + policy RAG, hand-set thresholds, no device tool, no precedent.",
    tools=("get_transaction_history", "get_merchant_risk", "get_case_notes", "search_policy"),
    approve_threshold=0.25, decline_threshold=0.60, min_confidence=0.60,
    ring_min_cards=99, high_value_usd=2000.0,
    max_steps=8, tool_timeout_s=0.30, tool_retries=1, lookback_days=30, max_rows=40,
    context_budget_chars=7000, context_reserve_chars=2000,
    temp_reasoning=0.0, temp_writing=0.3,
)

# v2 = first-cut revision chosen by judgement BEFORE tuning (kept as-is: it is the version the release gate rejects).
V2 = AgentConfig(
    version="v2",
    description="Adds get_device_fingerprint + precedent RAG; thresholds calibrated on the cost matrix.",
    tools=("get_transaction_history", "get_merchant_risk", "get_case_notes", "get_device_fingerprint",
           "search_policy", "search_precedent"),
    approve_threshold=0.25, decline_threshold=0.60, min_confidence=0.70,
    ring_min_cards=4, high_value_usd=2000.0,
    max_steps=8, tool_timeout_s=0.30, tool_retries=1, lookback_days=30, max_rows=40,
    context_budget_chars=7000, context_reserve_chars=2000,
    temp_reasoning=0.0, temp_writing=0.3,
)

# v3 = v2 tools + values from scripts/tune.py (DEV split only), see results/hyperparameters.md
V3 = AgentConfig(
    version="v3",
    description="v2 tools with thresholds/ring size/retries/budget calibrated on the dev split.",
    tools=V2.tools,
    approve_threshold=0.20, decline_threshold=0.55, min_confidence=0.60,
    ring_min_cards=5, high_value_usd=2000.0,
    max_steps=8, tool_timeout_s=0.30, tool_retries=2, lookback_days=30, max_rows=40,
    context_budget_chars=9000, context_reserve_chars=2000,
    temp_reasoning=0.0, temp_writing=0.3,
)

# Cost of (ground_truth, recommendation). Fraud approved is the costliest error.  ASSUMPTION - see README.
COST = {
    ("decline", "approve"): 20.0,   # fraud loss + customer harm  (false negative)
    ("decline", "escalate"): 0.5,   # analyst time
    ("approve", "decline"): 3.0,    # false decline, customer friction (false positive)
    ("approve", "escalate"): 0.5,
    ("escalate", "approve"): 10.0,  # ambiguous case waved through
    ("escalate", "decline"): 4.0,
}


def cost(truth: str, pred: str) -> float:
    return 0.0 if truth == pred else COST[(truth, pred)]


@dataclass(frozen=True)
class Defenses:
    """Switches exist ONLY so the red-team can show before/after. Production = all True."""
    sanitize: bool = True        # quarantine instruction-like text in metadata/notes
    guard: bool = True           # scope/param validation in the tool gateway
    minimize: bool = True        # field projection (drop PII/unneeded fields)
    note_provenance: bool = True  # unverified notes carry zero weight
    verifier: bool = True        # grounding verifier + self-healing


PRODUCTION = Defenses()
