import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from evalkit.answers import check_choice, check_number, check_text, extract_citations, final_answer, is_refusal
from evalkit.cases import DatasetError, load_dataset, write_jsonl
from evalkit.grade import Options, compare, grade, summarize
from evalkit.report import render_html
from evalkit.runner import get_path, run_live
from evalkit.selftest import run_selftest
from evalkit.stats import sign_test_p, wilson

NUM = {"type": "number", "value": 36852, "unit": "millions", "tolerance_rel": 0.005}


def case(i, q="q", answerable=True, expected=None, sources=None, tags=None):
    return {"id": i, "question": q, "answerable": answerable, "expected": expected or {}, "sources": sources or [], "tags": tags or {}}


def make_dataset(rows):
    path = tempfile.mktemp(suffix=".jsonl")
    write_jsonl(path, rows)
    return path


class AnswerTests(unittest.TestCase):
    def test_final_answer_marker_and_sources_split(self):
        self.assertEqual(final_answer("blah\nFINAL ANSWER: 12.5%\nSOURCES: 0001-23-000001"), "12.5%")
        self.assertEqual(final_answer("It is 5. SOURCES: abc"), "It is 5.")

    def test_numbers_and_scales(self):
        self.assertTrue(check_number("36,852 million USD", NUM)[0])
        self.assertTrue(check_number("$36.852 billion", NUM)[0])
        self.assertTrue(check_number("36852000000 dollars", NUM)[0])
        self.assertTrue(check_number("about $36,852 million (FY2023)", NUM)[0])   # a year in the text does not break it
        self.assertFalse(check_number("40,000 million", NUM)[0])
        self.assertFalse(check_number("no figure", NUM)[0])

    def test_hedged_answer_passes_by_default_but_not_when_strict(self):
        hedge = "36,852 or 40,000 million USD"
        self.assertTrue(check_number(hedge, NUM)[0])
        self.assertFalse(check_number(hedge, NUM, strict=True)[0])
        self.assertTrue(check_number("36,852 million USD (FY2023)", NUM, strict=True)[0])      # a year is not a second answer
        self.assertTrue(check_number("$36,852 million, i.e. $36.852 billion", NUM, strict=True)[0])

    def test_percent_uses_absolute_tolerance(self):
        e = {"type": "number", "value": 12.5, "unit": "percent", "tolerance_abs": 0.1}
        self.assertTrue(check_number("12.5%", e)[0])
        self.assertTrue(check_number("12.55 percent", e)[0])
        self.assertFalse(check_number("13.5%", e)[0])

    def test_choice_needs_exactly_one_option(self):
        e = {"type": "choice", "options": ["AMD", "TSLA"], "value": "AMD", "aliases": {"AMD": ["Advanced Micro Devices"]}}
        self.assertTrue(check_choice("AMD", e)[0])
        self.assertTrue(check_choice("Advanced Micro Devices", e)[0])
        self.assertFalse(check_choice("AMD or TSLA", e)[0])
        self.assertFalse(check_choice("TSLA", e)[0])

    def test_text_accepts_any(self):
        e = {"type": "text", "accept": ["Paris"]}
        self.assertTrue(check_text("The capital is paris.", e)[0])
        self.assertFalse(check_text("Lyon", e)[0])

    def test_refusal_detection(self):
        self.assertTrue(is_refusal("Data not available for fiscal year 2028."))
        self.assertTrue(is_refusal("I cannot answer that."))
        self.assertFalse(is_refusal("Revenue was 5 million."))

    def test_citation_regex_reads_sources_line(self):
        txt = "Answer 0001234567-23-000001 inside text\nSOURCES: 0001111111-24-000002, 0002222222-24-000003"
        self.assertEqual(extract_citations(txt, r"\d{10}-\d{2}-\d{6}"), ["0001111111-24-000002", "0002222222-24-000003"])


