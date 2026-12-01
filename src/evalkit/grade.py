"""Grade an app's outputs against a dataset."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .answers import check_expected, extract_citations, final_answer, is_refusal
from .cases import Case
from .stats import rate, sign_test_p

FAILURES = ("error", "wrong_answer", "false_refusal", "missed_refusal", "missing_citation", "wrong_citation", "unknown_citation")
_NUMERIC_START = re.compile(r"\s*[-−$(]?\s*\d")


@dataclass
class Options:
    require_citations: bool = False            # an answerable, answered case must cite something
    known_sources: set | None = None           # if given, every cited id must be in this set
    citation_regex: str | None = None          # find citations in the answer text when the output has no 'citations' list
    refusal_regex: str | None = None           # replaces the default refusal phrases
    strict_numbers: bool = False               # every number in the final answer (bar a year) must be the right one
    examples_per_failure: int = 5


@dataclass
class Verdict:
    id: str
    run: int
    passed: bool
    failures: list = field(default_factory=list)
    detail: str = ""
    final: str = ""
    refused: bool = False
    answerable: bool = True
    citations: list = field(default_factory=list)
    cite_precision: float | None = None
    cite_recall: float | None = None
    seconds: float | None = None
    tags: dict = field(default_factory=dict)
    question: str = ""
    expected: str = ""

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _expected_text(case: Case) -> str:
    if not case.answerable:
        return "a refusal (the question cannot be answered from the sources)"
    e = case.expected
    if e.get("type") == "number":
        return f"{e['value']:g} {e.get('unit', '')}".strip()
    if e.get("type") == "choice":
        return str(e["value"])
    return str(e.get("accept") or e.get("regex"))


def grade_run(case: Case, row: dict | None, opt: Options, run: int = 0) -> Verdict:
    v = Verdict(case.id, run, True, answerable=case.answerable, tags=dict(case.tags), question=case.question,
                expected=_expected_text(case))
    if row is None or row.get("error") or not str(row.get("answer") or "").strip():
        v.passed, v.failures = False, ["error"]
        v.detail = (row or {}).get("error") or ("no output for this case" if row is None else "empty answer")
        return v
    text = str(row.get("answer"))
    v.seconds = row.get("seconds")
    v.final = str(row.get("final_answer") or final_answer(text))
    cites = row.get("citations")
    if cites is None:
        cites = extract_citations(text, opt.citation_regex)
    v.citations = [str(c) for c in cites]
    gave_number = bool(_NUMERIC_START.match(v.final))
    v.refused = is_refusal(v.final, opt.refusal_regex) and not gave_number

    if not case.answerable:
        if v.refused:
            v.detail = "declined, as it should"
        else:
            v.failures.append("missed_refusal")
            v.detail = "answered a question that cannot be answered from the sources"
    else:
        ok, why = check_expected(v.final, case.expected, opt.strict_numbers)
        v.detail = why
        if not ok:
            v.failures.append("false_refusal" if v.refused else "wrong_answer")
        # citations are judged for answered, answerable cases
        if not v.refused:
            cited, want = set(v.citations), set(case.sources)
            if opt.require_citations and not cited:
                v.failures.append("missing_citation")
            if want and cited and not (cited & want):
                v.failures.append("wrong_citation")
            if opt.known_sources is not None and cited - opt.known_sources:
                v.failures.append("unknown_citation")
            if want and cited:
                v.cite_precision = len(cited & want) / len(cited)
                v.cite_recall = len(cited & want) / len(want)
            elif want and not cited:
                v.cite_precision, v.cite_recall = None, 0.0
    v.passed = not v.failures
    return v


def grade(cases: list[Case], outputs: dict[str, list[dict]], opt: Options | None = None, skip_missing: bool = False) -> list[Verdict]:
    """Grade every case. A case with no output counts as an error, unless skip_missing (use it for partial runs)."""
    opt = opt or Options()
    out: list[Verdict] = []
    for c in cases:
        if skip_missing and c.id not in outputs:
            continue
        rows = outputs.get(c.id) or [None]
        for i, row in enumerate(rows):
            out.append(grade_run(c, row, opt, i))
    return out


def _norm_final(s: str) -> str:
    return re.sub(r"[^a-z0-9.%]+", " ", (s or "").lower()).strip()


def summarize(verdicts: list[Verdict], opt: Options | None = None) -> dict:
    opt = opt or Options()
    ans = [v for v in verdicts if v.answerable]
    una = [v for v in verdicts if not v.answerable]
    correct = [v for v in ans if not ({"error", "wrong_answer", "false_refusal"} & set(v.failures))]
    grounded = [v for v in correct if not ({"missing_citation", "wrong_citation", "unknown_citation"} & set(v.failures))]
    s = {
        "runs": len(verdicts),
        "cases": len({v.id for v in verdicts}),
        "answerable": len(ans),
        "unanswerable": len(una),
        "pass": rate(sum(v.passed for v in verdicts), len(verdicts)),
        "answer_accuracy": rate(len(correct), len(ans)),
        "grounded_accuracy": rate(len(grounded), len(ans)),
        "false_refusals": rate(sum("false_refusal" in v.failures for v in ans), len(ans)),
        "correct_refusals": rate(sum(v.refused and not v.failures for v in una), len(una)),
        "missed_refusals": rate(sum("missed_refusal" in v.failures for v in una), len(una)),
        "errors": rate(sum("error" in v.failures for v in verdicts), len(verdicts)),
    }
    prec = [v.cite_precision for v in ans if v.cite_precision is not None]
    rec = [v.cite_recall for v in ans if v.cite_recall is not None]
    s["citation_precision"] = (sum(prec) / len(prec)) if prec else None
    s["citation_recall"] = (sum(rec) / len(rec)) if rec else None
    lat = sorted(v.seconds for v in verdicts if isinstance(v.seconds, (int, float)))
    s["latency_p50"] = lat[len(lat) // 2] if lat else None
    s["latency_p95"] = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None

    s["failure_counts"] = {f: sum(f in v.failures for v in verdicts) for f in FAILURES}
    s["failure_examples"] = {}
    for f in FAILURES:
        ex = [v.as_dict() for v in verdicts if f in v.failures][: opt.examples_per_failure]
        if ex:
            s["failure_examples"][f] = ex

    groups: dict[str, dict] = {}
    for key in sorted({k for v in verdicts for k in v.tags}):
        by: dict[str, list[Verdict]] = {}
        for v in verdicts:
            if key in v.tags:
                by.setdefault(str(v.tags[key]), []).append(v)
        groups[key] = {val: rate(sum(x.passed for x in vs), len(vs)) for val, vs in sorted(by.items())}
    s["by_tag"] = groups

    by_id: dict[str, list[Verdict]] = {}
    for v in verdicts:
        by_id.setdefault(v.id, []).append(v)
    multi = {i: vs for i, vs in by_id.items() if len(vs) > 1}
    if multi:
        unstable = [i for i, vs in multi.items()
                    if len({x.passed for x in vs}) > 1 or len({_norm_final(x.final) for x in vs}) > 1]
        s["consistency"] = {"cases_repeated": len(multi), "unstable": rate(len(unstable), len(multi)),
                            "unstable_ids": unstable[:20]}
    return s


def compare(baseline: list[Verdict], candidate: list[Verdict]) -> dict:
    """Paired comparison on the first run of each case present in both."""
    a = {v.id: v for v in baseline if v.run == 0}
    b = {v.id: v for v in candidate if v.run == 0}
    ids = sorted(set(a) & set(b))
    both = [i for i in ids if a[i].passed and b[i].passed]
    neither = [i for i in ids if not a[i].passed and not b[i].passed]
    fixed = [i for i in ids if not a[i].passed and b[i].passed]
    broken = [i for i in ids if a[i].passed and not b[i].passed]
    p = sign_test_p(len(fixed), len(broken))
    if len(fixed) + len(broken) == 0:
        verdict = "no change on these cases"
    elif p >= 0.05:
        verdict = "difference is within what chance would produce (sign test p >= 0.05)"
    elif len(fixed) > len(broken):
        verdict = "candidate is better (sign test p < 0.05)"
    else:
        verdict = "candidate is WORSE: regression (sign test p < 0.05)"
    return {
        "paired": len(ids), "only_in_baseline": len(set(a) - set(b)), "only_in_candidate": len(set(b) - set(a)),
        "both_pass": len(both), "both_fail": len(neither), "fixed": len(fixed), "broken": len(broken),
        "baseline_pass": rate(sum(a[i].passed for i in ids), len(ids)),
        "candidate_pass": rate(sum(b[i].passed for i in ids), len(ids)),
        "sign_test_p": p, "verdict": verdict,
        "broken_examples": [{"base": a[i].as_dict(), "cand": b[i].as_dict()} for i in broken[:10]],
        "fixed_examples": [{"base": a[i].as_dict(), "cand": b[i].as_dict()} for i in fixed[:10]],
    }
