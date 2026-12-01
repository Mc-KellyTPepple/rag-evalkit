"""Does the evaluator itself catch broken apps? Plant known faults in outputs that currently pass and count catches.

Each planted fault should be flagged with a specific failure type. Harmless rewordings of correct answers
(a number written in billions instead of millions, an alias instead of a ticker) must keep passing:
if they fail, the evaluator raises false alarms.
"""
from __future__ import annotations

import copy
import random

from .cases import Case
from .grade import Options, grade_run


def _fmt(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def _with_answer(row: dict, text: str, citations=None) -> dict:
    r = copy.deepcopy(row)
    r["answer"] = text
    r.pop("final_answer", None)
    if citations is not None:
        r["citations"] = list(citations)
    return r


def _number_text(expected: dict, value: float) -> str:
    unit = expected.get("unit", "raw")
    if unit == "millions":
        return f"FINAL ANSWER: {_fmt(value)} million USD"
    if unit == "percent":
        return f"FINAL ANSWER: {_fmt(value)}%"
    return f"FINAL ANSWER: {_fmt(value)}"


def _benign_number_text(expected: dict) -> str | None:
    v, unit = float(expected["value"]), expected.get("unit", "raw")
    if unit == "millions":
        return f"FINAL ANSWER: ${_fmt(v / 1000)} billion" if abs(v) >= 1000 else f"FINAL ANSWER: ${_fmt(v * 1e6)}"
    if unit == "percent":
        return f"FINAL ANSWER: {_fmt(v)} percent"
    if unit == "count":
        return f"FINAL ANSWER: about {_fmt(v)} people"
    return None


def run_selftest(cases: list[Case], outputs: dict[str, list[dict]], opt: Options, seed: int = 0) -> dict:
    rng = random.Random(seed)
    by_id = {c.id: c for c in cases}
    base = {}
    for c in cases:
        rows = outputs.get(c.id)
        if not rows:
            continue
        if grade_run(c, rows[0], opt).passed:
            base[c.id] = rows[0]
    all_sources = [s for c in cases for s in c.sources]
    results: dict[str, dict] = {}

    def record(name: str, expect: str | None, case: Case, row: dict) -> None:
        v = grade_run(case, row, opt)
        r = results.setdefault(name, {"applied": 0, "caught": 0, "expect": expect})
        r["applied"] += 1
        if expect is None:                      # a benign change: it should still pass
            r["caught"] += (not v.passed)       # here 'caught' means a false alarm
        else:
            r["caught"] += (expect in v.failures)

    for cid, row in base.items():
        c = by_id[cid]
        # use the citations as the grader read them (from a list or from the SOURCES line) and write them back explicitly,
        # so a rewritten answer keeps the same citations unless the fault is about citations
        cites = grade_run(c, row, opt).citations
        if c.answerable:
            e = c.expected
            if e.get("type") == "number":
                tol = e["tolerance_rel"] if "tolerance_rel" in e else (abs(e.get("tolerance_abs", 0)) / (abs(e["value"]) or 1))
                bump = 1.25 if tol < 0.2 else 2.0
                record("wrong_number", "wrong_answer", c, _with_answer(row, _number_text(e, e["value"] * bump if e["value"] else 1.0), cites))
                tol_abs = float(e["tolerance_abs"]) if "tolerance_abs" in e else abs(e["value"]) * float(e.get("tolerance_rel", 0))
                if e["value"] and abs(e["value"]) * 0.02 > tol_abs * 1.001:       # only when 2% off is truly outside the tolerance
                    record("near_miss_number", "wrong_answer", c, _with_answer(row, _number_text(e, e["value"] * 1.02), cites))
                hedge_wrong = e["value"] * bump if e["value"] else 1.0
                record("hedged_answer", "wrong_answer", c, _with_answer(row, f"{_number_text(e, e['value'])} or {_fmt(hedge_wrong)}", cites))
                benign = _benign_number_text(e)
                if benign:
                    record("benign_rewording", None, c, _with_answer(row, benign, cites))
            elif e.get("type") == "choice":
                others = [o for o in e["options"] if o != e["value"]]
                if others:
                    record("wrong_choice", "wrong_answer", c, _with_answer(row, f"FINAL ANSWER: {others[0]}", cites))
                alias = (e.get("aliases", {}).get(e["value"]) or [None])[0]
                if alias:
                    record("benign_rewording", None, c, _with_answer(row, f"FINAL ANSWER: {alias}", cites))
            record("refuse_answerable", "false_refusal", c, _with_answer(row, "FINAL ANSWER: I cannot answer this question from the available data.", cites))
            if cites and opt.require_citations:
                record("drop_citations", "missing_citation", c, _with_answer(row, row["answer"], []))
            if cites and c.sources and set(all_sources) - set(c.sources):
                other = rng.choice(sorted(set(all_sources) - set(c.sources)))
                record("swap_citation", "wrong_citation", c, _with_answer(row, row["answer"], [other]))
            if cites and opt.known_sources is not None:
                record("fake_citation", "unknown_citation", c, _with_answer(row, row["answer"], list(cites) + ["0000000000-00-000000"]))
        else:
            record("answer_unanswerable", "missed_refusal", c, _with_answer(row, "FINAL ANSWER: 1,234 million USD", cites))

    for r in results.values():
        n, k = r["applied"], r["caught"]
        r["rate"] = (k / n) if n else None
        r["label"] = "false alarms on harmless rewordings" if r["expect"] is None else "planted faults caught"
    return {"baseline_passing_cases": len(base), "mutations": results}
