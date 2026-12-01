"""Command line: evalkit run | grade | compare | selftest"""
from __future__ import annotations

import argparse
import json
import sys

from .cases import DatasetError, load_dataset, load_outputs, write_jsonl
from .grade import Options, compare, grade, summarize
from .report import render_html, text_summary
from .runner import run_live
from .selftest import run_selftest


def _options(a) -> Options:
    known = None
    if getattr(a, "known_sources", None):
        with open(a.known_sources, encoding="utf-8") as f:
            known = {ln.strip() for ln in f if ln.strip()}
    return Options(require_citations=a.require_citations, known_sources=known, citation_regex=a.citation_regex,
                   refusal_regex=a.refusal_regex, strict_numbers=a.strict_numbers)


def _common(p, outputs=True):
    p.add_argument("--dataset", required=True, help="JSONL file of cases")
    if outputs:
        p.add_argument("--outputs", required=True, help="JSONL file of the app's answers")
    p.add_argument("--require-citations", action="store_true", help="answered, answerable cases must cite a source")
    p.add_argument("--known-sources", help="text file, one valid source id per line; cited ids outside it are flagged")
    p.add_argument("--citation-regex", help="regex that finds citations in the answer text (used when outputs have no 'citations')")
    p.add_argument("--skip-missing", action="store_true", help="grade only cases that have an output (for partial runs); default counts them as errors")
    p.add_argument("--strict-numbers", action="store_true", help="fail answers that hedge with a second, different number (default accepts any matching number)")
    p.add_argument("--refusal-regex", help="regex that recognises a refusal (replaces the default phrases)")
    p.add_argument("--report", help="write a self-contained HTML report here")
    p.add_argument("--json", help="write the full summary as JSON here")
    p.add_argument("--title", default="Evaluation report")


def cmd_run(a) -> int:
    cases = load_dataset(a.dataset)
    headers = dict(h.split(":", 1) for h in (a.header or []))
    headers = {k.strip(): v.strip() for k, v in headers.items()}
    rows = []
    for row in run_live(cases, a.endpoint, a.body, a.answer_path, a.citations_path, a.final_path, headers, a.delay, a.timeout, a.limit, a.repeat,
                        progress=lambda m: print(m, file=sys.stderr)):
        rows.append(row)
        write_jsonl(a.out, rows)        # keep partial results if the run is interrupted
    print(f"wrote {len(rows)} answers to {a.out}")
    return 0 if rows else 1


def cmd_grade(a) -> int:
    opt = _options(a)
    cases = load_dataset(a.dataset)
    outputs = load_outputs(a.outputs)
    verdicts = grade(cases, outputs, opt, a.skip_missing)
    s = summarize(verdicts, opt)
    print(text_summary(s))
    st = run_selftest(cases, outputs, opt) if a.with_selftest else None
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({**s, "selftest": st} if st else s, f, indent=2)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(render_html(s, a.title, f"{a.dataset} / {a.outputs}", selftest=st))
    if a.min_accuracy is not None and (s["answer_accuracy"]["rate"] or 0) < a.min_accuracy:
        print(f"FAIL: answer accuracy {s['answer_accuracy']['rate']:.3f} is below {a.min_accuracy}", file=sys.stderr)
        return 2
    return 0


def cmd_compare(a) -> int:
    opt = _options(a)
    cases = load_dataset(a.dataset)
    base = grade(cases, load_outputs(a.baseline), opt, a.skip_missing)
    cand = grade(cases, load_outputs(a.candidate), opt, a.skip_missing)
    c = compare(base, cand)
    s = summarize(cand, opt)
    print(f"{c['paired']} paired cases: fixed {c['fixed']}, broken {c['broken']}, sign test p = {c['sign_test_p']:.4f}")
    print(c["verdict"])
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"compare": c, "candidate": s}, f, indent=2)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write(render_html(s, a.title, f"candidate {a.candidate} vs baseline {a.baseline}", compare=c))
    return 3 if (c["broken"] > c["fixed"] and c["sign_test_p"] < 0.05) else 0


def cmd_selftest(a) -> int:
    opt = _options(a)
    cases = load_dataset(a.dataset)
    outputs = load_outputs(a.outputs)
    st = run_selftest(cases, outputs, opt, a.seed)
    print(f"starting from {st['baseline_passing_cases']} passing cases")
    for name, r in st["mutations"].items():
        what = "false alarms" if r["expect"] is None else f"flagged as {r['expect']}"
        print(f"  {name:<22} applied {r['applied']:>4}  {r['caught']:>4} {what}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=2)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="evalkit", description="Honest evaluation for question-answering and RAG apps.")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="ask a live HTTP app every question in the dataset")
    r.add_argument("--dataset", required=True)
    r.add_argument("--endpoint", required=True)
    r.add_argument("--body", default='{"question": "{question}"}', help="JSON request body; {question} is replaced")
    r.add_argument("--answer-path", default="answer", help="dotted path to the answer in the JSON reply")
    r.add_argument("--citations-path", help="dotted path to a list of citations in the reply")
    r.add_argument("--final-path", help="dotted path to a short final answer in the reply (optional)")
    r.add_argument("--header", action="append", help="extra header 'Name: value' (repeatable)")
    r.add_argument("--delay", type=float, default=0.0, help="seconds to wait between questions")
    r.add_argument("--timeout", type=float, default=120.0)
    r.add_argument("--limit", type=int, help="only the first N cases")
    r.add_argument("--repeat", type=int, default=1, help="ask each question this many times (for consistency)")
    r.add_argument("--out", required=True)
    r.set_defaults(fn=cmd_run)

    g = sub.add_parser("grade", help="grade recorded answers")
    _common(g)
    g.add_argument("--with-selftest", action="store_true", help="also plant known faults and include the catch rates in the report")
    g.add_argument("--min-accuracy", type=float, help="exit with status 2 if answer accuracy is below this (0 to 1)")
    g.set_defaults(fn=cmd_grade)

    c = sub.add_parser("compare", help="paired comparison of two runs on the same dataset")
    _common(c, outputs=False)
    c.add_argument("--baseline", required=True)
    c.add_argument("--candidate", required=True)
    c.set_defaults(fn=cmd_compare)

    t = sub.add_parser("selftest", help="plant known faults and check the evaluator catches them")
    _common(t)
    t.add_argument("--seed", type=int, default=0)
    t.set_defaults(fn=cmd_selftest)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (DatasetError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
