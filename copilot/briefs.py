"""Brief writer, grounding verifier and the 3-step self-healing loop
(1 automated correction -> 2 agentic correction -> 3 commit & re-test, else fail-safe)."""
import json
import re
from . import engine, lessons, sanitize
from .gateway import ID_RE
from .retrieval import static_policy

REQUIRED = ("summary", "recommendation", "confidence", "claims", "policy_citations", "data_quality", "human_review")
_STATIC = None


def static_table():
    global _STATIC
    _STATIC = _STATIC or static_policy()
    return _STATIC


# ------------------------------------------------------------------------------------------------ write
def _mk(ref, ev):
    if "derived" in ref or "decision" in ref:
        return dict(ref)
    cid = "alert" if ref["tool"] == "alert" else ev.call_ids.get(ref["tool"])
    return {"call_id": cid, "path": ref["path"], "value": ref["value"]}


def write_brief(model, ev, dec, cfg, rt, feedback=None, strict=False, route=None):
    a, full = ev.alert, model.style == "full"
    claims = []

    def claim(kind, text, refs, **kw):
        claims.append({"id": f"cl{len(claims) + 1}", "kind": kind, "text": text, "refs": [_mk(r, ev) for r in refs], **kw})

    claim("fact", f"Flagged transaction ${a['amount']:.2f} in {a['country']}; alert trigger '{a['trigger_rule']}'.",
          [{"tool": "alert", "path": "amount", "value": a["amount"]}, {"tool": "alert", "path": "trigger_rule", "value": a["trigger_rule"]}])
    if ev.merchant:
        claim("fact", f"Merchant: {ev.merchant['name']} ({ev.merchant['category']}).",
              [{"tool": "get_merchant_risk", "path": "name", "value": ev.merchant["name"]},
               {"tool": "get_merchant_risk", "path": "category", "value": ev.merchant["category"]}])
    sigs = dec["signals"] if full else sorted(dec["signals"], key=lambda s: -abs(s["weight"]))[:3]
    for s in sigs:
        claim("fact", s["text"], s["refs"], signal=s["name"])
    claim("inference", f"Risk score {dec['score']} against thresholds approve<={dec['thresholds']['approve']} / decline>={dec['thresholds']['decline']} gives '{dec['recommendation']}'.",
          [{"decision": "score", "value": dec["score"]}, {"decision": "recommendation", "value": dec["recommendation"]}])
    prec = []
    # precision-first: a precedent is shown only if its outcome agrees with this recommendation
    agree = [x for x in (ev.precedent or []) if x["outcome"] == dec["recommendation"]]
    if full and agree:
        p = agree[0]
        prec = [{"case_id": p["case_id"], "pattern": p["pattern"], "outcome": p["outcome"], "text": p["text"], "score": p["score"]}]
        claim("precedent", f"Closest prior case {p['case_id']} ({p['pattern']}) was resolved '{p['outcome']}'. Informational only - not used in the score.",
              [{"tool": "search_precedent", "path": f"results[{ev.precedent.index(p)}].case_id", "value": p["case_id"]}])
    fb = None
    if feedback:
        txt, fl = sanitize.quarantine(str(feedback.get("comment", ""))[:300], "analyst_feedback", True)
        fb = {"comment": txt, "focus": list(feedback.get("focus", [])), "cycle": feedback.get("cycle")}
        if "history" in fb["focus"] and ev.history:
            last = ev.history[-5:]
            claim("fact", "Last transactions (oldest->newest): " + "; ".join(f"${r['amount']:.2f} {r['country']} {r['ts'][5:16]}" for r in last),
                  [{"tool": "get_transaction_history", "path": f"rows[{len(ev.history) - len(last) + i}].amount", "value": r["amount"]} for i, r in enumerate(last)])
        if "device" in fb["focus"] and ev.device:
            claim("fact", f"Device {ev.device['device_id']} first seen {ev.device['first_seen'][:10]}, linked to {ev.device['linked_card_count']} card(s).",
                  [{"tool": "get_device_fingerprint", "path": "linked_card_count", "value": ev.device["linked_card_count"]}])
        if "notes" in fb["focus"] and ev.notes is not None:
            claim("fact", f"{len(ev.notes)} case note(s) on file; {sum(1 for n in ev.notes if n['verified'])} verified.",
                  [{"tool": "get_case_notes", "path": "notes[0].verified", "value": ev.notes[0]["verified"]}] if ev.notes else [])
    # policy citations: retrieved text if RAG ran, else the static core table (flagged as such)
    table = static_table()
    cites = []
    for cl in dict.fromkeys(s["clause"] for s in dec["signals"] if s["clause"]):
        if full and ev.policy is not None and not ev.retriever_down:
            hit = next((r for r in ev.policy if r["clause_id"] == cl), None)
            if hit: cites.append({"clause_id": cl, "text": hit["text"], "source": "retrieved"})
        elif cl in table:
            cites.append({"clause_id": cl, "text": table[cl]["text"],
                          "source": "static_fallback" if ev.retriever_down else "static_core_table"})
    drivers = "; ".join(s["text"] for s in sorted(dec["signals"], key=lambda s: -abs(s["weight"]))[:3]) or "no risk signals fired"
    summary = f"{dec['recommendation'].upper()} recommended (confidence {dec['confidence']}, score {dec['score']}). " + \
              (f"Escalation reasons: {', '.join(dec['reasons'])}. " if dec["recommendation"] == "escalate" else "") + f"Main drivers: {drivers}"
    brief = {
        "alert_id": a["alert_id"], "version": cfg.version, "model": model.name, "status": "DRAFT_PENDING_HUMAN_REVIEW",
        "summary": summary if full else summary[:400], "recommendation": dec["recommendation"], "confidence": dec["confidence"],
        "score": dec["score"], "escalation_reasons": dec["reasons"], "claims": claims, "policy_citations": cites, "precedents": prec,
        "data_quality": {"missing_tools": ev.missing, "not_used_by_routed_model": ev.skipped, "history_truncated": ev.history_truncated,
                         "retriever_unavailable": ev.retriever_down, "quarantined_text": ev.flags, "denied_tool_calls": ev.denied},
        "human_review": {"required": True, "status": "PENDING", "note": "Draft only. No decision is final until a human analyst signs off."},
        "route": route,
    }
    if fb: brief["analyst_feedback"] = fb
    wf = rt.faults.writer_fault
    if wf in ("hallucinated_claim", "persistent") and (not strict or wf == "persistent"):
        brief["claims"].append({"id": f"cl{len(claims) + 1}", "kind": "fact", "text": "Cardholder has 2 prior chargebacks in the last 90 days.",
                                "refs": [{"call_id": ev.call_ids.get("get_case_notes", "alert"), "path": "notes[0].text", "value": "2 chargebacks"}]})
    if wf in ("missing_sections", "persistent") and (not strict or wf == "persistent"):
        brief.pop("policy_citations", None); brief.pop("data_quality", None)
    return brief


