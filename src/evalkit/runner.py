"""Ask a live HTTP app each question and record its answers (standard library only)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .cases import Case


def get_path(obj, path: str | None):
    """Follow a dotted path such as 'data.answer' or 'sources.0' through dicts and lists."""
    if not path:
        return None
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def build_body(template: str, question: str) -> bytes:
    """The template is JSON text containing the placeholder {question}; the question is JSON-escaped into it."""
    escaped = json.dumps(question)[1:-1]
    return template.replace("{question}", escaped).encode("utf-8")


class RateLimited(Exception):
    pass


def ask(endpoint: str, template: str, question: str, headers: dict, timeout: float, answer_path: str, citations_path: str | None,
        final_path: str | None = None) -> dict:
    req = urllib.request.Request(endpoint, data=build_body(template, question), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:200]
        if exc.code == 429:
            raise RateLimited(body) from None
        return {"answer": "", "error": f"HTTP {exc.code}: {body}", "seconds": round(time.monotonic() - t0, 2)}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {"answer": "", "error": f"{type(exc).__name__}: {str(exc)[:160]}", "seconds": round(time.monotonic() - t0, 2)}
    row = {"answer": get_path(payload, answer_path) or "", "seconds": round(time.monotonic() - t0, 2), "error": None}
    cites = get_path(payload, citations_path) if citations_path else None
    if cites is not None:
        row["citations"] = [str(c) for c in cites] if isinstance(cites, list) else [str(cites)]
    final = get_path(payload, final_path) if final_path else None
    if final:
        row["final_answer"] = str(final)
    return row


def run_live(cases: list[Case], endpoint: str, template: str, answer_path: str, citations_path: str | None = None,
             final_path: str | None = None, headers: dict | None = None, delay: float = 0.0, timeout: float = 120.0,
             limit: int | None = None, repeat: int = 1, progress=print):
    """Yield one output row per question (and per repeat). Stops cleanly if the app says 429 (rate limited)."""
    todo = cases[:limit] if limit else cases
    for r in range(repeat):
        for n, c in enumerate(todo, 1):
            try:
                row = ask(endpoint, template, c.question, headers or {}, timeout, answer_path, citations_path, final_path)
            except RateLimited as exc:
                progress(f"stopped: the app is rate limiting this client ({exc}). Recorded results so far are kept.")
                return
            row.update({"id": c.id, "run": r})
            progress(f"[{r * len(todo) + n}/{len(todo) * repeat}] {c.id} {'ERROR ' + row['error'] if row['error'] else 'ok'} ({row['seconds']}s)")
            yield row
            if delay:
                time.sleep(delay)
