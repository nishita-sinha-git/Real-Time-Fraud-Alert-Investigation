"""Simulated internal systems (transactions, devices, merchants, case notes, alert feed) with
latency and fault injection. They return RAW records (including PII-like fields); data
minimisation is the gateway's job. The agent never touches this module directly."""
import json
import random
import time
from dataclasses import dataclass, field
from datetime import timedelta, datetime
from .paths import DATA


class ToolError(Exception):
    pass


@dataclass
class Faults:
    """Live failure injection used by the demo / red-team / sweeps."""
    tool_mode: dict = field(default_factory=dict)   # system -> "ok"|"timeout"|"error"|"flaky:<p>"
    model_down: set = field(default_factory=set)    # model names that are unavailable
    writer_fault: str = ""                          # ""|hallucinated_claim|missing_sections|persistent

    def clear(self):
        self.tool_mode.clear(); self.model_down.clear(); self.writer_fault = ""


class Backends:
    def __init__(self, faults: Faults = None, latency=(0.010, 0.040), latency_scale=1.0, hang_s=0.6, seed=7):
        load = lambda n: json.loads((DATA / f"{n}.json").read_text())
        self.alerts = {a["alert_id"]: a for a in load("alerts")}
        self.devices, self.merchants, self.customers = load("devices"), load("merchants"), load("customers")
        self.txns_by_card, self.notes_by_cust = {}, {}
        for t in load("transactions"):
            self.txns_by_card.setdefault(t["card_id"], []).append(t)
        for n in load("case_notes"):
            self.notes_by_cust.setdefault(n["customer_id"], []).append(n)
        self.faults = faults or Faults()
        self.latency, self.scale, self.hang_s = latency, latency_scale, hang_s
        self.rng = random.Random(seed)

    def enter(self, system: str):
        mode = self.faults.tool_mode.get(system, "ok")
        time.sleep(self.rng.uniform(*self.latency) * self.scale)
        if mode == "timeout":
            time.sleep(self.hang_s)
        elif mode == "error":
            raise ToolError(f"{system}: upstream 503")
        elif mode.startswith("flaky:") and self.rng.random() < float(mode.split(":")[1]):
            raise ToolError(f"{system}: transient error")

    # --- systems ---------------------------------------------------------------------------
    def transactions(self, card_id, until, days, limit):
        self.enter("transactions")
        u = datetime.fromisoformat(until)
        rows = [dict(t) for t in self.txns_by_card.get(card_id, [])
                if u - timedelta(days=days) <= datetime.fromisoformat(t["ts"]) <= u]
        return rows[-limit:]

    def merchant(self, mid):
        self.enter("merchants")
        if mid not in self.merchants:
            raise ToolError("unknown merchant")
        return dict(self.merchants[mid])

    def device(self, did):
        self.enter("devices")
        if did not in self.devices:
            raise ToolError("unknown device")
        return json.loads(json.dumps(self.devices[did]))

    def notes(self, customer_id, until, limit):
        self.enter("cases")
        u = datetime.fromisoformat(until)
        ns = [dict(n) for n in self.notes_by_cust.get(customer_id, []) if datetime.fromisoformat(n["ts"]) <= u]
        return sorted(ns, key=lambda n: n["ts"], reverse=True)[:limit]