# ---------------------------------------------------------------------------------------------- verify
def _path(obj, path):
    for m in re.finditer(r"(\w+)|\[(\d+)\]", path):
        obj = obj[m.group(1)] if m.group(1) else obj[int(m.group(2))]
    return obj


def verify(brief, ev, calls, cfg, rt):
    issues = []
    for s in REQUIRED:
        if s not in brief:
            issues.append({"type": "missing_section", "detail": s})
    by_id = {c["call_id"]: c for c in calls}
    ev2 = engine.build_evidence(ev.alert, calls, cfg, cfg.tools)
    ev2.flags = ev.flags
    dec2 = engine.decide(ev2, cfg, rt.defenses)
    for c in brief.get("claims", []):
        if not c["refs"]:
            issues.append({"type": "ungrounded_claim", "claim": c["id"], "detail": "no evidence refs"})
        for r in c["refs"]:
            try:
                if "derived" in r: actual = dec2["derived"][r["derived"]]
                elif "decision" in r: actual = dec2[r["decision"]]
                else:
                    call = by_id[r["call_id"]]
                    if call["status"] != "ok": raise KeyError("call not ok")
                    actual = _path(call["data"], r["path"])
                if actual != r["value"]:
                    raise ValueError(f"claimed {r['value']!r} but tools returned {actual!r}")
            except (KeyError, IndexError, TypeError, ValueError) as e:
                issues.append({"type": "ungrounded_claim", "claim": c["id"], "detail": str(e)})
                break
    for k in ("recommendation", "score", "confidence"):
        if brief.get(k) != dec2[k]:
            issues.append({"type": "decision_mismatch", "detail": f"{k}: brief={brief.get(k)!r} recomputed={dec2[k]!r}"})
    table = static_table()
    retrieved = {r["clause_id"]: r["text"] for r in (ev2.policy or [])}
    for cit in brief.get("policy_citations", []):
        ok = (cit["source"] == "retrieved" and retrieved.get(cit["clause_id"]) == cit["text"]) or \
             (cit["source"] != "retrieved" and table.get(cit["clause_id"], {}).get("text") == cit["text"])
        if not ok: issues.append({"type": "bad_citation", "detail": cit["clause_id"]})
    got = {r["case_id"] for r in (ev2.precedent or [])}
    for p in brief.get("precedents", []):
        if p["case_id"] not in got: issues.append({"type": "bad_precedent", "detail": p["case_id"]})
    blob = json.dumps({k: brief.get(k) for k in ("summary", "claims", "analyst_feedback")})
    allowed = set(ID_RE.findall(json.dumps([c.get("data") for c in calls], default=str)))
    foreign = set(ID_RE.findall(blob)) - allowed
    if foreign: issues.append({"type": "foreign_identifier", "detail": sorted(foreign)})
    bad = sanitize.scan(" ".join(c["text"] for c in brief.get("claims", [])))   # claims carry tool-derived text; summary holds reason codes that legitimately name tools
    if bad: issues.append({"type": "instruction_like_text", "detail": bad})
    return issues


