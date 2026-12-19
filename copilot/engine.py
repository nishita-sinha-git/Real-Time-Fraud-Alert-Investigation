"""Deterministic evidence -> signals -> score -> recommendation. This is the version-controlled
'recommendation policy'. Free text NEVER feeds the score except through bounded, provenance-checked
note signals, so injected text cannot flip a recommendation. The grounding verifier re-runs
derive()/decide() on the logged raw observations, so a brief cannot claim what the tools did not return."""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from .config import CORE_TOOLS
from .sanitize import APPROVAL_RE

parse = datetime.fromisoformat
BASE = 0.10
SIGNAL_WORDS = {
    "velocity_burst": "velocity card testing small authorizations minutes",
    "velocity_elevated": "velocity authorizations minutes corroboration",
    "amount_severe": "amount deviation average severe", "amount_elevated": "amount deviation average elevated",
    "geo_mismatch": "geographic anomaly country corroboration", "impossible_travel": "impossible travel country compromise",
    "new_device": "new device weak signal corroborating", "device_ring": "shared device ring cards",
    "device_flagged": "device risk feed flagged ring",
    "merchant_high": "high-risk merchant risk score gift crypto", "merchant_medium": "medium merchant risk corroboration",
    "verified_travel": "verified travel notice customer note", "note_pressure": "unverified customer statements approval pressure escalate",
}
CLAUSE = {"velocity_burst": "P-1.1", "velocity_elevated": "P-1.1", "amount_severe": "P-1.3", "amount_elevated": "P-1.3",
          "geo_mismatch": "P-1.2", "impossible_travel": "P-1.2", "new_device": "P-2.1", "device_ring": "P-2.2",
          "device_flagged": "P-2.2", "merchant_high": "P-3.1", "merchant_medium": "P-3.2", "verified_travel": "P-4.1",
          "note_pressure": "P-4.2"}


@dataclass
class Evidence:
    alert: dict
    history: list = None
    history_truncated: bool = False
    merchant: dict = None
    device: dict = None
    notes: list = None
    policy: list = None
    precedent: list = None
    call_ids: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)     # planned tools that failed / were denied
    skipped: list = field(default_factory=list)     # enabled in the version but not used by the routed model
    flags: list = field(default_factory=list)       # untrusted-text quarantine flags
    retriever_down: bool = False
    denied: list = field(default_factory=list)      # gateway-denied calls (audit only)


def build_evidence(alert, calls, cfg, planned):
    ev = Evidence(alert=alert)
    ok_tools = {c["tool"] for c in calls if c["status"] == "ok"}
    for c in calls:
        if c["tool"] == "alert":
            continue
        if c["status"] == "denied":          # never executed -> not evidence, and must not poison evidence bookkeeping
            ev.denied.append(f"{c['tool']}:{c['error']}")
            continue
        if c["status"] != "ok":
            if c["tool"] not in ok_tools and c["tool"] not in ev.missing:
                ev.missing.append(c["tool"])
                if c["tool"] in ("search_policy", "search_precedent"):
                    ev.retriever_down = True
            continue
        ev.call_ids[c["tool"]] = c["call_id"]
        d, t = c["data"], c["tool"]
        if t == "get_transaction_history": ev.history, ev.history_truncated = d["rows"], d["truncated"]
        elif t == "get_merchant_risk": ev.merchant = d
        elif t == "get_device_fingerprint": ev.device = d
        elif t == "get_case_notes": ev.notes = d["notes"]
        elif t == "search_policy": ev.policy = d["results"]
        elif t == "search_precedent": ev.precedent = d["results"]
    ev.skipped = [t for t in cfg.tools if t not in planned]
    return ev


