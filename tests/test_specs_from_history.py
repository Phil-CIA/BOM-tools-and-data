import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from specs_from_history import bin_specs


class BinSpecsTest(unittest.TestCase):
    def test_resistor_takes_the_loosest_tolerance_bought(self):
        bought = ["1kΩ ±1% resistor", "1kΩ ±5% resistor"]
        self.assertEqual(bin_specs("R", "1K ohm resistor", bought), "±5%")
        self.assertEqual(bin_specs("R", "1K ohm resistor", ["1kΩ resistor"]), "")

    def test_capacitor_takes_lowest_rating_that_fits_the_label(self):
        bought = ["50V X5R capacitor", "25V X7R capacitor", "16V X7R capacitor"]
        self.assertEqual(bin_specs("C", "10uF 25V capacitor", bought), "25 V; X5R/X7R")
        self.assertEqual(bin_specs("C", "10uF capacitor", bought), "16 V; X5R/X7R")
        self.assertEqual(bin_specs("C", "10uF 100V capacitor", bought), "")

    def test_capacitor_without_full_specs_stays_unknown(self):
        self.assertEqual(bin_specs("C", "10uF capacitor", ["25V capacitor"]), "")
        self.assertEqual(bin_specs("C", "10uF capacitor", []), "")


if __name__ == "__main__":
    unittest.main()