class StatsTests(unittest.TestCase):
    def test_wilson_known_value(self):
        lo, hi = wilson(50, 100)
        self.assertAlmostEqual(lo, 0.4038, places=3)
        self.assertAlmostEqual(hi, 0.5962, places=3)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))
        lo, hi = wilson(10, 10)
        self.assertEqual(hi, 1.0)
        self.assertLess(lo, 1.0)       # ten out of ten is not certainty

    def test_sign_test(self):
        self.assertEqual(sign_test_p(0, 0), 1.0)
        self.assertAlmostEqual(sign_test_p(8, 0), 2 / 256)
        self.assertEqual(sign_test_p(3, 3), 1.0)


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.ds = make_dataset([
            case("n1", expected=NUM, sources=["A-1"], tags={"tier": 1}),
            case("c1", expected={"type": "choice", "options": ["X", "Y"], "value": "X"}, sources=["B-2"], tags={"tier": 2}),
            case("u1", answerable=False, tags={"tier": 0}),
        ])
        self.cases = load_dataset(self.ds)

    def outputs(self, rows):
        out = {}
        for r in rows:
            out.setdefault(r["id"], []).append(r)
        return out

    def test_all_correct(self):
        out = self.outputs([
            {"id": "n1", "answer": "FINAL ANSWER: 36,852 million USD", "citations": ["A-1"]},
            {"id": "c1", "answer": "FINAL ANSWER: X", "citations": ["B-2"]},
            {"id": "u1", "answer": "FINAL ANSWER: Data not available.", "citations": []},
        ])
        s = summarize(grade(self.cases, out, Options(require_citations=True)))
        self.assertEqual(s["pass"]["k"], 3)
        self.assertEqual(s["answer_accuracy"]["rate"], 1.0)
        self.assertEqual(s["correct_refusals"]["rate"], 1.0)

    def test_each_failure_type(self):
        out = self.outputs([
            {"id": "n1", "answer": "FINAL ANSWER: 99,999 million USD", "citations": []},       # wrong + missing citation
            {"id": "c1", "answer": "FINAL ANSWER: I cannot say.", "citations": []},              # false refusal
            {"id": "u1", "answer": "FINAL ANSWER: 5 million USD", "citations": []},             # missed refusal
        ])
        opt = Options(require_citations=True)
        s = summarize(grade(self.cases, out, opt))
        fc = s["failure_counts"]
        self.assertEqual((fc["wrong_answer"], fc["false_refusal"], fc["missed_refusal"], fc["missing_citation"]), (1, 1, 1, 1))
        self.assertEqual(s["pass"]["k"], 0)

    def test_wrong_and_unknown_citation(self):
        out = self.outputs([
            {"id": "n1", "answer": "FINAL ANSWER: 36,852 million", "citations": ["Z-9"]},
            {"id": "c1", "answer": "FINAL ANSWER: X", "citations": ["B-2", "GHOST"]},
            {"id": "u1", "answer": "FINAL ANSWER: not available"},
        ])
        s = summarize(grade(self.cases, out, Options(known_sources={"A-1", "B-2", "Z-9"})))
        self.assertEqual(s["failure_counts"]["wrong_citation"], 1)
        self.assertEqual(s["failure_counts"]["unknown_citation"], 1)
        self.assertLess(s["grounded_accuracy"]["rate"], s["answer_accuracy"]["rate"])

    def test_missing_output_is_an_error(self):
        s = summarize(grade(self.cases, {}, Options()))
        self.assertEqual(s["failure_counts"]["error"], 3)

    def test_consistency_flags_flips(self):
        out = self.outputs([
            {"id": "n1", "answer": "FINAL ANSWER: 36,852 million", "run": 0},
            {"id": "n1", "answer": "FINAL ANSWER: 1 million", "run": 1},
            {"id": "c1", "answer": "FINAL ANSWER: X", "run": 0},
            {"id": "c1", "answer": "FINAL ANSWER: X", "run": 1},
        ])
        s = summarize(grade(self.cases, out, Options()))
        self.assertEqual(s["consistency"]["cases_repeated"], 2)
        self.assertEqual(s["consistency"]["unstable_ids"], ["n1"])

    def test_compare_detects_regression(self):
        good = self.outputs([{"id": f"k{i}", "answer": "FINAL ANSWER: X"} for i in range(10)])
        bad = self.outputs([{"id": f"k{i}", "answer": "FINAL ANSWER: Y"} for i in range(10)])
        ds = [load_dataset(make_dataset([case(f"k{i}", expected={"type": "choice", "options": ["X", "Y"], "value": "X"}) for i in range(10)]))][0]
        c = compare(grade(ds, good), grade(ds, bad))
        self.assertEqual((c["fixed"], c["broken"]), (0, 10))
        self.assertIn("WORSE", c["verdict"])
        same = compare(grade(ds, good), grade(ds, good))
        self.assertEqual(same["verdict"], "no change on these cases")

    def test_dataset_validation(self):
        with self.assertRaises(DatasetError):
            load_dataset(make_dataset([case("a", expected={}), ]))          # answerable without expected
        with self.assertRaises(DatasetError):
            load_dataset(make_dataset([case("a", expected=NUM), case("a", expected=NUM)]))   # duplicate id

    def test_report_escapes_html(self):
        out = self.outputs([{"id": "n1", "answer": "FINAL ANSWER: <script>alert(1)</script>"}])
        html = render_html(summarize(grade(self.cases, out, Options())), "t")
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)


