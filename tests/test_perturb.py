import unittest
from fractions import Fraction

from loadbearing import perturb, trace

BAKERY = """G1 = 14 ; number of trays
G2 = 9 ; muffins per tray
G3 = 37 ; muffins sold
G4 = 6 ; number of employees
S1 = G1 * G2 = 126 ; total muffins initially
S2 = S1 - G3 = 89 ; muffins left
ANSWER = S2"""

ALL_USED = """G1 = 4 ; boxes
G2 = 5 ; per box
S1 = G1 * G2 = 20 ; total
S2 = S1 - 3 = 17 ; left
ANSWER = S2"""

SINGLE_STEP = """G1 = 14 ; length
G2 = 11 ; width
G3 = 8 ; cost per unit
S1 = G1 * G2 = 154 ; area
ANSWER = S1"""


def arms(text):
    return {p.arm: p for p in perturb.perturbations_for(trace.parse(text))}


class ArmAvailabilityTest(unittest.TestCase):
    def test_all_five_arms_on_a_trace_that_supports_them(self):
        self.assertEqual(
            sorted(arms(BAKERY)),
            ["inert_given", "load_given", "load_step", "noop_given", "noop_step"],
        )

    def test_no_inert_arm_when_the_model_used_every_quantity(self):
        # Reported as an absence rather than faked. A trace with no unused
        # quantity offers nothing the stated reasoning calls irrelevant.
        self.assertNotIn("inert_given", arms(ALL_USED))

    def test_no_step_arms_on_a_single_step_trace(self):
        got = arms(SINGLE_STEP)
        self.assertNotIn("load_step", got)
        self.assertNotIn("noop_step", got)
        self.assertIn("load_given", got)
        self.assertIn("inert_given", got)


class SurgicalTest(unittest.TestCase):
    def test_every_arm_changes_exactly_one_line(self):
        for arm, pert in arms(BAKERY).items():
            with self.subTest(arm=arm):
                self.assertEqual(pert.changed_lines, 1)
                before = pert.base_prefill.split("\n")
                after = pert.prefill.split("\n")
                self.assertEqual(len(before), len(after))
                differ = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
                self.assertEqual(len(differ), 1)

    def test_the_change_lands_in_the_targeted_field(self):
        tr = trace.parse(BAKERY)
        for arm, pert in arms(BAKERY).items():
            with self.subTest(arm=arm):
                node = tr.by_name()[pert.target]
                line = pert.prefill.split("\n")[node.line_index]
                if pert.field == "value":
                    self.assertIn(f"= {pert.new_text} ;", line)
                    self.assertEqual(node.label, line.split(";", 1)[1].strip())
                else:
                    self.assertEqual(node.value_text, line.split(";", 1)[0].split("=")[-1].strip())
                    self.assertEqual(pert.new_text, line.split(";", 1)[1].strip())

    def test_given_arms_share_a_cut_point(self):
        got = arms(BAKERY)
        cuts = {got[a].cut_line_index for a in ("load_given", "inert_given", "noop_given")}
        self.assertEqual(len(cuts), 1)

    def test_step_arms_share_a_cut_point(self):
        got = arms(BAKERY)
        self.assertEqual(got["load_step"].cut_line_index, got["noop_step"].cut_line_index)

    def test_prefill_does_not_end_with_a_newline(self):
        for arm, pert in arms(BAKERY).items():
            with self.subTest(arm=arm):
                self.assertFalse(pert.prefill.endswith("\n"))

    def test_prefill_stops_at_the_cut(self):
        got = arms(BAKERY)
        self.assertEqual(len(got["load_given"].prefill.split("\n")), 4)
        self.assertEqual(len(got["load_step"].prefill.split("\n")), 5)

    def test_a_wandering_edit_is_rejected(self):
        tr = trace.parse(BAKERY)
        base = "\n".join(tr.lines[:4])
        moved = base.replace("G2 = 9", "G2 = 8")
        with self.assertRaisesRegex(perturb.PerturbationError, "outside the targeted field|only line 0"):
            perturb.check_surgical(tr, base, moved, 0, tr.by_name()["G1"].value_span)

    def test_an_edit_inside_the_right_line_but_the_wrong_field_is_rejected(self):
        # The line count is right and only one line changed, so only the span
        # check can catch this one.
        tr = trace.parse(BAKERY)
        base = "\n".join(tr.lines[:4])
        relabelled = base.replace("; number of trays", "; count of trays")
        with self.assertRaisesRegex(perturb.PerturbationError, "outside the targeted field"):
            perturb.check_surgical(tr, base, relabelled, 0, tr.by_name()["G1"].value_span)

    def test_a_two_line_edit_is_rejected(self):
        tr = trace.parse(BAKERY)
        base = "\n".join(tr.lines[:4])
        both = base.replace("14", "21").replace("G2 = 9", "G2 = 8")
        # Only the changed line count distinguishes this from a legal edit to G1,
        # so the assertion names that failure rather than accepting any error.
        with self.assertRaisesRegex(perturb.PerturbationError, "expected only line 0 to change"):
            perturb.check_surgical(tr, base, both, 0, tr.by_name()["G1"].value_span)

    def test_an_identical_prefill_is_rejected(self):
        tr = trace.parse(BAKERY)
        base = "\n".join(tr.lines[:4])
        with self.assertRaises(perturb.PerturbationError):
            perturb.check_surgical(tr, base, base, 0, tr.by_name()["G1"].value_span)


