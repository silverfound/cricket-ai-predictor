import unittest

from scripts.update_checkpoint_ground_component import merge_ground_component


class GroundComponentMergeTests(unittest.TestCase):
    def setUp(self):
        self.base = {
            "model_type": "checkpoint_scenario_browser_numeric_v1",
            "model": {"weights": [1.0, 2.0]},
            "innings_score_projection": {"trees": [{"leaf": 3.0}]},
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

    def test_only_ground_profiles_change_and_model_payload_is_frozen(self):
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
        updated, report = merge_ground_component(self.base, generated, records, "abc123")

        for key in ("model", "innings_score_projection", "calibrator", "features",
                    "validation", "probability_semantics", "source_scope",
                    "adaptive_era_features"):
            self.assertEqual(updated[key], self.base[key])
        self.assertEqual(updated["inference_profiles"]["venue"], generated["venue"])
        scenarios = updated["inference_profiles"]["venue_batting_bowling_scenarios"]
        self.assertIn("exact:new-ground|India|Australia", scenarios)
        self.assertIn("venue:new-ground|1|6", scenarios)
        self.assertEqual(scenarios["team_matchup:T20I|male|India|Australia|1|6"]["sample_matches"], 12)
        self.assertEqual(scenarios["format:T20I|male|1|6"]["sample_matches"], 30)
        self.assertEqual(updated["inference_profiles"]["historical_records"], records)
        self.assertFalse(report["ml_retraining_performed"])
        self.assertFalse(report["model_weights_changed"])
        self.assertEqual(report["model_fingerprint_before"], report["model_fingerprint_after"])

    def test_rejects_empty_ground_component(self):
        with self.assertRaises(ValueError):
            merge_ground_component(
                self.base,
                {"venue": {}, "venue_batting_bowling_scenarios": {}},
                {},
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
                "abc123",
            )


if __name__ == "__main__":
    unittest.main()
