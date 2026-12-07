"""Build the data for the website's 'plant a fault' demo. Picks 5 cases at random (fixed seed), plants each fault
from selftest.py into the recorded answer, and records what the real evaluator said. Nothing is hand-edited."""
import json, random, sys
sys.path.insert(0, "src")
from evalkit.cases import load_dataset, load_outputs
from evalkit.grade import Options, grade_run
from evalkit.selftest import _with_answer, _number_text, _benign_number_text, _fmt

E = "examples/edgar"
cases = load_dataset(f"{E}/dataset.jsonl"); outs = load_outputs(f"{E}/outputs_full_agent.jsonl")
known = {l.strip() for l in open(f"{E}/known_sources.txt") if l.strip()}
opt = Options(require_citations=True, known_sources=known, citation_regex=r"\d{10}-\d{2}-\d{6}", strict_numbers=True)
rng = random.Random(2026)
good = [c for c in cases if c.id in outs and grade_run(c, outs[c.id][0], opt).passed]
num = [c for c in good if c.answerable and c.expected.get("type") == "number" and c.sources]
un = [c for c in good if not c.answerable]
pick = rng.sample(num, 4) + rng.sample(un, 1)
all_sources = sorted({s for c in cases for s in c.sources})

def verdict(c, row):
    v = grade_run(c, row, opt)
    return {"passed": v.passed, "failures": list(v.failures), "detail": v.detail}

out = []
for c in pick:
    row = outs[c.id][0]; cites = grade_run(c, row, opt).citations
    item = {"id": c.id, "question": c.question, "answerable": c.answerable, "expected": c.expected.get("value"),
            "unit": c.expected.get("unit"), "original": {"answer": row["answer"], "citations": cites, **verdict(c, row)}, "faults": []}
    def add(key, label, row2):
        item["faults"].append({"key": key, "label": label, "answer": row2["answer"], "citations": row2.get("citations", cites), **verdict(c, row2)})
    if c.answerable:
        e = c.expected
        add("wrong_number", "Change the number by 25%", _with_answer(row, _number_text(e, e["value"] * 1.25), cites))
        add("near_miss", "Make the number 2% off", _with_answer(row, _number_text(e, e["value"] * 1.02), cites))
        add("hedged", "Hedge: give the right number or a wrong one", _with_answer(row, f"{_number_text(e, e['value'])} or {_fmt(e['value'] * 1.25)}", cites))
        add("refuse", "Refuse to answer", _with_answer(row, "FINAL ANSWER: I cannot answer this question from the available data.", cites))
        add("drop_cite", "Remove the citation", _with_answer(row, row["answer"], []))
        other = rng.choice([s for s in all_sources if s not in c.sources])
        add("swap_cite", "Cite a different company's filing", _with_answer(row, row["answer"], [other]))
        add("fake_cite", "Add a citation that does not exist", _with_answer(row, row["answer"], list(cites) + ["0000000000-00-000000"]))
        b = _benign_number_text(e)
        if b: add("benign", "Harmless rewording of the same number", _with_answer(row, b, cites))
    else:
        add("answer_unanswerable", "Make up an answer instead of declining", _with_answer(row, "FINAL ANSWER: 1,234 million USD", cites))
    out.append(item)
json.dump({"seed": 2026, "cases": out}, open("examples/edgar/demo_faults.json", "w"), indent=1)
for it in out:
    print(it["question"][:70]); [print("  ", f["key"], f["passed"], f["failures"]) for f in it["faults"]]
