import unittest

import pandas as pd

from scripts.checkpoint_scenario_data import _raw_innings_snapshots, _is_standard_target, _is_probability_checkpoint, CHECKPOINTS
from scripts.train_checkpoint_scenarios import _prepare, _metrics, _elo_win_probability


class CheckpointScenarioDataTests(unittest.TestCase):
    def test_fixed_checkpoint_sets_are_exact(self):
        self.assertEqual(CHECKPOINTS["T20I"], (6, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["T20_LEAGUE"], (6, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["THE_HUNDRED"], (6, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["ODI"], (10, 20, 30, 40, 50))

    def test_terminal_chase_checkpoint_is_result_not_probability(self):
        self.assertFalse(_is_probability_checkpoint(True, 20, 20))
        self.assertFalse(_is_probability_checkpoint(True, 50, 50))
        self.assertTrue(_is_probability_checkpoint(False, 20, 20))
        self.assertTrue(_is_probability_checkpoint(True, 15, 20))

    def test_standard_full_length_chase_target_is_kept(self):
        innings = [
            {"team": "Batting First"},
            {"team": "Chasing", "target": {"runs": 181, "overs": 20}},
        ]
        self.assertTrue(_is_standard_target(innings, 180, 20))

    def test_revised_or_shortened_chase_target_is_excluded(self):
        dls = [
            {"team": "Batting First"},
            {"team": "Chasing", "target": {"runs": 154, "overs": 17}},
        ]
        self.assertFalse(_is_standard_target(dls, 180, 20))
        self.assertFalse(_is_standard_target([{"team": "Batting First", "target": {"runs": 180}}], 180, 20))

    def test_snapshot_is_created_only_at_completed_checkpoint(self):
        innings = {"overs": [
            {"over": i, "deliveries": [
                {"runs": {"total": 1, "batter": 1, "extras": 0}, "extras": {}}
                for _ in range(6)
            ]} for i in range(7)
        ]}
        snapshots, final_runs, final_wickets, final_balls = _raw_innings_snapshots(innings, "T20I", 6)
        self.assertIn(6, snapshots)
        self.assertEqual(snapshots[6]["runs"], 36)
        self.assertEqual(snapshots[6]["legal_balls"], 36)
        self.assertEqual(final_runs, 42)
        self.assertEqual(final_wickets, 0)
        self.assertEqual(final_balls, 42)

    def test_wide_and_no_ball_do_not_advance_legal_over_count(self):
        innings = {"overs": [{"over": 0, "deliveries": [
            {"runs": {"total": 1}, "extras": {"wides": 1}},
            {"runs": {"total": 1}, "extras": {"noballs": 1}},
            *[{"runs": {"total": 0}, "extras": {}} for _ in range(6)],
        ]}]}
        snapshots, _, _, balls = _raw_innings_snapshots(innings, "T20I", 6)
        self.assertEqual(balls, 6)
        self.assertEqual(snapshots, {})  # one over is below the first T20 checkpoint

    def test_model_features_preserve_team_and_opponent_context(self):
        frame = pd.DataFrame([{
            "format": "T20_LEAGUE", "gender": "male", "competition": "BBL",
            "venue": "Perth", "batting_team": "Perth Scorchers",
            "bowling_team": "Melbourne Stars", "season": "2025",
            "toss_decision": "bat", "innings": 1, "checkpoint": 6,
            "runs": 50, "wickets": 1, "run_rate": 8.33, "overs_remaining": 14,
            "target": 0, "runs_required": 0, "required_rate": 0,
            "toss_winner_batting": 1,
        }])
        prepared = _prepare(frame)
        self.assertEqual(prepared.loc[0, "batting_team"], "Perth Scorchers")
        self.assertEqual(prepared.loc[0, "bowling_team"], "Melbourne Stars")
        self.assertEqual(prepared.loc[0, "checkpoint"], 6)
        self.assertEqual(prepared.loc[0, "batting_team"], "Perth Scorchers")
        self.assertEqual(prepared.loc[0, "batting_recent_runs_10"], -1.0)

    def test_elo_probability_is_separate_and_directionally_correct(self):
        frame = pd.DataFrame([
            {"batting_elo": 1600, "bowling_elo": 1500},
            {"batting_elo": 1500, "bowling_elo": 1600},
        ])
        probabilities = _elo_win_probability(frame)
        self.assertGreater(probabilities[0], 0.5)
        self.assertLess(probabilities[1], 0.5)
        self.assertAlmostEqual(probabilities[0] + probabilities[1], 1.0, places=6)

    def test_metrics_report_probability_quality(self):
        result = _metrics([0, 1], [0.1, 0.9])
        self.assertEqual(result["states"], 2)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertIsNotNone(result["log_loss"])
        self.assertIsNotNone(result["brier_score"])


if __name__ == "__main__":
    unittest.main()
