import csv
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tools.prepare_import import build_catalog, category, combine, read_order, reconcile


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


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "snapshot.db"
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript("""
                CREATE TABLE manufacturers (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE suppliers (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE parts (id INTEGER PRIMARY KEY, manufacturer_product_number TEXT,
                                    id_manufacturer INTEGER);
                CREATE TABLE orderdetails (part_id INTEGER, id_supplier INTEGER, supplierpartnr TEXT);
                INSERT INTO manufacturers VALUES (1, 'Example'), (2, 'Other'), (3, 'Texas Instruments');
                INSERT INTO suppliers VALUES (1, 'LCSC'), (2, 'DigiKey');
                INSERT INTO parts VALUES
                    (1, 'P-1', 1), (2, 'P-2', 2), (3, 'DUP', 1),
                    (4, 'DUP', 1), (5, 'NO-MAKER', NULL), (6, 'P-6', 1),
                    (7, 'TI-PART', 3);
                INSERT INTO orderdetails VALUES
                    (1, 1, 'C100'), (1, 1, 'C100'), (2, 1, 'C200'),
                    (3, 1, 'SHARED'), (4, 1, 'SHARED'), (5, 1, 'C500');
            """)
            db.commit()

    def line(self, sku="C100", mpn="P-1", manufacturer="Example", supplier="LCSC"):
        return {"sku": sku, "mpn": mpn, "manufacturer": manufacturer, "supplier": supplier}

    def test_exact_sku_and_mpn_match_and_missing_supplier_link(self):
        results = reconcile([
            self.line(),
            self.line(supplier="DigiKey", sku="C100"),
            self.line(sku="C700", mpn="TI-PART", manufacturer="TI"),
            self.line(sku="NEW", mpn="NEW-PART"),
        ], self.database)
        self.assertEqual([r["status"] for r in results], ["existing", "existing", "existing", "new"])
        self.assertEqual(results[0]["candidate_part_ids"], "1")
        self.assertIn("not linked", results[1]["reason"])

    def test_conflicts_ambiguity_and_incomplete_identity_require_review(self):
        results = reconcile([
            self.line(sku="C100", mpn="P-6"),
            self.line(sku="C200", mpn="P-2", manufacturer="Example"),
            self.line(sku="SHARED", mpn="DUP"),
            self.line(sku="C500", mpn="NO-MAKER"),
            self.line(sku="C999", mpn="P-2", manufacturer="Example"),
        ], self.database)
        self.assertTrue(all(r["status"] == "review" for r in results))
        self.assertEqual(results[0]["candidate_part_ids"], "1;6")
        self.assertEqual(results[2]["candidate_part_ids"], "3;4")

    def test_conflicting_input_skus_and_manufacturers_require_review(self):
        results = reconcile([
            self.line(sku="SAME", mpn="NEW1"),
            self.line(sku="SAME", mpn="NEW2"),
            self.line(sku="A", mpn="NEW3", manufacturer="Example"),
            self.line(sku="B", mpn="NEW3", manufacturer="Other"),
        ], self.database)
        self.assertTrue(all(r["status"] == "review" for r in results))

    def test_cli_writes_new_candidates_only_and_leaves_snapshot_unchanged(self):
        source = Path(self.directory.name)
        (source / "LCSC__WM123_20261219.csv").write_text(
            "LCSC Part Number,Manufacture Part Number,Manufacturer,Description,"
            "Quantity,Package,Unit Price($),Ext.Price($)\n"
            "C100,P-1,Example,Resistor,5,0805,0.12,0.60\n"
            "CNEW,NEW-PART,Example,Resistor,5,0805,0.12,0.60\n"
            "CX,P-2,Example,Resistor,5,0805,0.12,0.60\n",
            encoding="utf-8",
        )
        manifest = source / "manifest.json"
        manifest.write_text(json.dumps(["LCSC__WM123_20261219.csv"]), encoding="utf-8")
        output = source / "output"
        before = self.database.read_bytes()
        subprocess.run(
            [sys.executable, "-m", "tools.prepare_import", "--manifest", str(manifest),
             "--source", str(source), "--output", str(output), "--database", str(self.database)],
            check=True, capture_output=True,
        )
        with (output / "reconciliation.csv").open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual([r["status"] for r in csv.DictReader(stream)], ["existing", "new", "review"])
        with (output / "new_parts.csv").open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual([r["mpn"] for r in csv.DictReader(stream)], ["NEW-PART"])
        self.assertFalse((output / "partdb_import.csv").exists())
        self.assertEqual(self.database.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
