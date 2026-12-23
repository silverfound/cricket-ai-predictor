import unittest

from scripts.cricsheet_features import (
    build_chronological_training_rows,
    extract_innings_summary,
    extract_match_summary,
)


def payload(match_type="ODI", team_type="international", event="International ODI",
            match_date="2024-01-01", winner="Alpha", teams=None):
    teams = teams or ["Alpha", "Beta"]
    return {
        "meta": {"data_version": "1.3.0"},
        "info": {
            "match_type": match_type,
            "team_type": team_type,
            "gender": "male",
            "teams": teams,
            "dates": [match_date],
            "event": {"name": event},
            "venue": "Example Ground",
            "toss": {"winner": teams[0], "decision": "bat"},
            "outcome": {"winner": winner},
            "balls_per_over": 6,
        },
        "innings": [
            {
                "team": teams[0],
                "overs": [{
                    "over": 0,
                    "deliveries": [
                        {"batter": "A Batter", "bowler": "B Bowler", "runs": {"batter": 4, "extras": 0, "total": 4}},
                        {"batter": "A Batter", "bowler": "B Bowler", "extras": {"wides": 1}, "runs": {"batter": 0, "extras": 1, "total": 1}},
                        {"batter": "A Batter", "bowler": "B Bowler", "runs": {"batter": 0, "extras": 0, "total": 0},
                         "wickets": [{"kind": "bowled", "player_out": "A Batter"}]},
                    ],
                }],
            },
            {
                "team": teams[1],
                "overs": [{
                    "over": 0,
                    "deliveries": [
                        {"batter": "B Batter", "bowler": "A Bowler", "runs": {"batter": 1, "extras": 0, "total": 1}},
                    ],
                }],
            },
        ],
    }


class CricsheetFeatureTests(unittest.TestCase):
    def test_scope_accepts_only_international_odi_and_t20i(self):
        odi = extract_match_summary(payload("ODI", "international"))
        t20i = extract_match_summary(payload("T20", "international"))
        self.assertEqual(odi["format"], "ODI")
        self.assertEqual(t20i["format"], "T20I")

    def test_domestic_odi_and_test_are_rejected(self):
        domestic_odi = extract_match_summary(payload("ODI", "club"))
        test_match = extract_match_summary(payload("Test", "international"))
        self.assertIsNone(domestic_odi)
        self.assertIsNone(test_match)

    def test_t20_league_requires_explicit_allowlist(self):
        league_payload = payload("T20", "club", "Big Bash League")
        self.assertIsNone(extract_match_summary(league_payload))
        accepted = extract_match_summary(
            league_payload, allowed_leagues={"Big Bash League"}
        )
        self.assertEqual(accepted["format"], "T20_LEAGUE")
        self.assertEqual(accepted["competition"], "Big Bash League")

    def test_delivery_summary_handles_wides_wickets_and_phases(self):
        summary = extract_innings_summary(payload()["innings"][0], "T20")
        self.assertEqual(summary["runs"], 5)
        self.assertEqual(summary["wickets"], 1)
        self.assertEqual(summary["legal_balls"], 2)
        self.assertEqual(summary["fours"], 1)
        self.assertEqual(summary["bowler_wickets"], 1)
        self.assertEqual(summary["phases"]["powerplay"]["runs"], 5)
        self.assertEqual(summary["phases"]["powerplay"]["legal_balls"], 2)
        self.assertEqual(summary["extras_by_type"]["wides"], 1)
        self.assertEqual(summary["batters"]["A Batter"]["balls"], 2)

    def test_same_day_results_do_not_leak_into_same_day_predictions(self):
        matches = [
            extract_match_summary(payload(match_date="2024-01-01", winner="Alpha"), "m1"),
            extract_match_summary(payload(match_date="2024-01-01", winner="Beta"), "m2"),
            extract_match_summary(payload(match_date="2024-01-02", winner="Alpha"), "m3"),
        ]
        rows = build_chronological_training_rows(matches)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["team1_elo"], 1500.0)
        self.assertEqual(rows[1]["team1_elo"], 1500.0)
        self.assertIsNone(rows[0]["team1_win_rate_5"])
        self.assertIsNone(rows[1]["team1_win_rate_5"])
        self.assertAlmostEqual(rows[2]["team1_win_rate_5"], 0.5)
        self.assertAlmostEqual(rows[2]["h2h_team1_win_rate_10"], 0.5)
        self.assertAlmostEqual(rows[2]["team1_player_batting_strike_rate_10"], 200.0)
        self.assertAlmostEqual(rows[2]["team1_player_top_batter_runs_10"], 4.0)
        self.assertAlmostEqual(rows[2]["team1_bat_first_win_rate_10"], 0.5)
        self.assertIsNone(rows[2]["team1_chase_win_rate_10"])
        self.assertEqual(rows[2]["team1_days_since_last_match"], 1)
        self.assertEqual(rows[2]["team1_matches_last_7_days"], 2)
        self.assertAlmostEqual(rows[2]["team1_partnership_runs_avg_10"], 5.0)

    def test_toss_missing_is_not_encoded_as_team_two_won_toss(self):
        item = payload()
        item["info"]["toss"] = {}
        summary = extract_match_summary(item)
        rows = build_chronological_training_rows([summary])
        self.assertIsNone(rows[0]["toss_winner_team1"])


if __name__ == "__main__":
    unittest.main()
