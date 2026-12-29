import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import generic_apply  # noqa: E402


def row(lot_id, part_id, name, **cells):
    return {"location": f"BIN-{lot_id}", "current_name": name, "purchased_candidates": "",
            "confirmed_package": "", "confirmed_tolerance": "", "confirmed_voltage": "",
            "count": "", "lot_id": str(lot_id), "part_id": str(part_id), **cells}


def part(name, description=""):
    return {"name": name, "description": description, "comment": "", "footprint": None}


def lot(part_id):
    return {"id_part": part_id, "amount": 0.0, "instock_unknown": 1,
            "comment": "Located; quantity not counted."}


def changes_for(rows, parts, lots, overrides=()):
    for records in (parts, lots):
        for identifier, record in records.items():
            record["id"] = identifier
    planned = generic_apply.plan_changes(
        rows, list(overrides), parts, lots, {"0805": 9}, "2000-01-01")
    return {(c["kind"], c["id"], c["field"]): c["new"] for c in planned}


class GenericApplyTests(unittest.TestCase):
    def test_single_lot_bin_gets_package_preferred_part_and_count(self):
        rows = [row(1, 1, "10K ohm resistor (generic)", confirmed_package="805",
                    count="approx 80", purchased_candidates=
                    "0603WAF1002T5E (0603, ±1%) | 0805W8F1002T5E (0805, ±1%)")]
        new = changes_for(rows, {1: part("10K ohm resistor (generic)")}, {1: lot(1)})

        self.assertEqual("10K ohm resistor 0805 (generic)", new["part", 1, "name"])
        self.assertEqual(9, new["part", 1, "footprint"])
        self.assertIn("preferred part 0805W8F1002T5E", new["part", 1, "description"])
        self.assertEqual(80.0, new["lot", 1, "amount"])
        self.assertIs(False, new["lot", 1, "instock_unknown"])
        self.assertNotIn("not counted", new["lot", 1, "comment"])

    def test_shared_part_keeps_box_details_on_each_lot(self):
        name = "Inventory: 47 uF 35 V capacitor"
        rows = [row(1, 1, name, confirmed_package="D6x8"),
                row(2, 1, name, confirmed_package="D8x11")]
        new = changes_for(rows, {1: part(name)}, {1: lot(1), 2: lot(1)},
                          [{"lot_id": "1", "voltage": "50"}])

        self.assertNotIn(("part", 1, "description"), new)
        self.assertIn("D6x8; 50 V", new["lot", 1, "comment"])
        self.assertIn("D8x11", new["lot", 2, "comment"])

    def test_package_conflicting_with_name_is_rejected(self):
        rows = [row(1, 1, "0 ohm resistor 1206 (generic)", confirmed_package="805")]
        with self.assertRaises(ValueError):
            changes_for(rows, {1: part("0 ohm resistor 1206 (generic)")}, {1: lot(1)})

    def test_apply_skips_a_record_edited_since_the_preview(self):
        changes = [{"kind": "lot", "id": 1, "name": "x", "field": "amount",
                    "old": 0.0, "new": 5.0}]
        with mock.patch.object(generic_apply, "api", return_value={"amount": 3}) as api:
            done, skipped = generic_apply.apply_changes(changes, "http://x", "token")

        self.assertEqual((0, 1), (done, len(skipped)))
        self.assertEqual(1, api.call_count)


if __name__ == "__main__":
    unittest.main()