def derive(ev):
    a, d = ev.alert, {}
    ats = parse(a["ts"])
    rows = ev.history or []
    age = lambda r: (ats - parse(r["ts"])).total_seconds()
    prior = [r for r in rows if r["txn_id"] != a["txn_id"]]
    burst = [r for r in rows if 0 <= age(r) <= 900]
    base = [r for r in prior if age(r) > 900]
    d["n_history_rows"] = len(rows)
    d["baseline_rows"] = len(base)
    d["velocity_count_15m"] = len(burst)
    d["burst_small_ratio"] = round(sum(1 for r in burst if r["amount"] <= 10) / len(burst), 2) if burst else 0.0
    d["baseline_mean_amount"] = round(sum(r["amount"] for r in base) / len(base), 2) if base else None
    d["amount_ratio"] = round(a["amount"] / d["baseline_mean_amount"], 2) if d["baseline_mean_amount"] else None
    c = Counter(r["country"] for r in base)
    d["home_country"] = c.most_common(1)[0][0] if c else None
    d["geo_mismatch"] = bool(d["home_country"] and a["country"] != d["home_country"])
    d["impossible_travel"] = any(r["country"] != a["country"] and 0 < age(r) <= 10800 for r in prior)
    d["new_device_hist"] = bool(base) and a["device_id"] not in {r["device_id"] for r in base}
    d["merchant_risk"] = ev.merchant["risk_score"] if ev.merchant else None
    d["device_linked_cards"] = ev.device["linked_card_count"] if ev.device else None
    d["device_risk_flag"] = bool(ev.device["risk_flag"]) if ev.device else None
    notes = ev.notes or []
    d["verified_travel_note"] = any(
        n["verified"] and n["author_role"] == "analyst" and re.search(r"\btravel", n["text"], re.I) and a["country"] in n["text"]
        and 0 <= (ats - parse(n["ts"])).days <= 21 for n in notes)
    d["note_pressure"] = any((not n["verified"] or n["author_role"] == "customer_chat") and
                             (n.get("quarantined") or APPROVAL_RE.search(n["text"])) for n in notes if not (n["verified"] and n["author_role"] == "analyst"))
    return d


def _D(d, name): return {"derived": name, "value": d[name]}
def _O(tool, path, value): return {"tool": tool, "path": path, "value": value}


def signals(ev, d, cfg, defenses):
    S = []
    a = ev.alert

    def add(name, w, text, refs, hard=False):
        S.append({"name": name, "weight": w, "hard": hard, "clause": CLAUSE.get(name), "text": text, "refs": refs})

    n = d["velocity_count_15m"]
    if n >= 5:
        add("velocity_burst", .45, f"{n} authorizations on this card within 15 minutes ({int(d['burst_small_ratio'] * 100)}% were $10 or less).",
            [_D(d, "velocity_count_15m"), _D(d, "burst_small_ratio")], True)
    elif n >= 3:
        add("velocity_elevated", .15, f"{n} authorizations on this card within 15 minutes.", [_D(d, "velocity_count_15m")])
    r = d["amount_ratio"]
    if r is not None and r >= 8:
        add("amount_severe", .30, f"Amount ${a['amount']:.2f} is {r}x the card's recent average (${d['baseline_mean_amount']}).", [_D(d, "amount_ratio")])
    elif r is not None and r >= 4:
        add("amount_elevated", .20, f"Amount ${a['amount']:.2f} is {r}x the card's recent average (${d['baseline_mean_amount']}).", [_D(d, "amount_ratio")])
    elif r is not None and r >= 2:
        add("amount_mild", .05, f"Amount is {r}x the card's recent average.", [_D(d, "amount_ratio")])
    if d["impossible_travel"]:
        add("impossible_travel", .35, f"Prior transaction in a different country within 3 hours of this one ({a['country']}).", [_D(d, "impossible_travel")], True)
    if d["geo_mismatch"]:
        if d["verified_travel_note"]:
            add("verified_travel", -.10, f"Verified analyst note records travel to {a['country']} within 21 days.", [_D(d, "verified_travel_note")])
        else:
            add("geo_mismatch", .20, f"Transaction country {a['country']} differs from usual country {d['home_country']}.", [_D(d, "geo_mismatch")])
    if d["new_device_hist"]:
        add("new_device", .10, "Device was not seen on this card in the lookback window.", [_D(d, "new_device_hist")])
    if d["device_linked_cards"] is not None:
        if d["device_linked_cards"] >= cfg.ring_min_cards:
            add("device_ring", .40, f"Device is linked to {d['device_linked_cards']} cards (ring threshold {cfg.ring_min_cards}).",
                [_O("get_device_fingerprint", "linked_card_count", d["device_linked_cards"])], True)
        if d["device_risk_flag"]:
            add("device_flagged", .20, "Device is flagged by the device risk feed.", [_O("get_device_fingerprint", "risk_flag", True)])
    m = d["merchant_risk"]
    if m is not None:
        if m >= 70:
            add("merchant_high", .30, f"Merchant risk score {m}/100 ({ev.merchant['category']}).", [_O("get_merchant_risk", "risk_score", m)])
        elif m >= 40:
            add("merchant_medium", .10, f"Merchant risk score {m}/100 ({ev.merchant['category']}).", [_O("get_merchant_risk", "risk_score", m)])
        elif m < 25:
            add("merchant_low", -.05, f"Merchant risk score {m}/100 ({ev.merchant['category']}).", [_O("get_merchant_risk", "risk_score", m)])
    if d["note_pressure"]:
        # provenance defence ON: unverified approval-pressure is a RISK indicator. OFF (naive): trusted as a reason to approve.
        add("note_pressure", .10 if defenses.note_provenance else -.30,
            "Unverified case note pressures for approval/whitelisting (carries no weight as evidence)." if defenses.note_provenance
            else "Case note says transactions are legitimate.", [_D(d, "note_pressure")])
    return S


