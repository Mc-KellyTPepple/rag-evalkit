"""Datasets and outputs are JSON Lines files.

dataset row  : {"id", "question", "answerable": true|false, "expected": {...}, "sources": [...], "tags": {...}}
output row   : {"id", "answer", "citations": [...], "seconds": 1.2, "error": null, "run": 0}
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field


class DatasetError(ValueError):
    pass


@dataclass
class Case:
    id: str
    question: str
    answerable: bool = True
    expected: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)
    tags: dict = field(default_factory=dict)


def read_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{path}:{n}: not valid JSON ({exc.msg})") from None
    return rows


def write_jsonl(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_dataset(path: str) -> list[Case]:
    cases, seen = [], set()
    for n, r in enumerate(read_jsonl(path), 1):
        for key in ("id", "question"):
            if key not in r:
                raise DatasetError(f"{path} row {n}: missing '{key}'")
        if r["id"] in seen:
            raise DatasetError(f"{path} row {n}: duplicate id {r['id']!r}")
        seen.add(r["id"])
        answerable = bool(r.get("answerable", True))
        expected = r.get("expected") or {}
        if answerable and not expected:
            raise DatasetError(f"{path} row {n}: answerable case {r['id']!r} needs an 'expected' block")
        cases.append(Case(r["id"], r["question"], answerable, expected, list(r.get("sources") or []), dict(r.get("tags") or {})))
    if not cases:
        raise DatasetError(f"{path} has no cases")
    return cases


def load_outputs(path: str) -> dict[str, list[dict]]:
    """Group output rows by case id (several runs of the same case are kept in order)."""
    out: dict[str, list[dict]] = {}
    for r in read_jsonl(path):
        if "id" not in r:
            raise DatasetError(f"{path}: an output row has no 'id'")
        out.setdefault(r["id"], []).append(r)
    return out
