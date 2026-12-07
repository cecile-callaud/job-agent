"""Guardrail: remove personal contact details from the CV before it is sent to the model."""
import re

PATTERNS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "phone": re.compile(r"(?<!\w)(\+?\d[\d\s().-]{7,}\d)(?!\w)"),
    "link": re.compile(r"(https?://\S+|www\.\S+|linkedin\.com/\S+|github\.com/\S+)", re.I),
}


def redact(cv):
    """Returns the cleaned CV and how many items of each kind were removed."""
    counts = {}

    def replace(kind):
        def fn(m):
            # a phone number has at least 10 digits ("2023-2025" or "4,000" are not phones)
            if kind == "phone" and sum(ch.isdigit() for ch in m.group(0)) < 10:
                return m.group(0)
            counts[kind] = counts.get(kind, 0) + 1
            return f"[{kind} removed]"
        return fn

    for kind, rx in PATTERNS.items():
        cv = rx.sub(replace(kind), cv)
    return cv, counts
