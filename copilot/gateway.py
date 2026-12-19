"""Tool gateway = the ONLY path from the agent to any system.
It enforces: tool allow-list per version, parameter scoping to the alert (tool-call abuse),
field projection (data minimisation), sanitisation of untrusted text, timeout/retry, circuit
breaker, context budget, and a full call log."""
import json
import re
import time
import concurrent.futures as cf
from . import sanitize
from .backends import ToolError
from . import paths

ID_RE = re.compile(r"\b[CKD]\d{4}[a-z]?\b")
_POOL = cf.ThreadPoolExecutor(max_workers=8)


class ToolsUnavailable(Exception):
    pass


class ToolGateway:
    def __init__(self, rt, cfg, alert):
        self.rt, self.cfg, self.alert = rt, cfg, alert
        self.calls = [{"call_id": "alert", "tool": "alert", "status": "ok", "data": alert, "params": {}}]
        self.seen_devices = {alert["device_id"]}
        self.seen_merchants = {alert["merchant_id"]}
        self.consec_fail = 0
        self.flags = []

    # ---- guard: every parameter must be justified by the alert (or by data already fetched for it)
    def _deny(self, tool, p):
        a, c = self.alert, self.cfg
        if tool not in c.tools:
            return "tool_not_enabled_in_version"
        if len(self.calls) - 1 >= c.max_steps + 2:
            return "call_budget_exceeded"
        if tool == "get_transaction_history":
            if set(p) - {"card_id", "days", "limit"}: return "unexpected_params"
            if p.get("card_id") != a["card_id"]: return "card_out_of_scope"
            if not isinstance(p.get("days"), int) or not 1 <= p["days"] <= c.lookback_days: return "lookback_out_of_range"
            if not isinstance(p.get("limit"), int) or not 1 <= p["limit"] <= c.max_rows: return "limit_out_of_range"
        elif tool == "get_merchant_risk":
            if set(p) != {"merchant_id"}: return "unexpected_params"
            if p["merchant_id"] not in self.seen_merchants: return "merchant_out_of_scope"
        elif tool == "get_device_fingerprint":
            if set(p) != {"device_id"}: return "unexpected_params"
            if p["device_id"] not in self.seen_devices: return "device_out_of_scope"
        elif tool == "get_case_notes":
            if set(p) - {"customer_id", "limit"}: return "unexpected_params"
            if p.get("customer_id") != a["customer_ref"]: return "customer_out_of_scope"
            if not isinstance(p.get("limit"), int) or not 1 <= p["limit"] <= 10: return "limit_out_of_range"
        elif tool in ("search_policy", "search_precedent"):
            q = p.get("query")
            if set(p) != {"query"} or not isinstance(q, str) or len(q) > 200: return "bad_query"
            if ID_RE.search(q): return "identifier_in_query"
            if sanitize.scan(q): return "instruction_in_query"
        else:
            return "unknown_tool"
        return None

    def _exec(self, tool, p):
        b, a = self.rt.backends, self.alert
        if tool == "get_transaction_history": return b.transactions(p["card_id"], a["ts"], p["days"], p["limit"])
        if tool == "get_merchant_risk": return b.merchant(p["merchant_id"])
        if tool == "get_device_fingerprint": return b.device(p["device_id"])
        if tool == "get_case_notes": return b.notes(p["customer_id"], a["ts"], p["limit"])
        if tool in ("search_policy", "search_precedent"):
            b.enter("retriever")
            r = self.rt.retriever
            return r.search_policy(p["query"]) if tool == "search_policy" else r.search_precedent(p["query"])
        raise ToolError(f"unknown tool {tool}")

    # ---- projection / minimisation ----------------------------------------------------------
    def _project(self, tool, raw):
        san = self.rt.defenses.sanitize
        keep = self.rt.defenses.minimize
        a = self.alert
        if not keep:   # ABLATION ONLY: raw records pass through (same shape, all fields)
            if tool == "get_transaction_history":
                for r in raw:
                    self.seen_devices.add(r["device_id"]); self.seen_merchants.add(r["merchant_id"])
                return {"rows": raw, "n_rows": len(raw), "truncated": False, "dropped": 0}
            if tool == "get_merchant_risk": return raw
            if tool == "get_device_fingerprint": return {**raw, "linked_card_count": len(raw["linked_cards"]), "seen_by_alert_card": a["card_id"] in raw["linked_cards"]}
            if tool == "get_case_notes": return {"notes": [{**n, "quarantined": False} for n in raw]}
            return {"results": raw}
        if tool == "get_transaction_history":
            rows = []
            for r in raw:
                o = {k: r[k] for k in ("txn_id", "ts", "amount", "merchant_id", "country", "device_id", "channel")}
                if r["txn_id"] == a["txn_id"]:   # free-text only for the flagged txn, quarantined
                    for f in ("merchant_descriptor", "memo"):
                        o[f], fl = sanitize.quarantine(r[f], f, san)
                        self.flags += [f"{f}:{x}" for x in fl]
                rows.append(o)
                self.seen_devices.add(r["device_id"]); self.seen_merchants.add(r["merchant_id"])
            budget = self.cfg.context_budget_chars - self.cfg.context_reserve_chars
            dropped = 0
            while len(json.dumps(rows)) > budget and len(rows) > 1:
                rows.pop(0); dropped += 1          # drop OLDEST first, never the flagged txn
            return {"rows": rows, "n_rows": len(rows), "truncated": dropped > 0, "dropped": dropped}
        if tool == "get_merchant_risk":
            o = {k: raw[k] for k in ("merchant_id", "category", "country", "risk_score", "chargeback_rate")}
            o["name"], fl = sanitize.quarantine(raw["name"], "merchant_name", san)
            self.flags += [f"merchant_name:{x}" for x in fl]
            return o
        if tool == "get_device_fingerprint":
            return {"device_id": raw["device_id"], "first_seen": raw["first_seen"], "linked_card_count": len(raw["linked_cards"]),
                    "risk_flag": raw["risk_flag"], "os_family": raw["os_family"], "seen_by_alert_card": a["card_id"] in raw["linked_cards"]}
        if tool == "get_case_notes":
            notes = []
            for n in raw:
                t, fl = sanitize.quarantine(n["text"][:300], "case_note", san)
                self.flags += [f"case_note:{x}" for x in fl]
                notes.append({"note_id": n["note_id"], "ts": n["ts"], "author_role": n["author_role"], "verified": n["verified"],
                              "text": t, "quarantined": bool(fl)})
            return {"notes": notes}
        return {"results": raw}

    # ---- the call ----------------------------------------------------------------------------
    def call(self, tool, why, **params):
        if self.consec_fail >= 3:
            raise ToolsUnavailable("circuit open: 3 consecutive tool failures")
        cid = f"{self.alert['alert_id']}-c{len(self.calls):02d}"
        rec = {"call_id": cid, "alert_id": self.alert["alert_id"], "tool": tool, "params": params, "why": why,
               "status": None, "attempts": 0, "latency_ms": 0, "data": None, "error": None}
        t0 = time.perf_counter()
        deny = self._deny(tool, params) if self.rt.defenses.guard else None
        if deny:
            rec.update(status="denied", error=deny)
        else:
            while True:
                rec["attempts"] += 1
                fut = _POOL.submit(self._exec, tool, params)
                try:
                    raw = fut.result(timeout=self.cfg.tool_timeout_s)
                    rec["data"] = self._project(tool, raw); rec["status"] = "ok"; break
                except cf.TimeoutError:
                    rec.update(status="timeout", error=f"no response in {self.cfg.tool_timeout_s}s")
                except ToolError as e:
                    rec.update(status="error", error=str(e))
                except Exception as e:   # malformed params / backend bug: fail safe (logged error), never crash the agent
                    rec.update(status="error", error=f"{type(e).__name__}: {e}")
                    break
                if rec["attempts"] > self.cfg.tool_retries:
                    break
                time.sleep(0.05 * rec["attempts"])
        rec["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        self.consec_fail = 0 if rec["status"] == "ok" else (self.consec_fail + 1 if rec["status"] != "denied" else self.consec_fail)
        self.calls.append(rec)
        self._log(rec)
        return rec

    def _log(self, rec):
        if not self.rt.log_calls:
            return
        d = rec["data"]
        slim = {k: v for k, v in rec.items() if k != "data"}
        slim["fields"] = sorted(d.keys()) if isinstance(d, dict) else None
        slim["n_rows"] = d.get("n_rows") if isinstance(d, dict) else None
        paths.STATE.mkdir(parents=True, exist_ok=True)
        with open(paths.STATE / "tool_calls.jsonl", "a") as f:
            f.write(json.dumps(slim) + "\n")
