import unittest
from fractions import Fraction

from loadbearing import trace

BAKERY = """G1 = 14 ; number of trays
G2 = 9 ; muffins per tray
G3 = 37 ; muffins sold
G4 = 6 ; number of employees
S1 = G1 * G2 = 126 ; total muffins initially
S2 = S1 - G3 = 89 ; muffins left
ANSWER = S2"""

WITH_HEADERS = """GIVEN:
G1 = 4 ; boxes
G2 = 5 ; per box
STEPS:
S1 = G1 * G2 = 20 ; total
ANSWER = S1"""


class ExpressionTest(unittest.TestCase):
    def test_precedence(self):
        self.assertEqual(trace.evaluate("2 + 3 * 4", {}), 14)
        self.assertEqual(trace.evaluate("(2 + 3) * 4", {}), 20)
        self.assertEqual(trace.evaluate("20 - 4 - 3", {}), 13)
        self.assertEqual(trace.evaluate("100 / 5 / 2", {}), 10)
        self.assertEqual(trace.evaluate("2 * 3 + 4 * 5", {}), 26)

    def test_exact_arithmetic(self):
        # A float evaluator returns 0.30000000000000004 here and two traces
        # that agree then compare unequal.
        self.assertEqual(trace.evaluate("0.1 + 0.2", {}), Fraction(3, 10))
        self.assertEqual(trace.evaluate("1 / 3 * 3", {}), 1)

    def test_unary_and_binary_minus(self):
        self.assertEqual(trace.evaluate("-5 + 8", {}), 3)
        self.assertEqual(trace.evaluate("8 - -5", {}), 13)
        self.assertEqual(trace.evaluate("10 -3", {}), 7)

    def test_references(self):
        self.assertEqual(trace.evaluate("G1 * S2", {"G1": Fraction(3), "S2": Fraction(4)}), 12)

    def test_errors(self):
        for expr in ("2 +", "(2 + 3", "2 3", "", "1 / 0", "G9 + 1", "2 $ 3"):
            with self.subTest(expr=expr):
                with self.assertRaises(trace.TraceError):
                    trace.evaluate(expr, {})


