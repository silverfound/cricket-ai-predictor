import unittest

import pandas as pd

from scripts.checkpoint_scenario_data import _raw_innings_snapshots, _is_standard_target, _is_probability_checkpoint, CHECKPOINTS
from scripts.train_checkpoint_scenarios import _prepare, _metrics, _elo_win_probability


class CheckpointScenarioDataTests(unittest.TestCase):
    def test_fixed_checkpoint_sets_are_exact(self):
        self.assertEqual(CHECKPOINTS["T20I"], (6, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["T20_LEAGUE"], (6, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["THE_HUNDRED"], (5, 10, 15, 20))
        self.assertEqual(CHECKPOINTS["ODI"], (10, 20, 30, 40, 50))

    def test_checkpoint_training_uses_shared_ground_registry(self):
        from scripts.checkpoint_scenario_data import normalize_checkpoint_venue
        self.assertEqual(normalize_checkpoint_venue("St Kilda Cricket Ground"), "Junction Oval")
        self.assertEqual(normalize_checkpoint_venue("Junction Oval, Melbourne"), "Junction Oval")
        self.assertEqual(normalize_checkpoint_venue("R Premadasa Stadium"), "R Premadasa Stadium")
        self.assertEqual(normalize_checkpoint_venue("New City Cricket Ground"), "New City Cricket Ground")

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

    def test_hundred_uses_five_ball_sets_for_match_rates(self):
        from scripts.cricsheet_features import _team_match_stats
        match = {
            "balls_per_over": 5,
            "innings": [{
                "batting_team": "Batters", "bowling_team": "Bowlers",
                "runs": 50, "legal_balls": 30, "wickets": 2,
                "bowler_runs_conceded": 50, "bowler_legal_balls": 30,
                "bowler_wickets": 2, "bowler_dots": 10, "bowler_boundaries": 4,
                "partnerships": [{"runs": 50, "legal_balls": 30}],
                "extras_by_type": {"wides": 0, "noballs": 0, "byes": 0, "legbyes": 0, "penalty": 0},
                "batters": {}, "bowlers": {},
                "phases": {"powerplay": {"runs": 20, "legal_balls": 10, "wickets": 0},
                           "middle": {"runs": 20, "legal_balls": 15, "wickets": 1},
                           "death": {"runs": 10, "legal_balls": 5, "wickets": 1}}
            }]
        }
        batting = _team_match_stats(match, "Batters")
        self.assertAlmostEqual(batting["run_rate"], 50 / 6)
        bowling = _team_match_stats(match, "Bowlers")
        self.assertAlmostEqual(bowling["bowling_economy"], 50 / 6)

    def test_delivery_parser_preserves_batter_and_bowler_milestone_stats(self):
        from scripts.cricsheet_features import extract_innings_summary
        innings = {"team": "Batting", "overs": [{"over": 0, "deliveries": [
            {"batter": "Star Batter", "bowler": "Strike Bowler",
             "runs": {"batter": 100, "total": 100, "extras": 0}, "extras": {}},
            {"batter": "Star Batter", "bowler": "Strike Bowler",
             "runs": {"batter": 0, "total": 0, "extras": 0}, "extras": {},
             "wickets": [{"kind": "bowled", "player_out": "Star Batter"}]},
            {"batter": "Other Batter", "bowler": "Strike Bowler",
             "runs": {"batter": 0, "total": 0, "extras": 0}, "extras": {},
             "wickets": [{"kind": "caught", "player_out": "Other Batter"}]},
            {"batter": "Third Batter", "bowler": "Strike Bowler",
             "runs": {"batter": 0, "total": 0, "extras": 0}, "extras": {},
             "wickets": [{"kind": "lbw", "player_out": "Third Batter"}]},
        ]}]}
        summary = extract_innings_summary(innings, "T20I", 6)
        self.assertEqual(summary["batters"]["Star Batter"]["runs"], 100)
        self.assertEqual(summary["bowlers"]["Strike Bowler"]["wickets"], 3)

    def test_hundred_phase_boundaries_follow_five_ball_sets(self):
        from scripts.cricsheet_features import _phase
        self.assertEqual(_phase(4, "THE_HUNDRED"), "powerplay")
        self.assertEqual(_phase(5, "THE_HUNDRED"), "middle")
        self.assertEqual(_phase(14, "THE_HUNDRED"), "middle")
        self.assertEqual(_phase(15, "THE_HUNDRED"), "death")

    def test_time_windows_are_strictly_pre_match_and_separate(self):
        from scripts.cricsheet_features import _time_window_features
        rows = [
            {"date": "2020-07-01", "win": 1, "run_rate": 7.0},
            {"date": "2022-07-01", "win": 0, "run_rate": 5.0},
            {"date": "2023-07-01", "win": 1, "run_rate": 8.0},
            {"date": "2024-07-01", "win": 0, "run_rate": 6.0},
            {"date": "2024-09-15", "win": 1, "run_rate": 7.0},
            {"date": "2025-02-01", "win": 0, "run_rate": 5.0},
            {"date": "2025-05-01", "win": 1, "run_rate": 9.0},
        ]
        features = _time_window_features("team", rows, "2025-06-01")
        self.assertEqual(features["team_matches_3m"], 1)
        self.assertEqual(features["team_matches_6m"], 2)
        self.assertEqual(features["team_matches_9m"], 3)
        self.assertEqual(features["team_matches_12m"], 4)
        self.assertEqual(features["team_matches_2y"], 5)
        self.assertEqual(features["team_matches_3y"], 6)
        self.assertEqual(features["team_matches_5y"], 7)
        self.assertEqual(features["team_win_3m"], 1.0)
        self.assertEqual(features["team_run_rate_3m"], 9.0)

    def test_hundred_match_format_is_separate_and_uses_five_ball_sets(self):
        from scripts.cricsheet_features import extract_match_summary, _team_match_stats
        innings = []
        for team in ("London Spirit", "Oval Invincibles"):
            overs = []
            for over_number in range(20):
                overs.append({"over": over_number, "deliveries": [
                    {"batter": "Batter", "bowler": "Bowler",
                     "runs": {"batter": 1, "total": 1, "extras": 0}, "extras": {}}
                    for _ in range(5)
                ]})
            innings.append({"team": team, "overs": overs})
        payload = {
            "info": {
                "match_type": "T20", "team_type": "club", "gender": "male",
                "teams": ["London Spirit", "Oval Invincibles"], "dates": ["2025-08-01"],
                "event": {"name": "The Hundred"}, "venue": "Lord's",
                "balls_per_over": 5, "outcome": {"winner": "London Spirit"},
                "toss": {"winner": "London Spirit", "decision": "bat"}
            },
            "innings": innings
        }
        summary = extract_match_summary(payload, "hundred-test", "The Hundred", ())
        self.assertEqual(summary["format"], "THE_HUNDRED")
        self.assertEqual(summary["balls_per_over"], 5)
        self.assertEqual(summary["competition"], "The Hundred")
        stats = _team_match_stats(summary, "London Spirit")
        self.assertAlmostEqual(stats["run_rate"], 5.0)
        snapshots, _, _, final_balls = _raw_innings_snapshots(innings[0], "THE_HUNDRED", 5)
        self.assertEqual(tuple(snapshots), (5, 10, 15, 20))
        self.assertEqual([snapshots[x]["legal_balls"] for x in snapshots], [25, 50, 75, 100])
        self.assertEqual(final_balls, 100)
        self.assertEqual(CHECKPOINTS["THE_HUNDRED"], (5, 10, 15, 20))

    def test_mens_and_womens_elo_histories_are_isolated(self):
        from scripts.cricsheet_features import build_chronological_training_rows
        common = {
            "teams": ["Same Team A", "Same Team B"], "format": "T20I",
            "competition": "International T20", "venue": "Ground", "innings": [],
            "toss_winner": "", "toss_decision": "",
        }
        matches = [
            {**common, "match_id": "men-1", "date": "2025-01-01",
             "gender": "male", "winner": "Same Team A"},
            {**common, "match_id": "women-1", "date": "2025-01-02",
             "gender": "female", "winner": "Same Team B"},
        ]
        rows = build_chronological_training_rows(matches)
        female = next(row for row in rows if row["gender"] == "female")
        self.assertEqual(female["team1_elo"], 1500.0)
        self.assertEqual(female["team2_elo"], 1500.0)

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



    def test_scenario_replay_uses_only_exact_ground_history_and_reports_ground_mae(self):
        from scripts.export_checkpoint_browser_model import _evaluate_scenario_forecasts, _scenario_profile_for_row
        profiles = {"venue_batting_bowling_scenarios": {
            "exact:T20I|male|International T20|Ground A|Team A|Team B|1|6": {
                "sample_matches": 10, "score_q20": 45, "score_q50": 50, "score_q80": 58
            },
            "team_matchup:T20I|male|Team A|Team B|1|6": {
                "sample_matches": 30, "score_q20": 60, "score_q50": 65, "score_q80": 72
            }
        }}
        row = {"format": "T20I", "gender": "male", "competition": "International T20",
               "venue": "Ground A", "batting_team": "Team A", "bowling_team": "Team B",
               "innings": 1, "checkpoint": 6}
        profile, source = _scenario_profile_for_row(profiles, row)
        self.assertEqual(source, "exact_competition_venue_batting_bowling")
        self.assertEqual(profile["score_q50"], 50)
        rows = [{**row, "match_id": f"m{i}", "runs": 55} for i in range(5)]
        result = _evaluate_scenario_forecasts(pd.DataFrame(rows), [40] * 5, profiles)
        overall = result["overall"]
        self.assertEqual(overall["test_states"], 5)
        self.assertEqual(overall["ground_specific_states"], 5)
        self.assertAlmostEqual(overall["model_only_mae_runs"], 15.0)
        self.assertLess(overall["scenario_blended_mae_runs"], overall["model_only_mae_runs"])
        self.assertIn("T20I|male|Ground A|1|6", result["by_ground_innings_checkpoint"])

    def test_scenario_replay_falls_back_to_team_matchup_for_unseen_ground(self):
        from scripts.export_checkpoint_browser_model import _scenario_profile_for_row
        profiles = {"venue_batting_bowling_scenarios": {
            "team_matchup:T20I|male|Team A|Team B|1|6": {
                "sample_matches": 12, "score_q50": 62
            }
        }}
        row = {"format": "T20I", "gender": "male", "competition": "International T20",
               "venue": "Unseen Ground", "batting_team": "Team A", "bowling_team": "Team B",
               "innings": 1, "checkpoint": 6}
        profile, source = _scenario_profile_for_row(profiles, row)
        self.assertEqual(source, "team_matchup_across_venues")
        self.assertEqual(profile["sample_matches"], 12)


    def test_dynamic_projection_training_uses_current_runs_wickets_and_future_checkpoint(self):
        from scripts.export_checkpoint_browser_model import _projection_transition_rows, _projection_row_dict
        base = {
            "format": "T20I", "gender": "male", "competition": "International T20",
            "venue": "Ground A", "batting_team": "Team A", "bowling_team": "Team B",
            "season": "2025", "toss_decision": "bat", "innings": 1, "target": 0,
            "match_id": "match-70-1", "date": pd.Timestamp("2025-01-01"),
            "toss_winner_batting": 1, "overs_remaining": 14,
            "runs_required": 0, "required_rate": 0, "batting_elo": 1500,
            "bowling_elo": 1500,
        }
        rows = [
            {**base, "checkpoint": 6, "runs": 70, "wickets": 1, "run_rate": 70 / 6},
            {**base, "checkpoint": 10, "runs": 108, "wickets": 2, "run_rate": 10.8},
            {**base, "match_id": "match-70-5", "checkpoint": 6, "runs": 70, "wickets": 5, "run_rate": 70 / 6},
            {**base, "match_id": "match-70-5", "checkpoint": 10, "runs": 82, "wickets": 7, "run_rate": 8.2},
        ]
        transitions = _projection_transition_rows(pd.DataFrame(rows))
        one_wicket = transitions[(transitions.match_id == "match-70-1") &
                                 (transitions.checkpoint == 6) &
                                 (transitions.target_checkpoint == 10)].iloc[0]
        five_wickets = transitions[(transitions.match_id == "match-70-5") &
                                   (transitions.checkpoint == 6) &
                                   (transitions.target_checkpoint == 10)].iloc[0]
        self.assertEqual(one_wicket["runs"], 70)
        self.assertEqual(one_wicket["wickets"], 1)
        self.assertEqual(one_wicket["remaining_runs"], 38)
        self.assertEqual(five_wickets["wickets"], 5)
        self.assertEqual(five_wickets["remaining_runs"], 12)
        features = _projection_row_dict(one_wicket)
        self.assertEqual(features["num|runs"], 70.0)
        self.assertEqual(features["num|wickets"], 1.0)
        self.assertEqual(features["num|target_checkpoint"], 10.0)



    def test_browser_export_requires_chronological_ground_scenario_profiles(self):
        from scripts.export_checkpoint_browser_model import _historical_profiles_from_research
        with self.assertRaisesRegex(RuntimeError, "missing chronological venue/team/opponent"):
            _historical_profiles_from_research({
                "model_type": "checkpoint_scenario_research_only",
                "inference_profiles": {"venue": {}},
            })
        profiles = {"venue_batting_bowling_scenarios": {"exact:sample": {"sample_matches": 4}}}
        self.assertEqual(
            _historical_profiles_from_research({
                "model_type": "checkpoint_scenario_research_only",
                "inference_profiles": profiles,
            }),
            profiles,
        )

    def test_dynamic_projection_holdout_scores_ground_specific_scenario(self):
        from scripts.export_checkpoint_browser_model import _evaluate_dynamic_scenario_forecasts
        rows = [{
            "match_id": f"holdout-{i}", "format": "T20I", "gender": "male",
            "competition": "International T20", "venue": "Ground A",
            "batting_team": "Team A", "bowling_team": "Team B",
            "innings": 1, "checkpoint": 6, "target_checkpoint": 10,
            "runs": 70, "wickets": 1, "target": 0, "remaining_runs": 30,
        } for i in range(5)]
        profiles = {"venue_batting_bowling_scenarios": {
            "exact:T20I|male|International T20|Ground A|Team A|Team B|1|10": {
                "sample_matches": 20, "score_q20": 90, "score_q50": 100, "score_q80": 110,
            }
        }}
        result = _evaluate_dynamic_scenario_forecasts(pd.DataFrame(rows), [20] * 5, profiles)
        overall = result["overall"]
        self.assertEqual(overall["test_transitions"], 5)
        self.assertEqual(overall["ground_specific_transition_rate"], 1.0)
        self.assertEqual(overall["model_only_mae_remaining_runs"], 10.0)
        self.assertEqual(overall["scenario_blended_mae_remaining_runs"], 6.0)
        self.assertIn("T20I|male|Ground A|1|6|10", result["by_ground_format_gender_innings_transition"])


if __name__ == "__main__":
    unittest.main()
