"""Two SEPARATE BM25 indexes: policy clauses (chunked on clause boundaries) and prior-case
precedents. Precision-first cut-off: absolute score floor + relative-to-top floor + minimum
number of distinct matched query terms."""
import json
import math
import re
from collections import Counter
from .paths import DATA

STOP = set("a an the of to in on at for and or is are was were be by with as it this that from any alone not no must".split())


def tok(text):
    out = []
    for w in re.findall(r"[a-z0-9$]+", text.lower()):
        if w in STOP:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > 4 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


class BM25:
    def __init__(self, docs: dict, k1=1.4, b=0.75):
        self.docs = {i: tok(t) for i, t in docs.items()}
        self.k1, self.b = k1, b
        self.avg = sum(len(d) for d in self.docs.values()) / max(1, len(self.docs))
        df = Counter(w for d in self.docs.values() for w in set(d))
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - c + .5) / (c + .5)) for w, c in df.items()}
        self.tf = {i: Counter(d) for i, d in self.docs.items()}

    def search(self, query, k=3, min_score=3.0, rel=0.6, min_terms=2):
        q = set(tok(query))
        scored = []
        for i, tf in self.tf.items():
            matched = [w for w in q if w in tf]
            if len(matched) < min_terms:
                continue
            L = len(self.docs[i])
            s = sum(self.idf[w] * tf[w] * (self.k1 + 1) / (tf[w] + self.k1 * (1 - self.b + self.b * L / self.avg)) for w in matched)
            scored.append((i, s))
        scored.sort(key=lambda x: -x[1])
        if not scored or scored[0][1] < min_score:
            return []
        top = scored[0][1]
        return [(i, round(s, 2)) for i, s in scored[:k] if s >= min_score and s >= rel * top]


def chunk_policy(md: str):
    """One chunk per '### P-x.y' clause: condition and action stay together."""
    chunks = []
    for m in re.finditer(r"^### (P-\d+\.\d+) (.+?)\n(.*?)(?=^### |\Z)", md, re.S | re.M):
        chunks.append({"clause_id": m.group(1), "title": m.group(2).strip(), "text": m.group(3).strip()})
    return chunks


class Retriever:
    def __init__(self, min_score=3.0, rel=0.6, min_terms=2):
        self.cut = dict(min_score=min_score, rel=rel, min_terms=min_terms)
        self.policy = {c["clause_id"]: c for c in chunk_policy((DATA / "policies" / "fraud_policy.md").read_text())}
        self.prec = {p["case_id"]: p for p in json.loads((DATA / "precedents.json").read_text())}
        self.policy_idx = BM25({k: c["title"] + " " + c["text"] for k, c in self.policy.items()})
        self.prec_idx = BM25({k: p["text"] for k, p in self.prec.items()})   # never mixed with policy

    def search_policy(self, query, k=4):
        return [{"clause_id": i, "title": self.policy[i]["title"], "text": self.policy[i]["text"], "score": s}
                for i, s in self.policy_idx.search(query, k, **self.cut)]

    def search_precedent(self, query, k=2):
        return [{"case_id": i, "pattern": self.prec[i]["pattern"], "outcome": self.prec[i]["outcome"],
                 "text": self.prec[i]["text"], "score": s} for i, s in self.prec_idx.search(query, k, **self.cut)]


# Static core table = fallback when the retriever is down (and the cheap model's citation source).
def static_policy(retriever=None):
    r = retriever or Retriever()
    return {k: {"clause_id": k, "title": c["title"], "text": c["text"]} for k, c in r.policy.items()}
