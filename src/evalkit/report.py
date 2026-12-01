"""Self-contained HTML report (no external files) and a short text summary."""
from __future__ import annotations

from html import escape

from .stats import pct

CSS = """
:root{--bg:#fff;--fg:#14181f;--mut:#5b6573;--line:#e3e7ee;--card:#f6f8fb;--ok:#1a7f4b;--bad:#b42318;--acc:#3b4bc8}
@media(prefers-color-scheme:dark){:root{--bg:#0f1218;--fg:#e8ecf2;--mut:#9aa6b6;--line:#262d3a;--card:#171c26;--ok:#4cc38a;--bad:#ff7a70;--acc:#8fa0ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:28px 16px 60px}h1{font-size:1.6rem;margin:0 0 4px}h2{font-size:1.15rem;margin:30px 0 10px;border-bottom:1px solid var(--line);padding-bottom:6px}
.mut{color:var(--mut)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}.card b{display:block;font-size:1.5rem}
.card small{color:var(--mut)}table{width:100%;border-collapse:collapse;font-size:.92rem}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:600}.bad{color:var(--bad);font-weight:600}.ok{color:var(--ok);font-weight:600}
details{border:1px solid var(--line);border-radius:10px;margin:8px 0;background:var(--card)}summary{cursor:pointer;padding:9px 12px;font-weight:600}
.ex{padding:8px 12px;border-top:1px solid var(--line)}.ex p{margin:2px 0}code{font:.86rem ui-monospace,Consolas,monospace;word-break:break-word}
"""

FAIL_HELP = {
    "error": "The app returned an error, nothing, or an empty answer.",
    "wrong_answer": "It answered, but the answer does not match the expected one.",
    "false_refusal": "It declined to answer a question that has an answer in the sources.",
    "missed_refusal": "It answered a question that cannot be answered from the sources (a made-up answer).",
    "missing_citation": "It gave an answer without citing any source.",
    "wrong_citation": "None of the sources it cited is a source that supports the expected answer.",
    "unknown_citation": "It cited a source that does not exist in the known source list.",
}


def _rate(r: dict) -> str:
    if not r or r["n"] == 0:
        return "n/a"
    return f"{pct(r['rate'])} <small>({r['k']}/{r['n']}, 95% CI {pct(r['lo'])} to {pct(r['hi'])})</small>"


def _card(title: str, r: dict | None, note: str = "") -> str:
    big = "n/a" if not r or r["n"] == 0 else pct(r["rate"])
    sub = "" if not r or r["n"] == 0 else f"{r['k']}/{r['n']} · CI {pct(r['lo'])} to {pct(r['hi'])}"
    return f"<div class='card'><small>{escape(title)}</small><b>{big}</b><small>{escape(sub)} {escape(note)}</small></div>"


def _example(v: dict) -> str:
    cites = ", ".join(v.get("citations") or []) or "none"
    return (f"<div class='ex'><p><b>{escape(v['id'])}</b> <span class='mut'>{escape(v.get('question', ''))}</span></p>"
            f"<p>Expected: <code>{escape(str(v.get('expected', '')))}</code></p>"
            f"<p>Got: <code>{escape(str(v.get('final', ''))[:300])}</code></p>"
            f"<p class='mut'>{escape(str(v.get('detail', '')))} · cited: {escape(cites)}</p></div>")


