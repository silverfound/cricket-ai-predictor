import unittest

import pandas as pd

from scripts.update_checkpoint_ground_component import _projection_chronological_masks


class ProjectionChronologicalSplitTests(unittest.TestCase):
    def test_uses_2024_for_training_and_keeps_2025_plus_unseen(self):
        frame = pd.DataFrame({
            "date": ["2023-12-31", "2024-01-01", "2024-12-31", "2025-01-01", "2026-06-01", None]
        })

        train, test = _projection_chronological_masks(frame)

        self.assertEqual(train.tolist(), [True, True, True, False, False, False])
        self.assertEqual(test.tolist(), [False, False, False, True, True, False])
        self.assertFalse((train & test).any())
        self.assertTrue((train | test).sum() == 5)


if __name__ == "__main__":
    unittest.main()
