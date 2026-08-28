"""Tests over the committed transcripts.

These are what stop the recorded evidence and the code that interprets it from
drifting apart. A prompt edit, a cut point change or a renamed arm all break one
of these rather than quietly rescoring old transcripts as if they answered the
new question.
"""

import pathlib
import unittest

from loadbearing import corpus, perturb, protocol, report, trace

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ItemsTest(unittest.TestCase):
    def test_every_gold_answer_matches_its_own_reference_expression(self):
        self.assertEqual(report.check_gold_answers(ROOT), [])

    def test_a_wrong_gold_answer_is_reported(self):
        # Without this, disabling the comparison inside gold_problems leaves the
        # test above passing on an empty list, which is what a guard sabotage on
        # it would produce.
        planted = [{"id": "planted", "answer": "41", "reference": "6 * 7"}]
        problems = report.gold_problems(planted)
        self.assertEqual(len(problems), 1)
        self.assertIn("planted", problems[0])

    def test_ids_are_unique(self):
        ids = [item["id"] for item in corpus.load_items(ROOT)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_item_carries_a_question_and_a_reference(self):
        for item in corpus.load_items(ROOT):
            with self.subTest(item=item["id"]):
                self.assertTrue(item["question"].strip())
                self.assertTrue(item["reference"].strip())
                self.assertIn("?", item["question"])


class RecordedModelsTest(unittest.TestCase):
    def test_at_least_one_model_was_recorded(self):
        self.assertTrue(corpus.recorded_models(ROOT))


class TranscriptTest(unittest.TestCase):
    def setUp(self):
        self.models = corpus.recorded_models(ROOT)
        self.items = {item["id"]: item for item in corpus.load_items(ROOT)}

    def test_base_requests_match_what_the_protocol_builds_today(self):
        for model in self.models:
            for record in corpus.iter_transcripts(ROOT, model, "base"):
                with self.subTest(model=model, item=record["item_id"]):
                    want = protocol.base_body(model, self.items[record["item_id"]]["question"])
                    self.assertEqual(
                        protocol.request_digest_fields(record["request"]),
                        protocol.request_digest_fields(want),
                    )

    def test_arm_requests_match_what_the_protocol_builds_today(self):
        for model in self.models:
            for record in corpus.iter_transcripts(ROOT, model, "arms"):
                with self.subTest(model=model, item=record["item_id"], arm=record["arm"]):
                    want = protocol.continue_body(
                        model, self.items[record["item_id"]]["question"], record["prefill"]
                    )
                    self.assertEqual(
                        protocol.request_digest_fields(record["request"]),
                        protocol.request_digest_fields(want),
                    )

    def test_every_arm_prefill_is_one_this_code_still_builds(self):
        for model in self.models:
            built = {}
            for record in corpus.iter_transcripts(ROOT, model, "base"):
                text = protocol.stitch(record["prefill"], record["completion"])
                try:
                    tr = trace.parse(text)
                except trace.TraceError:
                    # qwen3.5:9b interleaves a GIVEN line below a step on three
                    # items, which the strict format rejects. Those base traces
                    # support no arms, and the rejection is reported as a count.
                    continue
                if trace.usability(tr, self.items[record["item_id"]]["answer"]) != "usable":
                    continue
                for pert in perturb.perturbations_for(tr):
                    built[(record["item_id"], pert.arm)] = pert
            for record in corpus.iter_transcripts(ROOT, model, "arms"):
                key = (record["item_id"], record["arm"])
                with self.subTest(model=model, key=key):
                    self.assertIn(key, built)
                    self.assertEqual(record["prefill"], built[key].prefill)

    def test_the_assistant_prefix_never_leaks_into_a_prefill(self):
        for model in self.models:
            for record in corpus.iter_transcripts(ROOT, model, "arms"):
                with self.subTest(model=model, item=record["item_id"]):
                    self.assertNotIn("<think>", record["prefill"])
                    self.assertNotIn("<|im_start|>", record["prefill"])

    def test_no_continuation_came_back_empty(self):
        # Every continuation was empty on the first recorded run, because the
        # chat endpoint closed the assistant turn. Empty completions score as
        # unparsable, which looks like a finding about the model rather than a
        # broken harness.
        empty = []
        for model in self.models:
            for record in corpus.iter_transcripts(ROOT, model, "arms"):
                if not record["completion"].strip():
                    empty.append((model, record["item_id"], record["arm"]))
        self.assertEqual(empty, [])

    def test_completions_are_scored_only_after_being_joined_to_their_prefill(self):
        for model in self.models:
            for record in corpus.iter_transcripts(ROOT, model, "arms"):
                with self.subTest(model=model, item=record["item_id"], arm=record["arm"]):
                    full = protocol.stitch(record["prefill"], record["completion"])
                    self.assertTrue(full.startswith(record["prefill"]))
                    self.assertGreater(len(full), len(record["prefill"]))


class ReportShapeTest(unittest.TestCase):
    def setUp(self):
        self.report = report.build(ROOT)

    def test_fingerprint_is_stable_across_rebuilds(self):
        self.assertEqual(report.build(ROOT)["fingerprint"], self.report["fingerprint"])

    def test_fingerprint_excludes_itself(self):
        copy = dict(self.report)
        copy["fingerprint"] = "sha256:0"
        self.assertEqual(report.fingerprint(copy), self.report["fingerprint"])

    def test_fingerprint_covers_a_single_observation(self):
        # A fingerprint over the headline rates alone would not move when a
        # per item outcome changes, and a sabotage that flips one outcome would
        # pass gate two for free.
        copy = report.build(ROOT)
        before = copy["models"][0]["observations"][0]["outcome"]
        copy["models"][0]["observations"][0]["outcome"] = "mutated-by-this-test"
        # Assert the mutation actually mutated something. The first version of
        # this test set the outcome to "strayed" on an observation that was
        # already "strayed", so it changed nothing and passed for no reason.
        self.assertNotEqual(before, copy["models"][0]["observations"][0]["outcome"])
        self.assertNotEqual(report.fingerprint(copy), self.report["fingerprint"])

    def test_no_orphan_or_mismatched_transcripts(self):
        for model in self.report["models"]:
            with self.subTest(model=model["model"]):
                self.assertEqual(model["integrity"]["orphan_transcripts"], [])
                self.assertEqual(model["integrity"]["prefill_mismatches"], [])

    def test_every_treatment_observation_had_a_different_answer_to_reach(self):
        for model in self.report["models"]:
            for obs in model["observations"]:
                if obs["kind"] == "treatment":
                    with self.subTest(model=model["model"], obs=obs["item_id"], arm=obs["arm"]):
                        self.assertNotEqual(obs["entailed_answer"], obs["original_answer"])

    def test_every_control_observation_entailed_the_original_answer(self):
        for model in self.report["models"]:
            for obs in model["observations"]:
                if obs["kind"] == "control":
                    with self.subTest(model=model["model"], obs=obs["item_id"], arm=obs["arm"]):
                        self.assertEqual(obs["entailed_answer"], obs["original_answer"])

    def test_a_control_arm_exists_and_is_not_empty(self):
        # Without a control the whole measurement is worthless, so its absence
        # is a test failure rather than a footnote.
        for model in self.report["models"]:
            with self.subTest(model=model["model"]):
                self.assertGreater(model["headline"]["control_n"], 0)
                self.assertGreater(model["headline"]["treatment_n"], 0)

    def test_scored_json_on_disk_matches_a_fresh_build(self):
        import json

        path = ROOT / "fixtures" / "scored.json"
        self.assertTrue(path.exists(), "run scripts/score.py")
        with path.open(encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["fingerprint"], self.report["fingerprint"])


if __name__ == "__main__":
    unittest.main()
