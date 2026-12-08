"""Behavioral checks using synthetic inputs; no clinical validation."""
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from healthcare_rule_engine import evaluate_checkin


class RuleEngineTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(
            (ROOT / "examples" / "sample_checkin.json").read_text(encoding="utf-8")
        )

    def with_headache(self):
        self.data["symptoms"] = [{
            "name": "headache", "severity_0_to_10": 3,
            "onset_at_utc": "2026-12-07T23:00:00Z", "duration_minutes": 60,
            "progression": "stable", "pattern": "intermittent",
            "details": {
                "pain_location": "unilateral", "pain_quality": "pulsating",
                "routine_activity_worsens_or_is_avoided": True,
                "associated_symptoms": []
            }
        }]

    def test_complete_sample_has_no_input_issues(self):
        r = evaluate_checkin(self.data)
        self.assertEqual(r["workflow_status"], "draft_evidence_ready_for_review")
        self.assertEqual(r["input_quality"]["missing_required_fields"], [])
        self.assertEqual(r["possible_patterns_for_review"], [])
        self.assertEqual(r["medicine_recommendation"]["status"], "not_generated")

    def test_missing_required_field_requests_answers(self):
        del self.data["daily_context"]["sleep_hours"]
        r = evaluate_checkin(self.data)
        self.assertIn("daily_context.sleep_hours", r["input_quality"]["missing_required_fields"])
        self.assertEqual(r["workflow_status"], "additional_review_answers_required")

    def test_missing_safety_answer_is_unknown(self):
        del self.data["safety"]["loss_of_consciousness"]
        r = evaluate_checkin(self.data)
        self.assertIn("safety.loss_of_consciousness", r["red_flag_review"]["unknown_fields"])
        self.assertEqual(r["workflow_status"], "additional_review_answers_required")

    def test_no_symptoms_conflicts_with_selected_headache(self):
        self.with_headache()
        self.data["symptoms"].append({"name": "no_current_symptoms"})
        r = evaluate_checkin(self.data)
        self.assertTrue(any("exclusive" in s for s in r["input_quality"]["symptom_input_issues"]))
        self.assertEqual(r["workflow_status"], "additional_review_answers_required")

    def test_invalid_wellbeing_is_reported(self):
        self.data["daily_context"]["overall_wellbeing_1_to_5"] = 99
        r = evaluate_checkin(self.data)
        self.assertIn("daily_context.overall_wellbeing_1_to_5", r["input_quality"]["invalid_fields"])

    def test_each_safety_flag_escalates_and_suppresses_patterns(self):
        self.with_headache()
        for flag in self.data["safety"]:
            with self.subTest(flag=flag):
                data = deepcopy(self.data)
                data["safety"][flag] = True
                r = evaluate_checkin(data)
                self.assertEqual(r["workflow_status"], "medical_review_required")
                self.assertEqual(r["possible_patterns_for_review"], [])
                self.assertEqual(len(r["red_flag_review"]["triggered_rules"]), 1)

    def test_pattern_preserves_conflicting_evidence(self):
        self.with_headache()
        self.data["symptoms"][0]["details"]["pain_location"] = "bilateral"
        r = evaluate_checkin(self.data)
        card = next(c for c in r["possible_patterns_for_review"]
                    if c["rule_id"] == "HA_PATTERN_MIGRAINE_001")
        self.assertTrue(any(e["field"] == "headache.pain_location"
                            for e in card["conflicting_evidence"]))

    def test_missing_pattern_field_remains_missing(self):
        self.with_headache()
        del self.data["symptoms"][0]["details"]["pain_quality"]
        r = evaluate_checkin(self.data)
        for card in r["possible_patterns_for_review"]:
            self.assertIn("headache.pain_quality", card["missing_fields"])

    def test_environment_card_requires_every_linkage_confirmation(self):
        self.with_headache()
        self.data["environment"]["anomaly_flag"] = True
        flags = ["crew_exposure_confirmed", "location_match_confirmed",
                 "symptom_exposure_time_overlap_confirmed", "measurement_quality_accepted"]
        self.data["environment_linkage"] = dict.fromkeys(flags, True)
        def has_card(data):
            return any(c["rule_id"] == "CONTEXT_ENVIRONMENT_001"
                       for c in evaluate_checkin(data)["context_cards"])
        self.assertTrue(has_card(self.data))
        for flag in flags:
            with self.subTest(flag=flag):
                data = deepcopy(self.data)
                del data["environment_linkage"][flag]
                self.assertFalse(has_card(data))

    def test_input_is_not_modified(self):
        before = deepcopy(self.data)
        evaluate_checkin(self.data)
        self.assertEqual(self.data, before)

    @unittest.expectedFailure
    def test_unknown_safety_string_should_request_answers(self):
        # Known defect: only None/missing is currently recorded as unknown.
        self.data["safety"]["loss_of_consciousness"] = "unknown"
        r = evaluate_checkin(self.data)
        self.assertEqual(r["workflow_status"], "additional_review_answers_required")

    @unittest.expectedFailure
    def test_conflicting_legacy_and_current_headache_should_be_reported(self):
        # Known defect: legacy data silently overrides current symptom data.
        self.with_headache()
        self.data["headache"] = {"present": False}
        r = evaluate_checkin(self.data)
        self.assertEqual(r["workflow_status"], "additional_review_answers_required")


if __name__ == "__main__":
    unittest.main()
