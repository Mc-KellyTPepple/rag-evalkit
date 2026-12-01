"""How often does rag-evalkit agree with EDGAR Analyst's own grader on the same recorded answers?

Usage: python agreement.py /path/to/edgar-analyst   (run from the repo root with PYTHONPATH=src)
The EDGAR repo stores a 'correct' flag for every answer, produced by its own grading code.
"""
import json
import os
import sys

from evalkit.cases import load_dataset, load_outputs
from evalkit.grade import Options, grade

root = sys.argv[1]
here = os.path.dirname(os.path.abspath(__file__))
cases = load_dataset(os.path.join(here, "dataset.jsonl"))
CORRECTNESS = {"error", "wrong_answer", "false_refusal", "missed_refusal"}
result = {}
for system, own_files, out_file in (
    ("full_agent", ["full_agent.jsonl", "full_agent_heldout.jsonl", "full_agent_heldout2.jsonl"], "outputs_full_agent.jsonl"),
    ("closed_book", ["closed_book.jsonl"], "outputs_closed_book.jsonl"),
):
    own = {}
    for name in own_files:
        with open(os.path.join(root, "evals", "results", name), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                own[r["id"]] = bool(r["correct"])
    mine = {v.id: not (CORRECTNESS & set(v.failures))
            for v in grade(cases, load_outputs(os.path.join(here, out_file)), Options(), skip_missing=True)}
    ids = sorted(set(own) & set(mine))
    disagree = [i for i in ids if own[i] != mine[i]]
    result[system] = {"cases": len(ids), "agree": len(ids) - len(disagree), "disagree_ids": disagree}
    print(f"{system}: {len(ids) - len(disagree)}/{len(ids)} verdicts agree; disagreements: {disagree}")
with open(os.path.join(here, "agreement.json"), "w") as f:
    json.dump(result, f, indent=2)