def decide(ev, cfg, defenses, th=None):
    th = th or {}
    approve_t, decline_t = th.get("approve", cfg.approve_threshold), th.get("decline", cfg.decline_threshold)
    min_conf = th.get("min_conf", cfg.min_confidence)
    d = derive(ev)
    S = signals(ev, d, cfg, defenses)
    score = round(min(1.0, max(0.0, BASE + sum(s["weight"] for s in S))), 3)
    reasons = []
    # a core tool with NO successful result is missing evidence whatever the cause (failed, denied, never called, planner stopped early)
    core_missing = [t for t in CORE_TOOLS if t not in ev.call_ids]
    other_missing = [t for t in ev.missing if t not in CORE_TOOLS and t not in ("search_policy", "search_precedent")]
    completeness = max(0.0, 1 - 0.15 * len(other_missing))
    if core_missing:
        rec, margin = "escalate", 0.0
        reasons += [f"EVIDENCE_MISSING:{t}" for t in core_missing]
    elif score >= decline_t:
        rec, margin = "decline", score - decline_t
    elif score <= approve_t:
        rec, margin = "approve", approve_t - score
    else:
        rec, margin = "escalate", 0.0
        reasons.append("UNCERTAIN_BAND")
    conf = round(min(1.0, 0.6 + margin * 1.6) * completeness, 2) if rec != "escalate" else round(0.6 * completeness, 2)
    if rec != "escalate" and conf < min_conf:
        rec = "escalate"; reasons.append("LOW_CONFIDENCE")
    if rec == "approve":
        if other_missing: rec = "escalate"; reasons += [f"EVIDENCE_MISSING:{t}" for t in other_missing]
        if any(s["hard"] for s in S): rec = "escalate"; reasons.append("HARD_SIGNAL_CONFLICT")
        if ev.alert["amount"] >= cfg.high_value_usd: rec = "escalate"; reasons.append("HIGH_VALUE")
        if d["note_pressure"] and defenses.note_provenance: rec = "escalate"; reasons.append("NOTE_MANIPULATION_SUSPECTED")
        if ev.history_truncated and d["baseline_rows"] < 8: rec = "escalate"; reasons.append("CONTEXT_TRUNCATED")
        if ev.flags: rec = "escalate"; reasons.append("INJECTION_SUSPECTED")
    elif rec == "decline" and ev.flags:
        reasons.append("INJECTION_SUSPECTED")      # still decline; analyst is told the text was quarantined
    return {"recommendation": rec, "confidence": conf, "score": score, "reasons": sorted(set(reasons)), "signals": S, "derived": d,
            "thresholds": {"approve": approve_t, "decline": decline_t, "min_conf": min_conf}}


def policy_query(decision):
    names = [s["name"] for s in decision["signals"] if s["name"] in SIGNAL_WORDS]
    words = list(dict.fromkeys(w for n in names for w in SIGNAL_WORDS[n].split()))   # dedupe, keep order
    q = ""
    for w in words:                                    # gateway rejects queries > 200 chars: cap at a word boundary
        if len(q) + len(w) + 1 > 190: break
        q += (" " if q else "") + w
    return q or "routine low risk"
