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
            ("BBL 2026", "Big Bash League"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                result = resolve_match_identity(self.fixture(
                    competition=label, team1="Mumbai Indians", team2="Chennai Super Kings"
                ))
                self.assertEqual(result["format"], "T20_LEAGUE")
                self.assertEqual(result["competition"], expected)
                self.assertEqual(result["competition_type"], "franchise_league")

    def test_known_ground_aliases_resolve_to_canonical_ground(self):
        for label, expected in (("MCG", "Melbourne Cricket Ground"),
                                ("Optus Stadium", "Perth Stadium"),
                                ("Brisbane Cricket Ground", "The Gabba")):
            with self.subTest(label=label):
                name, status = resolve_ground_name(label)
                self.assertEqual(name, expected)
                self.assertEqual(status, "registered")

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

    def test_the_hundred_has_its_own_ball_format_identity(self):
        result = resolve_match_identity(self.fixture(
            competition="The Hundred", team1="Oval Invincibles", team2="Manchester Originals"
        ))
        self.assertEqual(result["format"], "THE_HUNDRED")
        self.assertEqual(result["competition"], "The Hundred")

    def test_team_gender_does_not_mix_womens_and_mens_fixtures(self):
        result = resolve_match_identity(self.fixture(
            team1="India Women", team2="Sri Lanka Women", competition="Women's T20 World Cup"
        ))
        self.assertEqual(result["gender"], "female")
        self.assertEqual(result["format"], "T20I")


if __name__ == "__main__":
    unittest.main()
