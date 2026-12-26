import unittest

import pandas as pd

from scripts.update_checkpoint_ground_component import _projection_chronological_masks

from scripts.update_checkpoint_ground_component import merge_ground_component


class GroundComponentMergeTests(unittest.TestCase):
    def test_projection_training_uses_2024_and_keeps_2025_holdout(self):
        transitions = pd.DataFrame({
            "date": ["2023-12-31", "2024-01-01", "2024-12-31", "2025-01-01", "2026-06-01", None]
        })
        train, test = _projection_chronological_masks(transitions)
        self.assertEqual(train.tolist(), [True, True, True, False, False, False])
        self.assertEqual(test.tolist(), [False, False, False, True, True, False])
        self.assertFalse((train & test).any())

    def setUp(self):
        self.base = {
            "model_type": "checkpoint_scenario_browser_numeric_v1",
            "model": {"weights": [1.0, 2.0]},
            "innings_score_projection": {"model": {"old_projection": True}, "features": {"count": 1}},
            "calibrator": {"coefficient": 0.7},
            "features": {"count": 2},
            "validation": {"test_states": 100},
            "probability_semantics": {"model": "frozen"},
            "source_scope": {"formats": ["ODI", "T20I"]},
            "adaptive_era_features": {"enabled": True},
            "inference_profiles": {
                "venue": {"old": {"sample_matches": 9}},
                "venue_batting_bowling_scenarios": {
                    "exact:old-ground|India|Australia": {"sample_matches": 9},
                    "team_matchup:T20I|male|India|Australia|1|6": {"sample_matches": 12},
                    "format:T20I|male|1|6": {"sample_matches": 30},
                },
                "historical_records": {"old_section": []},
                "batting": {"frozen": {"sample_matches": 20}},
            },
        }
        self.projection = {
            "component_type": "checkpoint_state_to_future_checkpoint_projection",
            "features": {"count": 3},
            "model": {"new_projection": True},
            "validation": {"test_transitions": 1000},

        }

    def test_only_ground_profiles_and_projection_change_classifier_is_frozen(self):
        generated = {
            "venue": {"new-ground": {"sample_matches": 15}},
            "venue_batting_bowling_scenarios": {
                "exact:new-ground|India|Australia": {"sample_matches": 15},
                "venue:new-ground|1|6": {"sample_matches": 18},
                "team_matchup:T20I|male|India|Australia|1|6": {"sample_matches": 99},
                "format:T20I|male|1|6": {"sample_matches": 99},
            },
        }
        records = {"venue_score_bands": {"new-ground": []}, "head_to_head": {}}
        updated, report = merge_ground_component(
            self.base, generated, records, self.projection, "abc123"
        )

        for key in ("model", "calibrator", "features", "validation",
                    "probability_semantics", "source_scope", "adaptive_era_features"):
            self.assertEqual(updated[key], self.base[key])
        self.assertEqual(updated["inference_profiles"]["venue"], generated["venue"])
        scenarios = updated["inference_profiles"]["venue_batting_bowling_scenarios"]
        self.assertIn("exact:new-ground|India|Australia", scenarios)
        self.assertIn("venue:new-ground|1|6", scenarios)
        self.assertEqual(scenarios["team_matchup:T20I|male|India|Australia|1|6"]["sample_matches"], 12)
        self.assertEqual(scenarios["format:T20I|male|1|6"]["sample_matches"], 30)
        self.assertEqual(updated["inference_profiles"]["historical_records"], records)
        self.assertEqual(updated["innings_score_projection"], self.projection)
        self.assertNotIn("female_t20i_innings_score_projection", updated)
        self.assertEqual(report["projection_validation"], self.projection["validation"])
        self.assertFalse(report["full_model_retraining_performed"])
        self.assertFalse(report["classifier_retrained"])
        self.assertTrue(report["projection_component_trained"])
        self.assertFalse(report["classifier_weights_changed"])
        self.assertTrue(report["projection_weights_changed"])
        self.assertEqual(report["classifier_fingerprint_before"], report["classifier_fingerprint_after"])

    def test_rejects_empty_ground_component(self):
        with self.assertRaises(ValueError):
            merge_ground_component(
                self.base,
                {"venue": {}, "venue_batting_bowling_scenarios": {}},
                {},
                self.projection,
                "abc123",
            )

    def test_rejects_wrong_browser_model_type(self):
        base = dict(self.base)
        base["model_type"] = "unexpected"
        with self.assertRaises(ValueError):
            merge_ground_component(
                base,
                {"venue": {"ground": {}}, "venue_batting_bowling_scenarios": {"venue:ground": {}}},
                {},
                self.projection,
                "abc123",
            )

    def test_rejects_wrong_projection_component_type(self):
        projection = dict(self.projection)
        projection["component_type"] = "unexpected"
        with self.assertRaises(ValueError):
            merge_ground_component(
                self.base,
                {"venue": {"ground": {}}, "venue_batting_bowling_scenarios": {"venue:ground": {}}},
                {},
                projection,
                "abc123",
            )


if __name__ == "__main__":
    unittest.main()
