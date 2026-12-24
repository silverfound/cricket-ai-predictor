import unittest

from scripts.train_checkpoint_scenarios import select_training_format
from scripts.train_hundred_checkpoint import validate_hundred_states


class HundredOnlyTrainingTests(unittest.TestCase):
    def _state(self, fmt, checkpoint=5, gender="male"):
        return {
            "format": fmt,
            "gender": gender,
            "checkpoint": checkpoint,
            "date": "2025-08-01",
            "match_id": f"{fmt}-{gender}-{checkpoint}",
            "batting_team_won": 1,
            "final_innings_runs": 150,
            "final_innings_wickets": 5,
            "runs": 40,
            "wickets": 1,
            "runs_to_next_checkpoint": 30,
            "wickets_to_next_checkpoint": 1,
        }

    def test_format_selector_excludes_every_non_hundred_format(self):
        mixed = [
            self._state("ODI", checkpoint=10),
            self._state("T20I", checkpoint=6),
            self._state("T20_LEAGUE", checkpoint=6),
            self._state("THE_HUNDRED", checkpoint=5),
            self._state("THE_HUNDRED", checkpoint=10, gender="female"),
        ]
        selected = select_training_format(mixed, "THE_HUNDRED")
        self.assertEqual(len(selected), 2)
        self.assertEqual({row["format"] for row in selected}, {"THE_HUNDRED"})
        self.assertEqual({row["gender"] for row in selected}, {"male", "female"})

    def test_hundred_validation_accepts_five_ball_checkpoint_units(self):
        rows = [
            self._state("THE_HUNDRED", checkpoint=5, gender="male"),
            self._state("THE_HUNDRED", checkpoint=10, gender="female"),
            self._state("THE_HUNDRED", checkpoint=15, gender="male"),
            self._state("THE_HUNDRED", checkpoint=20, gender="female"),
        ]
        selected = validate_hundred_states(rows)
        self.assertEqual(len(selected), 4)
        self.assertEqual({row["checkpoint"] for row in selected}, {5, 10, 15, 20})

    def test_hundred_validation_rejects_invalid_checkpoint_units(self):
        rows = [self._state("THE_HUNDRED", checkpoint=6)]
        with self.assertRaisesRegex(RuntimeError, "Invalid The Hundred checkpoint"):
            validate_hundred_states(rows)

    def test_hundred_validation_rejects_non_cricket_gender_values(self):
        rows = [self._state("THE_HUNDRED", checkpoint=5, gender="mixed")]
        with self.assertRaisesRegex(RuntimeError, "gender values"):
            validate_hundred_states(rows)

    def test_selector_fails_if_hundred_is_absent(self):
        with self.assertRaisesRegex(RuntimeError, "No states found"):
            select_training_format([self._state("T20I", checkpoint=6)], "THE_HUNDRED")


if __name__ == "__main__":
    unittest.main()
