"""Prepare reviewed Part-DB catalog data; never modify live inventory."""

import argparse
import csv
import hashlib
import html
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


FORMATS = {
    "LCSC": {
        "sku": "LCSC Part Number",
        "mpn": "Manufacture Part Number",
        "unit_price_usd": "Unit Price($)",
        "extended_price_usd": "Ext.Price($)",
    },
    "DigiKey": {
        "sku": "DigiKey Part #",
        "mpn": "Manufacturer Part Number",
        "unit_price_usd": "Unit Price",
        "extended_price_usd": "Extended Price",
    },
}

MANUFACTURER_ALIASES = {
    "ti": "Texas Instruments",
    "texas instruments": "Texas Instruments",
    "st": "STMicroelectronics",
    "stmicroelectronics": "STMicroelectronics",
}


def manufacturer_name(name):
    return MANUFACTURER_ALIASES.get(name.casefold(), name)


def money(value):
    result = Decimal(value.strip().removeprefix("$").replace(",", ""))
    if not result.is_finite() or result < 0:
        raise ValueError(f"Invalid price: {value!r}")
    return result


def category(description):
    text = description.lower()
    rules = [
        (r"resistor|^res smd|potentiometer", "Passives>Resistors"),
        (r"capacitor|^(?:\u00b1\d+%\s+)?\d+(?:\.\d+)?\s*[pnum]f\b",
         "Passives>Capacitors"),
        (r"inductor|^fixed ind|ferrite bead", "Passives>Inductors and ferrites"),
        (r"transformer", "Passives>Transformers"),
        (r"crystal|oscillator", "Timing>Crystals and oscillators"),
        (r"\bled\b(?! driver)|lcd, oled", "Optoelectronics"),
        (r"tvs|esd diode|fuse|inrush current", "Protection"),
        (r"ideal diode", "ICs>Power"),
        (r"diode|rectifier", "Semiconductors>Diodes"),
        (r"mosfet|[np]-channel|\bscr\b", "Semiconductors>Transistors and thyristors"),
        (r"connector|header|terminal block|^conn\b", "Connectors"),
        (r"slide switch|tactile switch", "Switches"),
        (r"test point", "Test points"),
        (r"sensor", "Sensors"),
        (r"rf transceiver modules", "Modules>RF"),
        (r"microcontroller|^ic mcu", "ICs>Microcontrollers"),
        (r"regulator|power management|switching controller|ideal diode|"
         r"high side switch|current regulation|industrial rpp", "ICs>Power"),
        (r"amplifier|op amps|comparators|energy metering", "ICs>Analog"),
        (r"shift register|memory|translators|buffers, drivers|"
         r"interface controller|analog switch|^ic switch|led driver|"
         r"transceiver.*controllers", "ICs>Logic and interface"),
    ]
    for pattern, name in rules:
        if re.search(pattern, text):
            return name
    return "Unclassified"


def read_order(path):
    match = re.fullmatch(
        r"(?:LCSC__(WM\d+)_\d+|DK_PRODUCTS_(\d+)(?: \(\d+\))?)\.csv",
        path.name,
    )
    if not match:
        raise ValueError(f"Unsupported order filename: {path.name}")
    supplier = "LCSC" if match[1] else "DigiKey"
    order = match[1] or match[2]
    fields = FORMATS[supplier]
    lines = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = set(fields.values()) | {"Manufacturer", "Description", "Quantity"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"{path.name}: missing columns {required - set(reader.fieldnames or [])}")
        for index, row in enumerate(reader, start=2):
            try:
                if None in row:
                    raise ValueError("Unexpected extra CSV columns")
                sku = row[fields["sku"]].strip()
                if not sku:
                    # DigiKey includes a non-product subtotal row.
                    if supplier == "DigiKey" and row["Unit Price"].strip() == "Subtotal":
                        subtotal = money(row["Extended Price"])
                        total = sum((Decimal(line["extended_price_usd"]) for line in lines), Decimal(0))
                        if total != subtotal:
                            raise ValueError(f"Subtotal {subtotal} differs from lines {total}")
                        continue
                    if all(not (value or "").strip() for value in row.values()):
                        continue
                    raise ValueError("Non-product row is not a recognized subtotal")
                mpn = row[fields["mpn"]].strip()
                manufacturer = row["Manufacturer"].strip()
                if not mpn or not manufacturer:
                    raise ValueError("Missing manufacturer or MPN")
                quantity = int(row["Quantity"])
                if quantity <= 0:
                    raise ValueError("Quantity must be positive")
                backorder = int(row.get("Backorder", "0"))
                if not 0 <= backorder <= quantity:
                    raise ValueError("Invalid backorder quantity")
                lines.append({
                    "supplier": supplier, "order": order, "source_file": path.name,
                    "source_row": index, "sku": sku, "mpn": mpn,
                    "manufacturer": manufacturer, "description": row["Description"].strip(),
                    "package": row.get("Package", "").strip(),
                    "quantity_purchased": quantity, "backorder": backorder,
                    "unit_price_usd": str(money(row[fields["unit_price_usd"]])),
                    "extended_price_usd": str(money(row[fields["extended_price_usd"]])),
                })
            except (ValueError, ArithmeticError, AttributeError, TypeError) as error:
                raise ValueError(f"{path.name}:{index}: {error}") from error
    if not lines:
        raise ValueError(f"{path.name}: no product lines")
    return supplier, order, lines