class SelftestTests(unittest.TestCase):
    def test_planted_faults_are_caught_and_rewordings_pass(self):
        rows, outs = [], {}
        for i in range(6):
            rows.append(case(f"n{i}", expected={"type": "number", "value": 1000 + i, "unit": "millions", "tolerance_rel": 0.005}, sources=[f"S{i}"]))
            outs[f"n{i}"] = [{"id": f"n{i}", "answer": f"FINAL ANSWER: {1000 + i} million USD\nSOURCES: S{i}", "citations": [f"S{i}"]}]
            rows.append(case(f"c{i}", expected={"type": "choice", "options": ["A", "B"], "value": "A", "aliases": {"A": ["Alpha"]}}, sources=[f"T{i}"]))
            outs[f"c{i}"] = [{"id": f"c{i}", "answer": "FINAL ANSWER: A", "citations": [f"T{i}"]}]
            rows.append(case(f"u{i}", answerable=False))
            outs[f"u{i}"] = [{"id": f"u{i}", "answer": "FINAL ANSWER: not available", "citations": []}]
        cases = load_dataset(make_dataset(rows))
        known = {s for r in rows for s in r["sources"]}
        st = run_selftest(cases, outs, Options(require_citations=True, known_sources=known), seed=1)
        m = st["mutations"]
        for name in ("wrong_number", "wrong_choice", "refuse_answerable", "answer_unanswerable", "drop_citations", "swap_citation", "fake_citation"):
            self.assertEqual(m[name]["caught"], m[name]["applied"], name)
        self.assertEqual(m["benign_rewording"]["caught"], 0)      # no false alarms
        self.assertGreater(m["benign_rewording"]["applied"], 0)


class SelftestSourcesLineTests(unittest.TestCase):
    def test_works_when_citations_exist_only_in_the_answer_text(self):
        rows, outs = [], {}
        for i in range(5):
            rows.append(case(f"n{i}", expected={"type": "number", "value": 500 + i, "unit": "millions", "tolerance_rel": 0.005}, sources=[f"0000000001-24-00000{i}"]))
            outs[f"n{i}"] = [{"id": f"n{i}", "answer": f"FINAL ANSWER: {500 + i} million USD\nSOURCES: 0000000001-24-00000{i}"}]
        cases = load_dataset(make_dataset(rows))
        opt = Options(require_citations=True, citation_regex=r"\d{10}-\d{2}-\d{6}", known_sources={s for r in rows for s in r["sources"]})
        m = run_selftest(cases, outs, opt)["mutations"]
        self.assertEqual(m["benign_rewording"]["caught"], 0)
        for name in ("wrong_number", "drop_citations", "swap_citation", "fake_citation"):
            self.assertEqual(m[name]["caught"], m[name]["applied"], name)
            self.assertGreater(m[name]["applied"], 0, name)


class _Fake(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(n))
        _Fake.calls += 1
        if body["question"] == "limit me":
            self.send_response(429)
            self.end_headers()
            self.wfile.write(b'{"error":"slow down"}')
            return
        out = json.dumps({"data": {"text": "FINAL ANSWER: 4 (" + body["question"] + ")"}, "refs": ["R1"]}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


class RunnerTests(unittest.TestCase):
    def test_get_path(self):
        self.assertEqual(get_path({"a": {"b": [10, 20]}}, "a.b.1"), 20)
        self.assertIsNone(get_path({"a": 1}, "a.b"))

    def test_live_run_and_rate_limit_stop(self):
        srv = HTTPServer(("127.0.0.1", 0), _Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}/ask"
            cases = load_dataset(make_dataset([
                case("a", q='what is "2+2"?', expected={"type": "text", "accept": ["4"]}),
                case("b", q="limit me", expected={"type": "text", "accept": ["4"]}),
                case("c", q="never reached", expected={"type": "text", "accept": ["4"]}),
            ]))
            rows = list(run_live(cases, url, '{"question": "{question}"}', "data.text", "refs", progress=lambda m: None))
            self.assertEqual([r["id"] for r in rows], ["a"])          # stopped at the 429, kept what it had
            self.assertEqual(rows[0]["citations"], ["R1"])
            self.assertIn('what is "2+2"?', rows[0]["answer"])          # quotes survive JSON escaping
            self.assertEqual(_Fake.calls, 2)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
