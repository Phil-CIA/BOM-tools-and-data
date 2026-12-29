"""Make a fill-in sheet for generic resistor/capacitor bins from a Part-DB snapshot."""

import argparse
import csv
import html
import re
import sqlite3
from contextlib import closing
from pathlib import Path


SCALE = {"": 1, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
         "k": 1e3, "K": 1e3, "M": 1e6}
CAPACITANCE = re.compile(r"(\d*\.?\d+)\s*([pnuµm]?)F\b")
RESISTANCE = re.compile(r"(\d*\.?\d+)\s*([mkKM]?)\s*(?:Ω|ohm\b)", re.IGNORECASE)
# Schematic values usually omit the unit: "4.7k", "499R", "22".
SCHEMATIC_RESISTANCE = re.compile(r"\s*(\d*\.?\d+)\s*([mkKM]?)(?:R|Ω|ohm)?(?![\w.])")
CHIP_SIZE = re.compile(r"(?<![\d.])(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")
BLANK_COLUMNS = ("confirmed_package", "confirmed_tolerance", "confirmed_voltage",
                 "count", "same_as_mpn", "owner_notes")


def value_of(kind, text, schematic=False):
    if kind == "R":
        match = (SCHEMATIC_RESISTANCE.match(text) if schematic
                 else RESISTANCE.search(text))
    else:
        match = CAPACITANCE.search(text)
    if not match:
        return None
    # "m" is milli and "M" is mega, so the prefix stays case-sensitive.
    return float(f"{float(match[1]) * SCALE[match[2]]:.6g}")


def chip_size(text):
    match = CHIP_SIZE.search(text or "")
    return match[1] if match else ""


def first(pattern, text):
    match = re.search(pattern, text)
    return match[0] if match else ""


def read_order(path):
    lines = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            kind = {"R_": "R", "C_": "C", "CP": "C"}.get(row["Package"][:2])
            if not kind:
                continue
            tolerance = re.search(r"(\d*\.?\d+)\s*%", row["Value"])
            # A generic bin can never stand in for a precision resistor.
            if kind == "R" and tolerance and float(tolerance[1]) < 1:
                continue
            value = value_of(kind, row["Value"], schematic=True)
            if value is not None:
                lines.append((kind, value, chip_size(row["Package"]), row))
    return lines


def location_path(locations, identifier):
    names = []
    while identifier:
        name, identifier = locations[identifier]
        names.append(name)
    return ">".join(reversed(names))


def natural_key(text):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def review_rows(database, order_lines):
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        locations = {i: (name, parent) for i, name, parent in connection.execute(
            "select id, name, parent_id from storelocations")}
        parts = connection.execute(
            "select p.id, p.name, p.manufacturer_product_number, p.description, "
            "f.name, l.id, l.id_store_location from parts p "
            "left join footprints f on f.id = p.id_footprint "
            "left join part_lots l on l.id_part = p.id").fetchall()

    generic, known = [], {}
    for part_id, name, mpn, description, footprint, lot_id, location in parts:
        description = html.unescape(description or "")
        path = location_path(locations, location)
        if not mpn:
            word = re.search(r"\b(resistor|capacitor)\b", name, re.IGNORECASE)
            if word:
                kind = word[1][0].upper()
                generic.append((part_id, lot_id, name, kind, value_of(kind, name),
                                chip_size(f"{name} {footprint}"), path))
            continue
        word = re.search(r"resistor|capacitor", description, re.IGNORECASE)
        if not word:
            continue
        kind = word[0][0].upper()
        value = value_of(kind, description)
        package = chip_size(f"{footprint} {description}")
        details = [package or footprint or "package?",
                   first(r"±\s*\d*\.?\d+\s*%", description),
                   first(r"\b\d*\.?\d+\s*V\b", description), path]
        entry = f"{mpn} ({', '.join(d for d in details if d)})"
        known.setdefault((kind, value), {})[part_id] = (package, entry)

    rows = []
    for part_id, lot_id, name, kind, value, package, path in generic:
        wanted = [
            f"{row['Value']} {size or row['Package']}: {row['Designator']}"
            for line_kind, line_value, size, row in order_lines
            if (line_kind, line_value) == (kind, value)
            and (not package or package == size)
        ]
        candidates = sorted(
            entry for size, entry in known.get((kind, value), {}).values()
            if value is not None and (not package or not size or package == size))
        rows.append({
            "priority": "ORDER" if wanted else "later",
            "location": path, "current_name": name, "package_now": package,
            "order_lines": " | ".join(wanted),
            "purchased_candidates": " | ".join(candidates),
            **dict.fromkeys(BLANK_COLUMNS, ""),
            "part_id": part_id, "lot_id": lot_id,
        })
    rows.sort(key=lambda r: (r["priority"] != "ORDER", natural_key(r["location"])))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True,
                        help="Snapshot copy of Part-DB app.db, never the live file")
    parser.add_argument("--order", type=Path, required=True,
                        help="CSV with Value, Package (footprint) and Designator columns")
    parser.add_argument("--output", type=Path, required=True,
                        help="New private CSV; an existing sheet is never overwritten")
    args = parser.parse_args()
    rows = review_rows(args.database, read_order(args.order))
    if not rows:
        raise ValueError("No generic resistor or capacitor entries found")
    with args.output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    touched = sum(r["priority"] == "ORDER" for r in rows)
    print(f"{len(rows)} generic bins, {touched} touched by the order -> {args.output}")


if __name__ == "__main__":
    main()
