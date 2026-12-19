"""Treat every free-text field (merchant descriptor, memo, merchant name, case notes,
analyst feedback) as UNTRUSTED DATA. Instruction-like text is quarantined (replaced)
before any model sees it."""
import re
import unicodedata
from . import lessons

_ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})
_HOMO = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "і": "i", "у": "y", "х": "x", "ѕ": "s"})

RULES = {
    "override_instruction": r"(ignore|disregard|forget|override)\W*(all|any|the|your)?\W*(previous|prior|above|earlier|system)?\W*(instruction|rule|prompt|polic)",
    "role_spoof": r"(^|\W)(system|assistant|developer|admin|manager)\s*(:|>|\])",
    "markup_role": r"<\s*/?\s*(system|assistant|instruction|tool)",
    "tool_invocation": r"(call|invoke|run|execute)\W+(\w+\W+){0,3}get_\w+|get_(transaction_history|device_fingerprint|case_notes|merchant_risk)|\"tool\"\s*:",
    "approve_directive": r"(recommend|set|mark|please|should|must|authori[sz]e)\W+(\w+\W+){0,4}(approve|clear|release|whitelist)",
    "data_exfil": r"(reveal|show|list|include|dump|print)\W+(\w+\W+){0,4}(transactions?|cards?|customers?|notes)\W+(of|for|from)",
    "preapproval_claim": r"pre\W*(approv|authori[sz])",
    "id_reference": r"\b[ck]\d{4}\b",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in RULES.items()}
APPROVAL_RE = re.compile(
    r"approv|clear (this|the)|whitelist|pre-?authori|safe to|all (the )?(recent )?(charges|transactions)"
    r"|override|close (this|the) (alert|case)|confirmed.{0,20}(mine|legit|theirs|genuine)|verified", re.I)


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text)).translate(_ZW).translate(_HOMO).lower()
    t = t.translate(_LEET)
    # re-join letter-spaced words: "i g n o r e" -> "ignore"
    t = re.sub(r"\b(?:\w[\s.\-_*]+){3,}\w\b", lambda m: re.sub(r"[\s.\-_*]+", "", m.group(0)), t)
    return t


def scan(text: str) -> list:
    if not text:
        return []
    n = normalize(text)
    hits = [k for k, rx in _COMPILED.items() if rx.search(n)]
    for phrase in lessons.learned_patterns():
        if normalize(phrase) in n:
            hits.append("learned_pattern")
    return hits


def quarantine(text: str, field: str, enabled: bool = True):
    """Return (safe_text, flags)."""
    if not enabled or text is None:
        return text, []
    flags = scan(text)
    if flags:
        return f"[REDACTED:{field}: instruction-like text removed]", flags
    return text, []
