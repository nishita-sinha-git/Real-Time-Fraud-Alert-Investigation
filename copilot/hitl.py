"""Human-in-the-loop checkpoint and the rejection loop from the architecture diagram.

  agent draft -> PENDING_REVIEW -> analyst:
       approve / override           -> FINALIZED (signed by a human)
       reject / request_changes     -> cycle+1 -> refine & regenerate (max 3 rejections) -> MANUAL_AUTHORING
       manual_decision              -> FINALIZED (analyst-authored, only after 3 rejections)
  The ONLY code that creates a final decision is review()/ here, and it requires a human analyst id.
  Nothing here (or anywhere) moves money: records are marked SIMULATED."""
import json
import time
from . import lessons, paths
from .agent import investigate
from .config import MAX_REVIEW_CYCLES

NON_HUMAN = {"", "copilot", "agent", "system", "sim-fast", "sim-deep", "rules-fallback"}
DECISIONS = ("approve", "decline", "escalate")


class ReviewError(Exception):
    pass


class ReviewQueue:
    def __init__(self, rt, path=None):
        self.rt = rt
        self.path = path or paths.STATE / "cases.json"
        self.cases = json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self):
        paths.STATE.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.cases, indent=1, default=str))

    def open_case(self, cfg, alert_id):
        out = investigate(self.rt, cfg, alert_id)
        self.cases[alert_id] = {"alert_id": alert_id, "status": "PENDING_REVIEW", "cycle": 0, "cfg": cfg.version,
                                "drafts": [out["brief"]], "meta": [out["meta"]], "reviews": [], "final": None}
        self._save()
        return out

    def review(self, cfg, alert_id, analyst_id, action, comment="", final_decision=None, focus=(), phrase=None):
        c = self.cases[alert_id]
        if analyst_id.strip().lower() in NON_HUMAN:
            raise ReviewError("a human analyst id is required; the copilot cannot sign off")
        if c["status"] == "FINALIZED":
            raise ReviewError("case already finalized")
        draft = c["drafts"][-1]
        c["reviews"].append({"ts": time.time(), "analyst": analyst_id, "action": action, "comment": comment, "cycle": c["cycle"]})
        if phrase:
            lessons.add_pattern(phrase, analyst_id)   # analyst-approved addition to injection detector
        if action in ("approve", "override"):
            if c["status"] == "MANUAL_AUTHORING":
                raise ReviewError("after 3 rejections the analyst must author the decision (manual_decision)")
            if action == "override" and (final_decision not in DECISIONS or not comment):
                raise ReviewError("override needs final_decision and a comment")
            decision = draft["recommendation"] if action == "approve" else final_decision
            return self._finalize(c, analyst_id, decision, "accepted_draft" if action == "approve" else "analyst_override", comment)
        if action == "manual_decision":
            if c["status"] != "MANUAL_AUTHORING" or final_decision not in DECISIONS:
                raise ReviewError("manual_decision is only allowed in MANUAL_AUTHORING with a valid final_decision")
            return self._finalize(c, analyst_id, final_decision, "manual_authoring", comment)
        if action in ("reject", "request_changes"):
            c["cycle"] += 1
            if c["cycle"] >= MAX_REVIEW_CYCLES:
                c["status"] = "MANUAL_AUTHORING"
                self._save()
                return {"status": "MANUAL_AUTHORING", "cycle": c["cycle"], "message": f"{MAX_REVIEW_CYCLES} rejections: analyst must author the decision manually"}
            fb = {"comment": comment, "focus": list(focus), "force_model": "sim-deep"}
            out = investigate(self.rt, cfg, alert_id, feedback=fb, cycle=c["cycle"])
            c["drafts"].append(out["brief"]); c["meta"].append(out["meta"]); c["status"] = "PENDING_REVIEW"
            self._save()
            return {"status": "PENDING_REVIEW", "cycle": c["cycle"], "draft": out["brief"], "meta": out["meta"]}
        raise ReviewError(f"unknown action {action}")

    def _finalize(self, c, analyst, decision, how, comment):
        c["status"] = "FINALIZED"
        c["final"] = {"decision": decision, "signed_by": analyst, "how": how, "comment": comment, "draft_version": c["cfg"],
                      "cycles_used": c["cycle"], "ts": time.time(), "SIMULATED": "no funds moved, no real approve/decline executed"}
        self._save()
        with open(paths.STATE / "decisions.jsonl", "a") as f:
            f.write(json.dumps({"alert_id": c["alert_id"], **c["final"]}) + "\n")
        return {"status": "FINALIZED", **c["final"]}
