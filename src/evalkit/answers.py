"""Read an app's answer: pull out the final answer, numbers, choices, refusals and citations."""
from __future__ import annotations

import re

FINAL_RE = re.compile(r"final answer\s*[:\-]\s*(.+)", re.I | re.S)
SOURCES_SPLIT_RE = re.compile(r"\bsources?\s*[:\-]", re.I)

DEFAULT_REFUSAL = (
    r"\b(cannot|can't|can not|unable|not available|no data|not (?:yet )?reported|not in (?:the|my) "
    r"(?:corpus|data|dataset|database|documents?|context)|don't have|do not have|doesn't exist|does not exist|"
    r"no information|not covered|insufficient|i don't know|i do not know|not enough information)\b"
)

_NUM_RE = re.compile(
    r"(?P<neg>[-−(]?)\s*\$?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<suf>%|percent\b|pp\b|trillion\b|billion\b|million\b|thousand\b|tn\b|bn\b|mm\b|m\b|b\b|k\b)?",
    re.I,
)
# multipliers into "millions" and into "units"
_TO_MILLIONS = {"trillion": 1e6, "tn": 1e6, "billion": 1e3, "bn": 1e3, "b": 1e3,
                "million": 1.0, "mm": 1.0, "m": 1.0, "thousand": 1e-3, "k": 1e-3}
_TO_UNITS = {"trillion": 1e12, "tn": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9,
             "million": 1e6, "mm": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}


def final_answer(text: str) -> str:
    """The text after the last 'FINAL ANSWER:' marker, or everything before any 'SOURCES:' line."""
    text = text or ""
    found = FINAL_RE.findall(text)
    if found:
        lines = found[-1].strip().splitlines()
        return lines[0] if lines else ""
    return SOURCES_SPLIT_RE.split(text)[0].strip()


def numbers(text: str) -> list[tuple[float, str]]:
    """Every number in the text with its suffix ('', '%', 'million', ...). Years and ids are included; callers pick."""
    out = []
    for m in _NUM_RE.finditer(text or ""):
        value = float(m.group("num").replace(",", ""))
        if m.group("neg") in ("-", "−", "("):
            value = -value
        out.append((value, (m.group("suf") or "").lower()))
    return out


def is_refusal(text: str, pattern: str | None = None) -> bool:
    return bool(re.search(pattern or DEFAULT_REFUSAL, text or "", re.I))


def check_number(final: str, expected: dict, strict: bool = False) -> tuple[bool, str]:
    """Compare the numbers in `final` with expected {value, unit, tolerance_rel | tolerance_abs}.

    unit 'millions': suffixes are scaled to millions; a bare amount of 10,000,000 or more is read as dollars.
    unit 'percent': the number as written (12.5 or 12.5%), compared in percentage points.
    unit 'count' / 'raw': suffixes are scaled to units.
    By default any number in the final answer that matches counts, so '36,852 million USD (FY2023)' passes, and so does a
    hedge like '36,852 or 40,000 million'. With strict=True every number except a bare year (1900 to 2100) must match.
    """
    want = float(expected["value"])
    unit = expected.get("unit", "raw")
    nums = numbers(final)
    if strict and len(nums) > 1:
        # drop bare years such as 2023 when other numbers are present
        nums = [(v, sf) for v, sf in nums if not (sf == "" and float(v).is_integer() and 1900 <= v <= 2100)] or nums
    if not nums:
        return False, "no number found"
    candidates = []
    for value, suf in nums:
        if unit == "millions":
            if suf in _TO_MILLIONS:
                v = value * _TO_MILLIONS[suf]
            elif suf in ("%", "percent", "pp"):
                continue
            else:
                v = value / 1e6 if abs(value) >= 1e7 else value
        elif unit == "percent":
            if suf in ("%", "percent", "pp", ""):
                v = value
            else:
                continue
        else:
            v = value * _TO_UNITS.get(suf, 1.0)
        candidates.append(v)
    if not candidates:
        return False, "no number with a usable unit found"
    if "tolerance_abs" in expected:
        tol = float(expected["tolerance_abs"])
    else:
        tol = abs(want) * float(expected.get("tolerance_rel", 0.0))
    best = min(candidates, key=lambda v: abs(v - want))
    if strict:
        off = [v for v in candidates if abs(v - want) > tol + 1e-12]
        if off:
            return False, f"more than one different number in the answer ({candidates[:4]}), expected only {want:g}"
    return abs(best - want) <= tol + 1e-12, f"got {best:g}, expected {want:g} (tolerance {tol:g})"


def check_choice(final: str, expected: dict) -> tuple[bool, str]:
    """Exactly one of the options (or one of its aliases) must appear, and it must be the right one."""
    hits = []
    aliases = expected.get("aliases", {})
    for option in expected["options"]:
        words = [option] + list(aliases.get(option, []))
        if any(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", final or "", re.I) for w in words):
            hits.append(option)
    if len(hits) != 1:
        return False, f"ambiguous or no choice found ({hits})"
    return hits[0] == expected["value"], f"chose {hits[0]}, expected {expected['value']}"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%.$-]", " ", (s or "").lower())).strip()


def check_text(final: str, expected: dict) -> tuple[bool, str]:
    """Pass when any accepted string appears (after lower-casing and punctuation removal) or the regex matches."""
    if expected.get("regex"):
        ok = bool(re.search(expected["regex"], final or "", re.I))
        return ok, "regex matched" if ok else "regex did not match"
    accept = expected.get("accept") or []
    text = _norm(final)
    ok = any(_norm(a) and _norm(a) in text for a in accept)
    return ok, "accepted text found" if ok else f"none of {accept[:3]} found"


def check_expected(final: str, expected: dict, strict_numbers: bool = False) -> tuple[bool, str]:
    kind = expected.get("type")
    if kind == "number":
        return check_number(final, expected, strict_numbers)
    if kind == "choice":
        return check_choice(final, expected)
    if kind == "text":
        return check_text(final, expected)
    raise ValueError(f"unknown expected type {kind!r} (use number, choice or text)")


def extract_citations(text: str, pattern: str | None) -> list[str]:
    """Citations from the app's text, by a regex, taken from the SOURCES line when there is one."""
    if not pattern:
        return []
    text = text or ""
    parts = re.findall(r"sources?\s*[:\-]\s*(.+)", text, re.I)
    region = parts[-1] if parts else text
    seen, out = set(), []
    for m in re.finditer(pattern, region):
        c = m.group(0)
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out