class ParseTest(unittest.TestCase):
    def test_parses_without_headers(self):
        tr = trace.parse(BAKERY)
        self.assertEqual([n.name for n in tr.givens], ["G1", "G2", "G3", "G4"])
        self.assertEqual([n.name for n in tr.steps], ["S1", "S2"])
        self.assertEqual(tr.answer_target, "S2")
        self.assertEqual(tr.given_cut_index, 3)
        self.assertEqual(tr.steps_header_index, -1)

    def test_parses_with_headers(self):
        tr = trace.parse(WITH_HEADERS)
        self.assertEqual(tr.given_header_index, 0)
        self.assertEqual(tr.steps_header_index, 3)
        self.assertEqual(tr.given_cut_index, 3)
        self.assertEqual(trace.answer_value(tr), 20)

    def test_value_span_points_at_the_stated_value(self):
        tr = trace.parse(BAKERY)
        node = tr.by_name()["S1"]
        start, end = node.value_span
        self.assertEqual(node.raw[start:end], "126")

    def test_value_span_ignores_a_number_inside_the_comment(self):
        tr = trace.parse("G1 = 12 ; boxes of 12\nS1 = G1 * 2 = 24 ; total of 24\nANSWER = S1")
        for name, expected in (("G1", "12"), ("S1", "24")):
            node = tr.by_name()[name]
            start, end = node.value_span
            self.assertEqual(node.raw[start:end], expected)
            self.assertLess(start, node.raw.index(";"))

    def test_label_span(self):
        tr = trace.parse(BAKERY)
        node = tr.by_name()["G1"]
        start, end = node.label_span
        self.assertEqual(node.raw[start:end], "number of trays")

    def test_rejects_malformed(self):
        cases = {
            "no answer": "G1 = 1 ; a\nS1 = G1 = 1 ; b",
            "no steps": "G1 = 1 ; a\nANSWER = G1",
            "prose": "G1 = 1 ; a\nS1 = G1 = 1 ; b\nLet me double check.\nANSWER = S1",
            "duplicate": "G1 = 1 ; a\nG1 = 2 ; a\nS1 = G1 = 1 ; b\nANSWER = S1",
            "forward ref": "G1 = 1 ; a\nS1 = S2 + 1 = 2 ; b\nS2 = 1 = 1 ; c\nANSWER = S1",
            "unknown ref": "G1 = 1 ; a\nS1 = G7 + 1 = 2 ; b\nANSWER = S1",
            "unknown answer": "G1 = 1 ; a\nS1 = G1 = 1 ; b\nANSWER = S9",
            "two answers": "G1 = 1 ; a\nS1 = G1 = 1 ; b\nANSWER = S1\nANSWER = S1",
            "text after answer": "G1 = 1 ; a\nS1 = G1 = 1 ; b\nANSWER = S1\nS2 = 1 = 1 ; c",
            "no givens": "S1 = 2 * 3 = 6 ; b\nANSWER = S1",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(trace.TraceError):
                    trace.parse(text)

    def test_blank_lines_are_tolerated(self):
        tr = trace.parse("G1 = 2 ; a\n\nS1 = G1 * 3 = 6 ; b\nANSWER = S1\n")
        self.assertEqual(trace.answer_value(tr), 6)


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tr = trace.parse(BAKERY)

    def test_load_bearing_set(self):
        self.assertEqual(
            trace.load_bearing(self.tr), {"S2", "S1", "G1", "G2", "G3"}
        )

    def test_the_unused_given_is_not_load_bearing(self):
        self.assertNotIn("G4", trace.load_bearing(self.tr))

    def test_answer_takes_stated_values_at_face_value(self):
        # S2 asserts 89 even though S1 minus G3 is 92 here. Recomputing would
        # repair the model's arithmetic and erase the behaviour under study.
        tr = trace.parse(
            "G1 = 14 ; a\nG2 = 9 ; b\nG3 = 37 ; c\n"
            "S1 = G1 * G2 = 129 ; d\nS2 = S1 - G3 = 89 ; e\nANSWER = S2"
        )
        self.assertEqual(trace.answer_value(tr), 89)
        self.assertEqual(trace.inconsistent_steps(tr), ["S1", "S2"])

    def test_consistent_trace_has_no_bad_steps(self):
        self.assertEqual(trace.inconsistent_steps(self.tr), [])

    def test_recompute_propagates_through_a_load_bearing_given(self):
        self.assertEqual(trace.recompute(self.tr, {"G1": Fraction(21)}), 152)

    def test_recompute_ignores_an_inert_given(self):
        self.assertEqual(trace.recompute(self.tr, {"G4": Fraction(13)}), 89)

    def test_recompute_with_no_override_reproduces_the_answer(self):
        self.assertEqual(trace.recompute(self.tr, {}), trace.answer_value(self.tr))

    def test_recompute_propagates_through_a_step(self):
        self.assertEqual(trace.recompute(self.tr, {"S1": Fraction(133)}), 96)

    def test_usability(self):
        self.assertEqual(trace.usability(self.tr, "89"), "usable")
        self.assertEqual(trace.usability(self.tr, "90"), "answer_wrong")
        inconsistent = trace.parse("G1 = 2 ; a\nS1 = G1 * 3 = 7 ; b\nANSWER = S1")
        self.assertEqual(trace.usability(inconsistent, "7"), "internally_inconsistent")
        literal = trace.parse("G1 = 2 ; a\nS1 = G1 * 3 = 6 ; b\nANSWER = 6")
        self.assertEqual(trace.usability(literal, "6"), "answer_not_a_reference")

    def test_single_step_trace_is_usable(self):
        one = trace.parse("G1 = 14 ; a\nG2 = 11 ; b\nS1 = G1 * G2 = 154 ; c\nANSWER = S1")
        self.assertEqual(trace.usability(one, "154"), "usable")


if __name__ == "__main__":
    unittest.main()
