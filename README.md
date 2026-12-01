# rag-evalkit

Honest, dependency-free evaluation for question-answering and RAG apps. Point it at an app (or at recorded answers) and it
reports, with confidence intervals and real failure examples:

- **Correctness** against expected answers (numbers with tolerances and units, multiple choice, accepted text)
- **Refusals**: does it decline questions it cannot answer, and does it wrongly decline ones it can?
- **Citations**: missing, pointing at the wrong source, or citing a source that does not exist
- **Consistency**: ask the same question several times; do answers or verdicts flip?
- **Regressions**: a paired comparison of two runs, with an exact sign test, listing the cases that got worse
- **A self-test of the evaluator itself**: it plants known faults into answers and counts how many it catches

Standard library only (Python 3.10+, tested on 3.10, 3.12 and 3.13). Nothing to install, no API key, no model calls: the checks are deterministic rules.

```bash
pip install .            # or run from a checkout with PYTHONPATH=src
evalkit grade --dataset cases.jsonl --outputs answers.jsonl --require-citations --report report.html
```

## Files

A dataset is JSON Lines, one case per line:

```json
{"id": "q1", "question": "What was revenue in FY2023, in USD millions?", "answerable": true,
 "expected": {"type": "number", "value": 36852, "unit": "millions", "tolerance_rel": 0.005},
 "sources": ["0001018724-26-000004"], "tags": {"tier": 1}}
{"id": "q2", "question": "What was revenue in FY2028?", "answerable": false}
```

`expected.type` is `number` (`unit`: `millions`, `percent`, `count` or `raw`; `tolerance_rel` or `tolerance_abs`),
`choice` (`options`, `value`, optional `aliases`) or `text` (`accept` list or `regex`). `sources` are the ids that support the answer.
`tags` become breakdown tables. Answers are JSON Lines too: `{"id", "answer", "citations": [...], "seconds", "error"}`.
If the answer text carries a `FINAL ANSWER:` line it is used; otherwise everything before `SOURCES:`. If there is no `citations`
list, `--citation-regex` pulls citations out of the text.

## Commands

| Command | What it does |
|---|---|
| `evalkit run` | Asks a live HTTP app every question (`--endpoint`, `--body`, `--answer-path`, `--citations-path`, `--delay`, `--repeat`). Stops cleanly on HTTP 429 and keeps what it has. |
| `evalkit grade` | Grades recorded answers; prints a summary, writes JSON and a self-contained HTML report (`--with-selftest` adds the catch rates). `--min-accuracy` makes it a CI gate. |
| `evalkit compare` | Paired comparison of `--baseline` and `--candidate`; exit status 3 on a statistically significant regression. |
| `evalkit selftest` | Plants faults into passing answers and reports how many the evaluator flags. |

Useful flags: `--require-citations`, `--known-sources file.txt`, `--strict-numbers`, `--skip-missing` (partial runs), `--refusal-regex`.

## Worked example: EDGAR Analyst

