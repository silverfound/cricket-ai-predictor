import unittest

import pandas as pd

from scripts.train_advanced_model import (
    _baseline_frame,
    _metrics,
    _prepare_candidate_frames,
)


class AdvancedTrainingUtilityTests(unittest.TestCase):
    def test_baseline_frame_maps_unknown_categories_without_changing_values(self):
        mappings = {
            "match_type": ["ODI", "T20"],
            "team1": ["Alpha"],
            "team2": ["Beta"],
            "venue": ["Ground A"],
            "toss_decision": ["bat", "field"],
        }
        rows = [{
            "format": "ODI",
            "team1": "New Team",
            "team2": "Beta",
            "venue": "Unknown Ground",
            "toss_decision": "bat",
            "team1_elo": 1500,
            "team2_elo": 1500,
            "toss_winner_team1": None,
            "team1_win_rate_5": None,
            "team2_win_rate_5": 0.6,
            "h2h_team1_win_rate_10": None,
        }]
        frame = _baseline_frame(rows, mappings)
        self.assertEqual(str(frame.loc[0, "team1"]), "__UNKNOWN__")
        self.assertEqual(str(frame.loc[0, "venue"]), "__UNKNOWN__")
        self.assertEqual(frame.loc[0, "team1_form"], 0.5)
        self.assertEqual(frame.loc[0, "team2_form"], 0.6)
        self.assertEqual(frame.loc[0, "toss_win_team1"], 0)

    def test_lightgbm_encoder_is_fitted_on_train_and_unknowns_become_missing(self):
        frame = pd.DataFrame({
            "format": ["ODI", "ODI", "T20I"],
            "gender": ["male", "female", "male"],
            "competition": ["International ODI", "International ODI", "International T20"],
            "venue": ["A", "B", "C"],
            "team1": ["Alpha", "Beta", "New Team"],
            "team2": ["Beta", "Alpha", "Other Team"],
            "toss_decision": ["bat", "field", "unknown"],
            "numeric": [1.0, 2.0, 3.0],
        })
        categories = ["format", "gender", "competition", "venue", "team1", "team2", "toss_decision"]
        _, _, encoder = _prepare_candidate_frames(
            frame.iloc[:2], list(frame.columns), categories, fit=True
        )
        _, transformed, _ = _prepare_candidate_frames(
            frame, list(frame.columns), categories, encoder=encoder, fit=False
        )
        self.assertEqual(transformed.loc[2, "team1"], -1)
        self.assertEqual(transformed.loc[2, "competition"], -1)
        self.assertEqual(transformed.loc[0, "team1"], 0)

    def test_probability_metrics_are_calculated(self):
        result = _metrics([0, 1], [0.1, 0.9])
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertIsNotNone(result["log_loss"])
        self.assertIsNotNone(result["brier_score"])


if __name__ == "__main__":
    unittest.main()