def combine(paths):
    orders = {}
    duplicates = []
    for path in paths:
        supplier, order, lines = read_order(path)
        key = supplier, order
        comparison = lambda rows: [
            {k: v for k, v in row.items() if k not in ("source_file", "source_row")}
            for row in rows
        ]
        if key in orders:
            if comparison(orders[key]) != comparison(lines):
                raise ValueError(f"Conflicting exports for {supplier} order {order}")
            duplicates.append(path.name)
        else:
            orders[key] = lines
    return [line for lines in orders.values() for line in lines], duplicates


def build_catalog(lines):
    groups = defaultdict(list)
    for line in lines:
        groups[manufacturer_name(line["manufacturer"]).casefold(),
               line["mpn"].casefold()].append(line)
    catalog, rankings = [], []
    for key, purchases in sorted(groups.items()):
        first = purchases[0]
        suppliers = sorted({(p["supplier"], p["sku"]) for p in purchases})
        descriptions = list(dict.fromkeys(p["description"] for p in purchases))
        packages = sorted({p["package"] for p in purchases if p["package"]})
        categories = {category(d) for d in descriptions} - {"Unclassified"}
        selected_category = next(iter(categories)) if len(categories) == 1 else "Unclassified"
        orders = {(p["supplier"], p["order"]) for p in purchases}
        quantity = sum(p["quantity_purchased"] for p in purchases)
        spent = sum((Decimal(p["extended_price_usd"]) for p in purchases), Decimal(0))
        notes = (
            f"Historical purchases: {quantity} units across {len(orders)} orders; "
            f"USD {spent} line-item spend (excludes shipping/tax). "
            "Current stock and location unknown. Not an approved standard or substitute. "
            "Supplier SKUs: " + "; ".join(f"{s}: {sku}" for s, sku in suppliers)
        )
        if len(packages) > 1:
            notes += "; Conflicting package labels: " + "; ".join(packages)
        catalog.append({
            "name": first["mpn"], "manufacturer": manufacturer_name(first["manufacturer"]),
            "mpn": first["mpn"], "description": html.escape(" | ".join(descriptions)),
            "category": selected_category,
            "footprint": packages[0] if len(packages) == 1 else "",
            "supplier": suppliers[0][0], "supplier_product_number": suppliers[0][1],
            "needs_review": "1", "tags": "purchase-history",
            "notes": html.escape(notes),
        })
        rankings.append({
            "manufacturer": manufacturer_name(first["manufacturer"]), "mpn": first["mpn"],
            "description": first["description"], "category": selected_category,
            "distinct_orders": len(orders), "quantity_purchased": quantity,
            "line_spend_usd": str(spent),
        })
    rankings.sort(key=lambda p: (-p["distinct_orders"], -p["quantity_purchased"], p["mpn"]))
    return catalog, rankings


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="JSON list of exact source filenames")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New private output directory")
    args = parser.parse_args()
    names = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(names, list) or not names or any(
        not isinstance(n, str) or "/" in n or "\\" in n for n in names
    ):
        raise ValueError("Manifest must contain plain filenames")
    paths = [args.source / name for name in names]
    lines, duplicates = combine(paths)
    catalog, rankings = build_catalog(lines)
    summary = {
        "source_files": len(paths), "duplicate_exports_skipped": duplicates,
        "distinct_orders": len({(p["supplier"], p["order"]) for p in lines}),
        "order_lines": len(lines), "unique_manufacturer_parts": len(catalog),
        "quantity_purchased": sum(p["quantity_purchased"] for p in lines),
        "line_spend_usd": str(sum((Decimal(p["extended_price_usd"]) for p in lines), Decimal(0))),
        "categories": dict(Counter(p["category"] for p in catalog)),
        "backordered_units": sum(p["backorder"] for p in lines),
        "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
    }
    args.output.mkdir(parents=True, exist_ok=False)
    write_csv(args.output / "purchase_lines.csv", lines)
    write_csv(args.output / "partdb_import.csv", catalog)
    write_csv(args.output / "purchase_frequency.csv", rankings)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "source_sha256"}, indent=2))


if __name__ == "__main__":
    main()
