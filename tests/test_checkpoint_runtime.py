import unittest

# Regression coverage for independent player-history display.
import numpy as np
import pandas as pd

from scripts.export_checkpoint_browser_model import _build_historical_record_profiles
from scripts.checkpoint_scenario_runtime import (
    CATEGORICAL, DYNAMIC_NUMERIC, PROFILE_NUMERIC,
    _fixture_scope, _historical_records_for_match, _scorecard_records, _unsupported_match_reason,
    build_match_scenario_payload, predict_checkpoint_state,
)


class DummyClassifier:
    def predict_proba(self, frame):
        self.last_frame = frame.copy()
        return [[0.35, 0.65]]


class DummyHundredClassifier(DummyClassifier):
    feature_names_ = [
        "format", "innings", "checkpoint", "runs", "wickets", "run_rate",
        "overs_remaining", "target", "runs_required", "required_rate",
    ]


class DummyCalibrator:
    def predict_proba(self, logits):
        return np.asarray([[0.35, 0.65]], dtype=float)


class CheckpointRuntimeTests(unittest.TestCase):
    def artifact(self):
        return {
            "model_type": "checkpoint_scenario_research_only",
            "categorical_features": CATEGORICAL,
            "numeric_features": DYNAMIC_NUMERIC + PROFILE_NUMERIC,
            "classifier": DummyClassifier(),
            "win_probability_calibrator": None,
            "inference_profiles": {
                "batting": {}, "bowling": {}, "venue": {}, "matchup": {},
                "competition": {}, "format": {}, "scenario_bands": {},
            },
        }

    def test_build_payload_requires_all_three_identity_fields(self):
        base = {
            "format_str": "T20",
            "teama": {"name": "India"}, "teamb": {"name": "Sri Lanka"},
            "competition": {"title": "Sri Lanka in India"},
            "venue": {"name": "Barabati Stadium"},
        }
        missing_ground = dict(base)
        missing_ground.pop("venue")
        result = build_match_scenario_payload(missing_ground, self.artifact())
        self.assertEqual(result["status"], "missing_match_identity")
        self.assertIn("ground", result["missing_fields"])

        missing_team = dict(base)
        missing_team.pop("teama")
        result = build_match_scenario_payload(missing_team, self.artifact())
        self.assertEqual(result["status"], "missing_match_identity")
        self.assertIn("teams", result["missing_fields"])

        missing_format = dict(base)
        missing_format.pop("format_str")
        result = build_match_scenario_payload(missing_format, self.artifact())
        self.assertEqual(result["status"], "missing_match_identity")
        self.assertIn("format", result["missing_fields"])

    def test_waiting_toss_payload_carries_canonical_match_identity(self):
        result = build_match_scenario_payload({
            "format_str": "T20",
            "teama": {"name": "India"}, "teamb": {"name": "Sri Lanka"},
            "competition": {"title": "Sri Lanka in India"},
            "venue": {"name": "Barabati Stadium"},
        }, self.artifact())
        self.assertEqual(result["status"], "waiting_for_toss")
        self.assertEqual(result["format"], "T20I")
        self.assertEqual(result["competition"], "International T20")
        self.assertEqual(result["venue"], "Barabati Stadium")
        self.assertEqual(result["teams"], ["India", "Sri Lanka"])

    def test_unknown_ground_is_passed_through_to_model_identity(self):
        result = build_match_scenario_payload({
            "format_str": "T20",
            "teama": {"name": "Mumbai Indians"}, "teamb": {"name": "Chennai Super Kings"},
            "competition": {"title": "Season 2026"},
            "venue": {"name": "New City Cricket Ground"},
        }, self.artifact())
        self.assertEqual(result["status"], "waiting_for_toss")
        self.assertEqual(result["competition"], "Indian Premier League")
        self.assertEqual(result["venue"], "New City Cricket Ground")
        self.assertEqual(result["venue_status"], "unregistered_preserved")

    def test_historical_record_profiles_are_separate_and_sample_counted(self):
        rows = []
        for match_id, score, won in (("m1", 180, 1), ("m2", 185, 0), ("m3", 188, 1)):
            for innings in (1, 2):
                rows.append({
                    "date": "2025-01-01", "match_id": match_id, "innings": innings,
                    "checkpoint": 6, "format": "T20I", "gender": "male", "competition": "International T20",
                    "venue": "Sharjah", "batting_team": "Pakistan" if innings == 1 else "India",
                    "bowling_team": "India" if innings == 1 else "Pakistan",
                    "final_innings_runs": score if innings == 1 else 150,
                    "batting_team_won": won if innings == 1 else 1 - won,
                    "runs": 50, "wickets": 0,
                })
        profiles = _build_historical_record_profiles(pd.DataFrame(rows))
        venue = profiles["venue_score_bands"]["T20I|male|Sharjah"]
        band = next(item for item in venue if item["score_from"] == 180)
        self.assertEqual(band["matches"], 3)
        self.assertEqual(band["score_to"], 189)
        self.assertEqual(band["first_date"], "2025-01-01")
        self.assertEqual(band["last_date"], "2025-01-01")
        matchup = profiles["venue_matchup_score_bands"]["T20I|male|Sharjah|Pakistan|India"]
        self.assertEqual(matchup[0]["defended"], 2)
        checkpoint = next(item for item in profiles["checkpoint_states"].values() if item["innings"] == 1)
        self.assertEqual(checkpoint["checkpoint"], 6)
        self.assertEqual(checkpoint["innings"], 1)
        self.assertEqual(checkpoint["wickets"], 0)
        artifact = self.artifact()
        artifact["inference_profiles"]["historical_records"] = profiles
        card = _historical_records_for_match(
            artifact, "T20I", "male", "International T20", "Sharjah",
            ["Pakistan", "India"],
        )
        self.assertEqual(card["status"], "available")
        self.assertEqual(card["competition_venue_score_bands"][0]["matches"], 3)
        self.assertEqual(len(card["head_to_head"]), 2)

    def test_player_milestones_are_scoped_to_match_and_never_prediction_features(self):
        artifact = self.artifact()
        artifact["inference_profiles"]["historical_records"] = {
            "schema_version": 1, "minimum_matches": 2,
            "player_patterns": [
                {"format": "T20I", "gender": "male", "competition": "International T20",
                 "venue": "Sharjah", "role": "batter", "team": "Pakistan",
                 "opponent": "India", "player": "Example Batter", "appearances": 3,
                 "events": 3, "milestone_50": 3, "centuries": 1,
                 "team_wins": 2, "team_losses": 1, "first_date": "2023-01-01",
                 "last_date": "2025-01-01"},
                {"format": "ODI", "gender": "male", "competition": "International ODI",
                 "venue": "Sharjah", "role": "batter", "team": "Pakistan",
                 "opponent": "India", "player": "Wrong Format", "centuries": 9},
            ],
        }
        card = _historical_records_for_match(
            artifact, "T20I", "male", "International T20", "Sharjah",
            ["Pakistan", "India"],
        )
        self.assertEqual(len(card["player_patterns"]), 1)
        self.assertEqual(card["player_patterns"][0]["player"], "Example Batter")
        self.assertNotIn("player_patterns", artifact["numeric_features"])

    def test_only_fixed_checkpoint_overs_are_accepted(self):
        artifact = self.artifact()
        common = dict(
            fmt="T20", gender="male", competition="Indian Premier League",
            venue="Mumbai", batting_team="Mumbai Indians", bowling_team="Chennai Super Kings",
            season=2026, toss_decision="bat", toss_winner="Mumbai Indians",
            innings=1, runs=50, wickets=1,
        )
        self.assertIsNone(predict_checkpoint_state(artifact, checkpoint=7, **common))
        prediction = predict_checkpoint_state(artifact, checkpoint=6, **common)
        self.assertEqual(prediction["checkpoint"], 6)
        self.assertAlmostEqual(
            prediction["batting_team_probability"] + prediction["bowling_team_probability"],
            100.0,
        )


    def test_first_innings_target_features_use_training_zero_values(self):
        artifact = self.artifact()
        predict_checkpoint_state(
            artifact, fmt="T20_LEAGUE", gender="male", competition="Indian Premier League",
            venue="Mumbai", batting_team="Mumbai Indians", bowling_team="Chennai Super Kings",
            season=2026, toss_decision="bat", toss_winner="Mumbai Indians",
            innings=1, checkpoint=6, runs=45, wickets=1,
        )
        row = artifact["classifier"].last_frame.iloc[0]
        self.assertEqual(float(row["target"]), 0.0)
        self.assertEqual(float(row["runs_required"]), 0.0)
        self.assertEqual(float(row["required_rate"]), 0.0)

    def test_scorecard_parser_keeps_completed_over_snapshot(self):
        match = {
            "scorecard": {
                "innings": [
                    {"innings": 1, "team": "Mumbai Indians", "runs": 50, "wickets": 1, "overs": "6.0"},
                    {"innings": 2, "team": "Chennai Super Kings", "runs": 14, "wickets": 0, "overs": "2.3"},
                ]
            }
        }
        records = _scorecard_records(match)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["overs"], 6.0)
        self.assertAlmostEqual(records[1]["overs"], 2.5)

    def test_provider_scorecard_is_not_used_for_new_model_live_state(self):
        artifact = self.artifact()
        match = {
            "format_str": "T20",
            "competition": {"title": "Indian Premier League"},
            "venue": {"name": "Mumbai"},
            "teama": {"name": "Mumbai Indians"},
            "teamb": {"name": "Chennai Super Kings"},
            "ai_prediction": {"actual_toss": {"winner": "Mumbai Indians", "decision": "bat"}},
            "target": 181,
            "scorecard": {"innings": [
                {"team": "Mumbai Indians", "runs": 180, "wickets": 5, "overs": "20.0"},
                {"team": "Chennai Super Kings", "runs": 40, "wickets": 1, "overs": "6.0"},
            ]},
        }
        payload = build_match_scenario_payload(match, artifact)
        self.assertNotIn("live_checkpoint", payload)
        self.assertIsNone(payload["target"])
        self.assertEqual(payload["chase_scenarios"], [])
        self.assertIn(payload["status"], {"ready", "no_checkpoint_data"})

    def test_hundred_uses_its_own_model_format(self):
        fmt, competition, gender = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "The Hundred"},
            "gender": "female",
            "teama": {"name": "London Spirit"}, "teamb": {"name": "Oval Invincibles"},
        })
        self.assertEqual(fmt, "THE_HUNDRED")
        self.assertEqual(competition, "The Hundred")
        self.assertEqual(gender, "female")
        artifact = self.artifact()
        # The Hundred intentionally uses its own state-only baseline model and
        # calibrator; provide that validated artifact contract in this fixture.
        artifact["baseline_classifier"] = DummyHundredClassifier()
        artifact["baseline_calibrator"] = DummyCalibrator()
        common = dict(
            fmt=fmt, gender=gender, competition=competition, venue="Lord's",
            batting_team="London Spirit", bowling_team="Oval Invincibles", season=2026,
            toss_decision="bat", toss_winner="London Spirit", innings=1,
            runs=42, wickets=1,
        )
        self.assertIsNone(predict_checkpoint_state(artifact, checkpoint=6, **common))
        prediction = predict_checkpoint_state(artifact, checkpoint=5, **common)
        self.assertEqual(prediction["checkpoint"], 5)
        self.assertEqual(prediction["overs_remaining"], 15.0)
        self.assertEqual(prediction["current_run_rate"], 8.4)

    def test_hundred_womens_scope_can_be_inferred_from_team_names(self):
        result = _fixture_scope({
            "format_str": "T20", "competition": {"title": "The Hundred"},
            "teama": {"name": "London Spirit Women"}, "teamb": {"name": "Oval Invincibles Women"},
        })
        self.assertEqual(result, ("THE_HUNDRED", "The Hundred", "female"))

    def test_additional_womens_t20_leagues_are_supported(self):
        competitions = [
            "T20 Blaze", "Charlotte Edwards Cup", "FairBreak Invitational Tournament",
            "Women's Super Smash", "Women's T20 Blast", "Women's T20 Challenge", "Women's Cricket Super League",
        ]
        for competition in competitions:
            with self.subTest(competition=competition):
                result = _fixture_scope({
                    "format_str": "T20", "competition": {"title": competition},
                    "gender": "female", "teama": {"name": "Women Team A"},
                    "teamb": {"name": "Women Team B"},
                })
                self.assertEqual(result[0], "T20_LEAGUE")
                self.assertEqual(result[2], "female")

    def test_women_only_t20_competitions_infer_female_without_metadata(self):
        for competition in ("T20 Blaze", "Charlotte Edwards Cup", "FairBreak Invitational Tournament", "Women's Cricket Super League"):
            with self.subTest(competition=competition):
                result = _fixture_scope({
                    "format_str": "T20", "competition": {"title": competition},
                    "teama": {"name": "Team A"}, "teamb": {"name": "Team B"},
                })
                self.assertEqual(result[0], "T20_LEAGUE")
                self.assertEqual(result[2], "female")

    def test_womens_international_formats_keep_female_scope(self):
        odi = _fixture_scope({
            "format_str": "ODI", "competition": {"title": "ICC Women's Cricket World Cup"},
            "gender": "female", "teama": {"name": "Australia Women"}, "teamb": {"name": "India Women"},
        })
        t20 = _fixture_scope({
            "format_str": "T20", "competition": {"title": "ICC Women's T20 World Cup"},
            "gender": "female", "teama": {"name": "Australia Women"}, "teamb": {"name": "India Women"},
        })
        self.assertEqual(odi, ("ODI", "International ODI", "female"))
        self.assertEqual(t20, ("T20I", "International T20", "female"))

    def test_bilateral_tour_name_with_national_sides_resolves_to_t20i(self):
        result = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "Sri Lanka in India"},
            "gender": "male",
            "teama": {"name": "India"}, "teamb": {"name": "Sri Lanka"},
        })
        self.assertEqual(result, ("T20I", "International T20", "male"))

    def test_bilateral_womens_tour_name_with_national_sides_resolves_to_womens_t20i(self):
        result = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "Sri Lanka in India"},
            "gender": "female",
            "teama": {"name": "India Women"}, "teamb": {"name": "Sri Lanka Women"},
        })
        self.assertEqual(result, ("T20I", "International T20", "female"))

    def test_domestic_t20_franchises_do_not_become_international(self):
        result = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "Big Bash League"},
            "teama": {"name": "Melbourne Renegades"}, "teamb": {"name": "Hobart Hurricanes"},
        })
        self.assertEqual(result, ("T20_LEAGUE", "Big Bash League", "male"))

    def test_t20_international_uses_trained_t20i_format_label(self):
        fmt, competition, gender = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "International T20"},
            "gender": "male",
            "teama": {"name": "Team A"}, "teamb": {"name": "Team B"},
        })
        self.assertEqual(fmt, "T20I")
        self.assertEqual(competition, "International T20")

    def test_dls_and_super_over_conditions_abstain(self):
        self.assertTrue(_unsupported_match_reason({"is_dls": True}))
        self.assertTrue(_unsupported_match_reason({"status_note": "Match decided by DLS"}))
        self.assertTrue(_unsupported_match_reason({"super_over": True}))
        self.assertEqual(_unsupported_match_reason({"status": "Live"}), "")

    def test_verified_t20_league_uses_training_format_label(self):
        fmt, competition, gender = _fixture_scope({
            "format_str": "T20", "competition": {"title": "Indian Premier League"},
            "teama": {"name": "Mumbai Indians"}, "teamb": {"name": "Chennai Super Kings"},
        })
        self.assertEqual(fmt, "T20_LEAGUE")
        self.assertEqual(competition, "Indian Premier League")

    def test_competition_scope_excludes_unverified_t20(self):
        fmt, competition, gender = _fixture_scope({
            "format_str": "T20",
            "competition": {"title": "Oman D20 League"},
            "teama": {"name": "Team A"}, "teamb": {"name": "Team B"},
        })
        self.assertEqual(fmt, "T20_LEAGUE")
        self.assertEqual(competition, "Oman D20 League")
        self.assertEqual(gender, "male")


if __name__ == "__main__":
    unittest.main()
