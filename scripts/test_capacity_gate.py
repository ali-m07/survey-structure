import runpy
import unittest
from pathlib import Path

gate = runpy.run_path(str(Path(__file__).with_name("capacity-check.py")))["save_gate"]


class SaveBudget(unittest.TestCase):
    def test_strict_p95(self):
        self.assertTrue(gate([100, 499], 2, 500))
        self.assertFalse(gate([500], 1, 500))

    def test_missing_successes(self):
        self.assertFalse(gate([100], 2, 500))
        self.assertFalse(gate([], 1, 500))


if __name__ == "__main__":
    unittest.main()
