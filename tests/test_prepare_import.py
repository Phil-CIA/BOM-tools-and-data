import csv
import tempfile
import unittest
from pathlib import Path

from tools.prepare_import import build_catalog, category, combine, read_order


class ImportTests(unittest.TestCase):
    def write_order(self, directory, name, manufacturer="Example", quantity="10", subtotal="1.00"):
        path = Path(directory) / name
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["DigiKey Part #", "Manufacturer Part Number", "Manufacturer",
                             "Description", "Quantity", "Backorder", "Unit Price", "Extended Price"])
            writer.writerow(["SKU-1", "R-10K", manufacturer, "RES SMD 10K", quantity, "0", "$0.10", "$1.00"])
            writer.writerow(["", "", "", "", "", "", "Subtotal", f"${subtotal}"])
        return path

    def test_duplicate_export_not_double_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.write_order(directory, "DK_PRODUCTS_123.csv")
            duplicate = self.write_order(directory, "DK_PRODUCTS_123 (1).csv")
            lines, duplicates = combine([first, duplicate])
            self.assertEqual(len(lines), 1)
            self.assertEqual(duplicates, [duplicate.name])
            self.assertEqual(lines[0]["quantity_purchased"], 10)

    def test_conflicting_exports_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.write_order(directory, "DK_PRODUCTS_123.csv")
            other = self.write_order(directory, "DK_PRODUCTS_123 (1).csv", quantity="20")
            with self.assertRaisesRegex(ValueError, "Conflicting exports"):
                combine([first, other])

    def test_catalog_separates_manufacturers_and_omits_stock_and_price(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.write_order(directory, "DK_PRODUCTS_123.csv")
            second = self.write_order(directory, "DK_PRODUCTS_456.csv")
            third = self.write_order(directory, "DK_PRODUCTS_789.csv", manufacturer="Other")
            lines, _ = combine([first, second, third])
            catalog, rankings = build_catalog(lines)
            self.assertEqual(len(catalog), 2)
            self.assertEqual(rankings[0]["distinct_orders"], 2)
            self.assertEqual(rankings[0]["quantity_purchased"], 20)
            for part in catalog:
                self.assertEqual(part["needs_review"], "1")
                self.assertTrue({"amount", "quantity", "price", "storage_location"}.isdisjoint(part))

    def test_subtotal_and_invalid_quantity_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_order(directory, "DK_PRODUCTS_123.csv", subtotal="2.00")
            with self.assertRaisesRegex(ValueError, "Subtotal"):
                read_order(path)
            path = self.write_order(directory, "DK_PRODUCTS_456.csv", quantity="-1")
            with self.assertRaisesRegex(ValueError, "positive"):
                read_order(path)

    def test_known_alias_merges_without_losing_source_manufacturer(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.write_order(directory, "DK_PRODUCTS_123.csv", manufacturer="TI")
            second = self.write_order(directory, "DK_PRODUCTS_456.csv", manufacturer="Texas Instruments")
            lines, _ = combine([first, second])
            catalog, rankings = build_catalog(lines)
            self.assertEqual(len(catalog), 1)
            self.assertEqual(catalog[0]["manufacturer"], "Texas Instruments")
            self.assertEqual(rankings[0]["distinct_orders"], 2)
            self.assertEqual(lines[0]["manufacturer"], "TI")

    def test_lcsc_and_digikey_same_part_merge_and_preserve_supplier_skus(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.write_order(directory, "DK_PRODUCTS_123.csv")
            second = Path(directory) / "LCSC__WM123_20261219.csv"
            second.write_text(
                "LCSC Part Number,Manufacture Part Number,Manufacturer,Description,"
                "Quantity,Package,Unit Price($),Ext.Price($)\n"
                "C123,R-10K,Example,Thick Film Resistor,5,0805,0.12,0.60\n",
                encoding="utf-8",
            )
            lines, _ = combine([first, second])
            catalog, rankings = build_catalog(lines)
            self.assertEqual(len(catalog), 1)
            self.assertEqual(rankings[0]["quantity_purchased"], 15)
            self.assertIn("LCSC: C123", catalog[0]["notes"])
            self.assertIn("DigiKey: SKU-1", catalog[0]["notes"])
            self.assertEqual(catalog[0]["footprint"], "0805")

    def test_specific_categories_take_precedence(self):
        self.assertEqual(category("LED Driver IC 1 Output"), "ICs>Logic and interface")
        self.assertEqual(category("1mOhm Current Sense Resistor"), "Passives>Resistors")
        self.assertEqual(category("12VC Clamp TVS DIODE"), "Protection")
        self.assertEqual(category("-"), "Unclassified")
        self.assertEqual(category("Crystal 32.768kHz 12.5pF"), "Timing>Crystals and oscillators")
        self.assertEqual(category("19ns@4.5V,50pF SO-16 Shift Registers"), "ICs>Logic and interface")
        self.assertEqual(category("High Side Switch OR Controllers, Ideal Diodes"), "ICs>Power")
        self.assertEqual(category("47uF 100V Through Hole"), "Passives>Capacitors")


if __name__ == "__main__":
    unittest.main()