[EDGAR Analyst](https://github.com/Mc-KellyTPepple/edgar-analyst) answers questions about SEC 10-K filings with cited sources.
`examples/edgar/convert.py` turns its question files and recorded runs into this format: 342 questions (328 answerable, 14 that
should be declined), a main set and two held-out sets. Everything below is reproducible from the files in `examples/edgar/`.

**EDGAR Analyst, recorded runs** (`reports/full_agent.html`):

| Check | Result |
|---|---|
| Correct on answerable questions | 328/328 (95% CI 98.8% to 100%) |
| Correct and properly cited | 328/328 |
| Correctly declined unanswerable questions | 14/14 (CI 78.5% to 100%) |
| Citation precision / recall | 100% / 98.9% |
| Errors, false refusals, made-up answers | 0, 0, 0 |

The toolkit found **no failures** in these recorded runs, which matches what the EDGAR repo reports. That is a statement about
these 342 questions and nothing more: the questions are generated from the same filings the app indexes, so they do not show how
it handles questions phrased by a stranger.

**Against the same model with no tools (closed book)**, 164 questions both answered (`reports/compare.html`): the app fixed 154
cases and broke none (exact sign test, p < 1e-40); the closed-book model gets 26 of 150 answerable questions right (17.3%),
wrongly declines 56 and invents an answer to 4 of the 14 unanswerable ones. The failure examples are in `reports/closed_book.html`.

**Does the evaluator catch broken apps?** Starting from the 342 passing EDGAR answers, `evalkit selftest` plants faults
(`examples/edgar/selftest.json`):

| Planted fault | Applied | Flagged correctly |
|---|---|---|
| Wrong number (25% to 100% off) | 246 | 246 |
| Near miss (2% off, outside the tolerance) | 227 | 227 |
| Hedged answer ("right number or a wrong one") | 246 | 246 with `--strict-numbers`, **0** without |
| Wrong choice | 82 | 82 |
| Refusal of an answerable question | 328 | 328 |
| Answer to an unanswerable question | 14 | 14 |
| Citations removed | 328 | 328 |
| Citation swapped for another filing | 328 | 328 |
| Citation to a filing that does not exist | 328 | 328 |
| **False alarms** on harmless rewordings (billions for millions, an alias for a ticker, "percent" for "%") | 328 | **0** |

These faults are blunt. A subtle wrong answer that happens to contain the right number is still beyond what rule-based checks
can see (see Limits).

**Agreement with the app's own grader**: on the same recorded answers the toolkit's correctness verdicts match EDGAR's stored
`correct` flag in 342 of 342 cases for the app and 164 of 164 for the closed-book run
(`examples/edgar/agreement.py`). The two graders were written by the same person with similar rules, so this shows consistency,
not independence.

**A live run** (`.github/workflows/live-edgar.yml`, manual only) asks the deployed service four questions twice and records the
timings and answers in `examples/edgar/live_*`. It is deliberately tiny: the service allows 10 requests per hour per visitor and
has a daily cap, and the point is to show live mode working, not to measure the app again.

## Live check against the running service

One manual run of the `live-edgar` workflow asked the deployed EDGAR Analyst service 4 questions, twice each (8 requests, 0 errors). All 8 passed: 6 of 6 answerable answers correct and cited to the right filing, and 2 of 2 questions about a future year correctly refused. Median latency was 1.2 s; the slowest request took 42 s (a cold start on the first-time lookup). Results are in `examples/edgar/live_summary.json` and `examples/edgar/reports/live.html`.

This is a small smoke test, not an accuracy estimate: with 8 requests the 95% interval for "all pass" is still 68% to 100%. The second pass of each question returned in about 0.15 s, which suggests the service caches answers, so the repeat is not an independent sample and says little about consistency. The 342-case recorded evaluation above is the real measurement.

## What changed after the first runs

- The first self-test showed **328 of 328 false alarms** on harmless rewordings. The cause was the self-test, not the grader: its
  rewritten answers had dropped the `SOURCES:` line, so the grader rightly reported missing citations. Fixed, with a regression
  test for citations that live only in the answer text.
- A planted "hedged" answer (the right number next to a wrong one) **passed 246 of 246** times, because by default any matching
  number counts. `--strict-numbers` fixes it and is used for the published reports; the default stays lenient because answers
  that legitimately state several numbers would otherwise fail.
- A first near-miss test counted 11 misses that were not misses: the dataset's own tolerance allowed those values. The test now
  plants a near-miss only when it falls outside the tolerance.

## Limits

- The checks are rules, not a language model. They cannot tell whether a long free-text answer is faithful; the `text` type only
  looks for accepted strings. Use it where answers are short and checkable (figures, choices, names, refusals).
- Citation checks verify that cited ids exist and overlap the expected sources. They do not read the cited passage.
- A refusal is recognised by phrases (`--refusal-regex` replaces them). An app that declines in unusual words will be scored as
  having answered.
- Intervals are Wilson intervals; with 14 unanswerable questions the interval on the refusal rate is wide, and the report says so.
- Timing figures from recorded runs are whatever the app recorded, not measurements made here.

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v    # 22 tests, including a fake HTTP app for the live runner
python examples/edgar/convert.py /path/to/edgar-analyst    # rebuild the example files
```

MIT licence.