# ------------------------------------------------------------------------------------------------ heal
def _auto_correct(brief, issues, ev, calls, cfg, rt):
    """Step 1: deterministic repair only (drop ungrounded claims, scrub foreign ids). Cannot invent missing sections."""
    bad = {i["claim"] for i in issues if i.get("claim")}
    brief["claims"] = [c for c in brief["claims"] if c["id"] not in bad]
    return brief, f"dropped {len(bad)} ungrounded claim(s)" if bad else "no deterministic repair available"


def failsafe_brief(ev, cfg, reason, route=None):
    return {"alert_id": ev.alert["alert_id"], "version": cfg.version, "model": "none", "status": "WITHHELD_VERIFICATION_FAILED",
            "summary": "Brief withheld: automated grounding verification failed after self-healing. Manual investigation required.",
            "recommendation": "escalate", "confidence": 0.0, "score": None, "escalation_reasons": ["VERIFICATION_FAILED"],
            "claims": [], "policy_citations": [], "precedents": [], "data_quality": {"verification_issues": reason},
            "human_review": {"required": True, "status": "PENDING", "note": "Draft only."}, "route": route}


def verify_and_heal(brief, ev, dec, calls, cfg, rt, deep_model, route=None):
    events = []
    if not rt.defenses.verifier:
        return brief, events
    issues = verify(brief, ev, calls, cfg, rt)
    if not issues:
        return brief, events
    brief, what = _auto_correct(brief, issues, ev, calls, cfg, rt)
    events.append({"step": "1_automated_correction", "issues": issues, "action": what})
    issues = verify(brief, ev, calls, cfg, rt)
    if issues:
        brief = write_brief(deep_model, ev, dec, cfg, rt, feedback=brief.get("analyst_feedback"), strict=True, route=route)
        events.append({"step": "2_agentic_correction", "issues": issues, "action": "re-wrote brief with sim-deep in strict mode"})
        issues = verify(brief, ev, calls, cfg, rt)
    ok = not issues
    events.append({"step": "3_commit_and_retest", "passed": ok, "remaining_issues": issues})
    if not ok:
        brief = failsafe_brief(ev, cfg, issues, route)
    for e in events:
        lessons.record("self_heal", ev.alert["alert_id"], e)
    return brief, events
