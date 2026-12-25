import unittest

from scripts.research_ground_residual_correction import _ground_feature_indices, _mae


class GroundResidualResearchTests(unittest.TestCase):
    def test_ground_features_keep_venue_team_opponent_and_live_state(self):
        names = [
            "cat|format|T20I",
            "cat|venue|Sharjah",
            "cat|batting_team|Pakistan",
            "cat|bowling_team|India",
            "cat|player|Example",
            "num|runs",
            "num|wickets",
            "num|venue_first_innings_runs_avg_10",
            "num|matchup_win_rate_10",
            "num|batting_recent_runs_10",
        ]
        selected = _ground_feature_indices(names)
        self.assertEqual(
            [names[index] for index in selected],
            [
                "cat|format|T20I",
                "cat|venue|Sharjah",
                "cat|batting_team|Pakistan",
                "cat|bowling_team|India",
                "num|runs",
                "num|wickets",
                "num|venue_first_innings_runs_avg_10",
                "num|matchup_win_rate_10",
            ],
        )

    def test_ground_features_fail_closed_when_schema_has_no_ground_context(self):
        with self.assertRaisesRegex(RuntimeError, "No conditional ground/state features"):
            _ground_feature_indices(["num|batting_recent_runs_10", "cat|player|Example"])

    def test_mae_is_calculated_from_absolute_run_error(self):
        self.assertEqual(_mae([100, 120, 140], [110, 100, 150]), 13.333333333333334)


if __name__ == "__main__":
    unittest.main()