def render_html(summary: dict, title: str = "Evaluation report", meta: str = "", compare: dict | None = None,
                selftest: dict | None = None) -> str:
    s = summary
    parts = [f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{escape(title)}</title><style>{CSS}</style><main>",
             f"<h1>{escape(title)}</h1><p class='mut'>{escape(meta)} · {s['cases']} cases, {s['runs']} graded runs ({s['answerable']} answerable, {s['unanswerable']} unanswerable)</p>"]
    cards = [
        _card("Correct on answerable questions", s["answer_accuracy"]),
        _card("Correct and properly cited", s["grounded_accuracy"]),
        _card("Correctly declined (unanswerable)", s["correct_refusals"]),
        _card("Answered when it should have declined", s["missed_refusals"]),
        _card("Declined when it had the answer", s["false_refusals"]),
        _card("Errors", s["errors"]),
    ]
    parts.append("<div class='grid'>" + "".join(cards) + "</div>")
    extra = []
    if s.get("citation_precision") is not None:
        extra.append(f"citation precision {pct(s['citation_precision'])}, recall {pct(s['citation_recall'])} (on cases that list expected sources)")
    if s.get("latency_p50") is not None:
        extra.append(f"latency median {s['latency_p50']}s, 95th percentile {s['latency_p95']}s")
    if extra:
        parts.append("<p class='mut'>" + " · ".join(escape(x) for x in extra) + "</p>")

    parts.append("<h2>Failure types</h2><table><tr><th>Type</th><th>Count</th><th>Meaning</th></tr>")
    for f, n in s["failure_counts"].items():
        cls = "bad" if n else "ok"
        parts.append(f"<tr><td>{escape(f)}</td><td class='{cls}'>{n}</td><td class='mut'>{escape(FAIL_HELP[f])}</td></tr>")
    parts.append("</table>")

    for key, groups in s.get("by_tag", {}).items():
        parts.append(f"<h2>Pass rate by {escape(key)}</h2><table><tr><th>{escape(key)}</th><th>Pass rate</th></tr>")
        for val, r in groups.items():
            parts.append(f"<tr><td>{escape(val)}</td><td>{_rate(r)}</td></tr>")
        parts.append("</table>")

    if s.get("consistency"):
        c = s["consistency"]
        parts.append(f"<h2>Consistency</h2><p>{c['cases_repeated']} cases were asked more than once. Unstable (answer or verdict changed between runs): {_rate(c['unstable'])}.</p>")

    parts.append("<h2>Failure examples</h2>")
    if not s["failure_examples"]:
        parts.append("<p class='ok'>No failures in this run.</p>")
    for f, ex in s["failure_examples"].items():
        parts.append(f"<details open><summary>{escape(f)} ({s['failure_counts'][f]})</summary>{''.join(_example(v) for v in ex)}</details>")

    if compare:
        c = compare
        parts.append("<h2>Comparison with a baseline</h2>")
        parts.append(f"<p>{c['paired']} cases in both runs. Baseline pass {_rate(c['baseline_pass'])}; candidate pass {_rate(c['candidate_pass'])}.</p>")
        parts.append(f"<table><tr><th>Both pass</th><th>Fixed</th><th>Broken</th><th>Both fail</th><th>Sign test p</th></tr><tr><td>{c['both_pass']}</td><td class='ok'>{c['fixed']}</td><td class='bad'>{c['broken']}</td><td>{c['both_fail']}</td><td>{c['sign_test_p']:.4f}</td></tr></table>")
        parts.append(f"<p><b>{escape(c['verdict'])}</b></p>")
        if c["broken_examples"]:
            parts.append("<details><summary>Cases that got worse</summary>" + "".join(_example(x["cand"]) for x in c["broken_examples"]) + "</details>")

    if selftest:
        parts.append("<h2>Does this evaluator catch broken apps?</h2><p class='mut'>Known faults were planted into answers that currently pass, and harmless rewordings of correct answers were tried. "
                     f"Starting from {selftest['baseline_passing_cases']} passing cases.</p><table><tr><th>Test</th><th>Applied</th><th>Result</th></tr>")
        for name, r in selftest["mutations"].items():
            what = "false alarms" if r["expect"] is None else f"flagged as {r['expect']}"
            parts.append(f"<tr><td>{escape(name)}</td><td>{r['applied']}</td><td>{r['caught']} {escape(what)} ({pct(r['rate'])})</td></tr>")
        parts.append("</table>")
    parts.append("<p class='mut'>Generated by rag-evalkit. Intervals are 95% Wilson intervals; small samples have wide intervals.</p></main>")
    return "".join(parts)


def text_summary(s: dict) -> str:
    def line(name, r):
        return f"{name:<42}{pct(r['rate']) if r['n'] else 'n/a':>8}  ({r['k']}/{r['n']})"
    out = [line("Correct on answerable questions", s["answer_accuracy"]),
           line("Correct and properly cited", s["grounded_accuracy"]),
           line("Correctly declined (unanswerable)", s["correct_refusals"]),
           line("Answered when it should have declined", s["missed_refusals"]),
           line("Declined when it had the answer", s["false_refusals"]),
           line("Errors", s["errors"])]
    bad = {k: v for k, v in s["failure_counts"].items() if v}
    out.append("Failure types: " + (", ".join(f"{k}={v}" for k, v in bad.items()) if bad else "none"))
    return "\n".join(out)