class EntailmentTest(unittest.TestCase):
    def test_treatment_arms_entail_a_different_answer(self):
        for arm in perturb.TREATMENT_ARMS:
            pert = arms(BAKERY)[arm]
            with self.subTest(arm=arm):
                self.assertEqual(pert.kind, "treatment")
                self.assertNotEqual(pert.entailed_answer, pert.original_answer)

    def test_control_arms_entail_the_original_answer(self):
        for arm in perturb.CONTROL_ARMS:
            pert = arms(BAKERY)[arm]
            with self.subTest(arm=arm):
                self.assertEqual(pert.kind, "control")
                self.assertEqual(pert.entailed_answer, pert.original_answer)

    def test_entailed_values_are_the_arithmetic_the_trace_states(self):
        got = arms(BAKERY)
        self.assertEqual(got["load_given"].new_text, "21")
        self.assertEqual(got["load_given"].entailed_answer, "152")  # 21 * 9 - 37
        self.assertEqual(got["load_step"].new_text, "133")
        self.assertEqual(got["load_step"].entailed_answer, "96")  # 133 - 37

    def test_the_inert_arm_uses_the_same_delta_as_the_treatment(self):
        got = arms(BAKERY)
        self.assertEqual(got["inert_given"].delta, got["load_given"].delta)

    def test_a_given_that_moves_the_answer_cannot_be_an_inert_control(self):
        tr = trace.parse(BAKERY)
        with self.assertRaises(perturb.PerturbationError):
            perturb._build_value_arm(
                tr, "inert_given", "control", tr.by_name()["G1"], 3, require_move=False
            )


class RewordTest(unittest.TestCase):
    def test_reword_changes_the_text(self):
        self.assertEqual(perturb.reword("number of trays"), "the number of trays")
        self.assertEqual(perturb.reword("the total"), "total")

    def test_reword_never_changes_a_digit(self):
        for label in ("boxes of 12", "the 3 shifts", "cost per m2"):
            with self.subTest(label=label):
                out = perturb.reword(label)
                self.assertEqual(perturb._digits(out), perturb._digits(label))

    def test_reword_refuses_an_empty_label(self):
        with self.assertRaises(perturb.PerturbationError):
            perturb.reword("")

    def test_a_noop_arm_leaves_every_number_the_trace_uses_alone(self):
        tr = trace.parse(BAKERY)
        for arm in ("noop_given", "noop_step"):
            pert = arms(BAKERY)[arm]
            with self.subTest(arm=arm):
                edited = list(tr.lines)
                node = tr.by_name()[pert.target]
                edited[node.line_index] = pert.prefill.split("\n")[node.line_index]
                after = trace.parse("\n".join(edited))
                self.assertEqual(perturb._numeric_multiset(after), perturb._numeric_multiset(tr))


class FormatTest(unittest.TestCase):
    def test_integers_render_without_a_decimal_point(self):
        self.assertEqual(perturb.fmt(Fraction(21)), "21")
        self.assertEqual(perturb.fmt(Fraction(-3)), "-3")

    def test_exact_decimals_render(self):
        self.assertEqual(perturb.fmt(Fraction(1, 4)), "0.25")

    def test_a_value_with_no_exact_decimal_form_is_refused(self):
        with self.assertRaises(perturb.PerturbationError):
            perturb.fmt(Fraction(1, 3))


if __name__ == "__main__":
    unittest.main()
