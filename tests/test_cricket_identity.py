import unittest

from scripts.cricket_identity import resolve_match_identity, resolve_ground_name


class CricketIdentityTests(unittest.TestCase):
    def fixture(self, *, fmt="T20", competition="Sri Lanka in India",
                team1="India", team2="Sri Lanka", venue="Barabati Stadium"):
        return {
            "format_str": fmt, "competition": {"title": competition},
            "teama": {"name": team1}, "teamb": {"name": team2},
            "venue": {"name": venue},
        }

    def test_bilateral_tour_names_do_not_control_international_identity(self):
        for fmt, expected in (("T20", "T20I"), ("ODI", "ODI")):
            with self.subTest(fmt=fmt):
                result = resolve_match_identity(self.fixture(fmt=fmt))
                self.assertEqual(result["format"], expected)
                self.assertEqual(result["competition_type"], "international")

    def test_major_league_full_names_and_short_names_resolve(self):
        cases = [
            ("IPL", "Indian Premier League"),
            ("Indian Premier League", "Indian Premier League"),
            ("PSL", "Pakistan Super League"),
            ("Pakistan Super League", "Pakistan Super League"),
            ("BBL", "Big Bash League"),
            ("Big Bash League", "Big Bash League"),
            ("CPL", "Caribbean Premier League"),
            ("Caribbean Premier League", "Caribbean Premier League"),
            ("ILT20", "International League T20"),
            ("SA20", "SA20"),
            ("Vitality Blast", "T20 Blast"),
            ("Women's T20 Blast", "Women's T20 Blast"),
            ("BBL 2026", "Big Bash League"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                result = resolve_match_identity(self.fixture(
                    competition=label, team1="Mumbai Indians", team2="Chennai Super Kings"
                ))
                self.assertEqual(result["format"], "T20_LEAGUE")
                self.assertEqual(result["competition"], expected)
                expected_type = "domestic_league" if expected in {"T20 Blast", "Women's T20 Blast"} else "franchise_league"
                self.assertEqual(result["competition_type"], expected_type)

    def test_known_ground_aliases_resolve_to_canonical_ground(self):
        for label, expected in (("MCG", "Melbourne Cricket Ground"),
                                ("Optus Stadium", "Perth Stadium"),
                                ("Brisbane Cricket Ground", "The Gabba"),
                                ("Barabati Stadium, Cuttack", "Barabati Stadium")):
            with self.subTest(label=label):
                name, status = resolve_ground_name(label)
                self.assertEqual(name, expected)
                self.assertIn(status, {"registered", "registered_alias"})

    def test_new_unknown_ground_is_preserved_not_rejected(self):
        name, status = resolve_ground_name("New City Cricket Ground")
        self.assertEqual(name, "New City Cricket Ground")
        self.assertEqual(status, "unregistered_preserved")

    def test_missing_identity_fields_are_reported_without_guessing(self):
        result = resolve_match_identity(self.fixture(venue=""))
        self.assertIn("ground", result["missing"])
        self.assertFalse(result["ready"])
        result = resolve_match_identity({
            "format_str": "T20", "venue": {"name": "Barabati Stadium"}
        })
        self.assertIn("teams", result["missing"])
        result = resolve_match_identity({
            "teama": {"name": "India"}, "teamb": {"name": "Sri Lanka"},
            "venue": {"name": "Barabati Stadium"}
        })
        self.assertIn("format", result["missing"])

    def test_franchise_teams_can_identify_league_without_series_title(self):
        result = resolve_match_identity(self.fixture(
            competition="Season 2026", team1="Mumbai Indians", team2="Chennai Super Kings"
        ))
        self.assertEqual(result["competition"], "Indian Premier League")
        self.assertEqual(result["competition_type"], "franchise_league")
        result = resolve_match_identity(self.fixture(
            competition="Season 2026", team1="Mumbai Indians Women",
            team2="Delhi Capitals Women"
        ))
        self.assertEqual(result["competition"], "Women's Premier League")
        self.assertEqual(result["competition_type"], "franchise_league")

    def test_unknown_competition_is_not_mislabeled_as_domestic_or_rejected(self):
        result = resolve_match_identity(self.fixture(
            competition="Regional T20 Invitational", team1="City A", team2="City B"
        ))
        self.assertEqual(result["format"], "T20_LEAGUE")
        self.assertEqual(result["competition_type"], "unverified_t20_competition")
        result = resolve_match_identity(self.fixture(
            fmt="ODI", competition="Regional One Day Cup", team1="County A", team2="County B"
        ))
        self.assertEqual(result["format"], "ODI")
        self.assertEqual(result["competition_type"], "unverified_odi_competition")

    def test_the_hundred_has_its_own_ball_format_identity(self):
        result = resolve_match_identity(self.fixture(
            competition="The Hundred", team1="Oval Invincibles", team2="Manchester Originals"
        ))
        self.assertEqual(result["format"], "THE_HUNDRED")
        self.assertEqual(result["competition"], "The Hundred")

    def test_provider_alternate_team_and_ground_fields_are_supported(self):
        result = resolve_match_identity({
            "format": "T20", "team1": "India", "team2": "Sri Lanka",
            "ground_name": "Barabati Stadium", "series_name": "India tour"
        })
        self.assertTrue(result["ready"])
        self.assertEqual(result["venue"], "Barabati Stadium")

    def test_nested_provider_alternate_names_are_resolved(self):
        result = resolve_match_identity({
            "match_type": "T20 International",
            "team1": {"team_name": "India"},
            "team2": {"display_name": "Sri Lanka"},
            "venue": {"ground_name": "Barabati Stadium"},
            "series_name": "India tour",
        })
        self.assertTrue(result["ready"])
        self.assertEqual(result["format"], "T20I")
        self.assertEqual(result["venue"], "Barabati Stadium")

    def test_short_womens_league_alias_sets_female_scope(self):
        result = resolve_match_identity(self.fixture(
            competition="WPL", team1="Mumbai Indians", team2="Delhi Capitals"
        ))
        self.assertEqual(result["competition"], "Women's Premier League")
        self.assertEqual(result["gender"], "female")
        result = resolve_match_identity(self.fixture(
            competition="WBBL", team1="Sydney Sixers", team2="Melbourne Stars"
        ))
        self.assertEqual(result["competition"], "Women's Big Bash League")
        self.assertEqual(result["gender"], "female")

    def test_team_gender_does_not_mix_womens_and_mens_fixtures(self):
        result = resolve_match_identity(self.fixture(
            team1="India Women", team2="Sri Lanka Women", competition="Women's T20 World Cup"
        ))
        self.assertEqual(result["gender"], "female")
        self.assertEqual(result["format"], "T20I")


if __name__ == "__main__":
    unittest.main()
