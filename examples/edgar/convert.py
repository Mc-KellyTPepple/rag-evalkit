"""Turn the EDGAR Analyst repo's question files and recorded runs into rag-evalkit files.

Usage: python convert.py /path/to/edgar-analyst
Writes: dataset.jsonl, outputs_full_agent.jsonl, outputs_closed_book.jsonl, known_sources.txt
Source: https://github.com/Mc-KellyTPepple/edgar-analyst (questions are generated from public SEC filings).
"""
import json
import os
import sqlite3
import sys

root = sys.argv[1]
here = os.path.dirname(os.path.abspath(__file__))


def read(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def convert(q, split):
    a = q["answer"]
    kind = a["kind"]
    case = {"id": q["id"], "question": q["question"], "tags": {"tier": q["tier"], "type": q["type"], "split": split}}
    if kind == "abstain":
        case["answerable"] = False
        return case
    case["answerable"] = True
    if kind == "usd_millions":
        case["expected"] = {"type": "number", "value": a["value"], "unit": "millions", "tolerance_rel": a["tolerance_rel"]}
    elif kind == "percent":
        case["expected"] = {"type": "number", "value": a["value"], "unit": "percent", "tolerance_abs": a["tolerance_abs"]}
    elif kind == "count":
        case["expected"] = {"type": "number", "value": a["value"], "unit": "count", "tolerance_rel": a["tolerance_rel"]}
    elif kind == "choice":
        case["expected"] = {"type": "choice", "value": a["value"], "options": a["options"], "aliases": a.get("aliases", {})}
    else:
        raise SystemExit(f"unknown kind {kind}")
    case["sources"] = sorted({e["accession"] for e in q.get("evidence", []) if e.get("accession")})
    return case


files = [("questions.jsonl", "main"), ("text_questions.jsonl", "main"), ("heldout_questions.jsonl", "heldout"), ("heldout2_questions.jsonl", "heldout2")]
cases = []
for name, split in files:
    cases += [convert(q, split) for q in read(os.path.join(root, "evals", name))]
ids = [c["id"] for c in cases]
assert len(ids) == len(set(ids)), "duplicate question ids"

wanted = set(ids)


def outputs(files):
    rows = {}
    for name in files:
        for r in read(os.path.join(root, "evals", "results", name)):
            if r["id"] in wanted:
                rows[r["id"]] = {"id": r["id"], "answer": r.get("response") or "", "seconds": r.get("seconds"), "error": r.get("error")}
    return list(rows.values())


def dump(name, rows):
    with open(os.path.join(here, name), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


dump("dataset.jsonl", cases)
dump("outputs_full_agent.jsonl", outputs(["full_agent.jsonl", "full_agent_heldout.jsonl", "full_agent_heldout2.jsonl"]))
dump("outputs_closed_book.jsonl", outputs(["closed_book.jsonl"]))

acc = set()
for db, sql in (("deploy/data/facts.db", "select accession from filings union select accession from facts"), ("deploy/data/text.db", "select distinct accession from chunks")):
    con = sqlite3.connect(os.path.join(root, db))
    acc |= {r[0] for r in con.execute(sql) if r[0]}
with open(os.path.join(here, "known_sources.txt"), "w") as f:
    f.write("\n".join(sorted(acc)) + "\n")
print(f"{len(cases)} cases, {len(acc)} known filings")
