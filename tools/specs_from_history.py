"""Record tolerance/voltage/dielectric on generic chip bins from past purchases.

The lowest rating ever bought for that value and package is recorded, marked
"From purchase history" so it is never mistaken for a check of the part itself.
Without --apply nothing is changed; with it, PARTDB_TOKEN must be set.
"""

import argparse
import csv
import html
import os
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from generic_apply import FIELDS, apply_changes
from generic_review import chip_size, location_path, value_of


MARK = "From purchase history"
TOLERANCE = re.compile(r"±\s*(\d*\.?\d+)\s*%")
VOLTAGE = re.compile(r"\b(\d*\.?\d+)\s*V\b")
DIELECTRIC = re.compile(r"\b(X5R|X6S|X7R|X7S|C0G|NP0|Y5V)\b")


def bin_specs(kind, name, candidates):
    """Return the worst-case specs shared by the purchases, or "" if unknown."""
    if kind == "R":
        found = [TOLERANCE.search(text) for text in candidates]
        if not candidates or not all(found):
            return ""
        return f"±{max(float(m[1]) for m in found):g}%"

    label = VOLTAGE.search(name)
    rated = []
    for text in candidates:
        volts = VOLTAGE.search(text)
        if not volts:
            return ""
        # A bin labelled 50 V was not filled from a 16 V purchase.
        if not label or float(volts[1]) >= float(label[1]):
            rated.append((float(volts[1]), DIELECTRIC.search(text)))
    if not rated or not all(d for _, d in rated):
        return ""
    dielectrics = "/".join(sorted({d[1] for _, d in rated}))
    return f"{min(v for v, _ in rated):g} V; {dielectrics}"


def plan(database, boxes, today):
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        locations = {i: (name, parent) for i, name, parent in connection.execute(
            "select id, name, parent_id from storelocations")}
        rows = connection.execute(
            "select p.id, p.name, p.manufacturer_product_number, p.description, "
            "f.name, l.id_store_location from parts p "
            "left join footprints f on f.id = p.id_footprint "
            "left join part_lots l on l.id_part = p.id order by p.id").fetchall()

    bought, bins = {}, []
    for part_id, name, mpn, description, footprint, location in rows:
        description = html.unescape(description or "").replace("\r\n", "\n")
        word = re.search(r"resistor|capacitor", description if mpn else name, re.IGNORECASE)
        if not word:
            continue
        kind = word[0][0].upper()
        if mpn:
            key = (kind, value_of(kind, description),
                   chip_size(f"{footprint} {description}"))
            bought.setdefault(key, {})[part_id] = description
        else:
            path = location_path(locations, location)
            if path.split(">")[0] in boxes and "mix" not in f"{name} {description}".lower():
                bins.append((part_id, name, kind, description,
                             chip_size(f"{name} {footprint}"), path))

    changes = []
    for part_id, name, kind, description, package, path in bins:
        value = value_of(kind, name)
        if not value or MARK in description:
            continue
        # Without a package, a resistor match says too little.
        if kind == "R" and not package:
            continue
        candidates = [text for (k, v, size), parts in bought.items()
                      if (k, v) == (kind, value) and (not package or size == package)
                      for text in parts.values()]
        specs = bin_specs(kind, name, candidates)
        if specs:
            line = f"{MARK} {today}: {specs}."
            changes.append(dict(zip(FIELDS, (
                "part", part_id, f"{path} {name}", "description", description,
                f"{description}\n\n{line}" if description else line))))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True,
                        help="Snapshot copy of Part-DB app.db, never the live file")
    parser.add_argument("--boxes", nargs="+", required=True, help="e.g. BOX-01 BOX-02")
    parser.add_argument("--preview", type=Path, required=True,
                        help="Private CSV listing every change")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--url", default="http://localhost:8080")
    args = parser.parse_args()

    changes = plan(args.database, set(args.boxes), date.today().isoformat())
    with args.preview.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(changes)
    print(f"{len(changes)} bins to annotate -> {args.preview}")
    if not args.apply:
        return
    token = os.environ.get("PARTDB_TOKEN")
    if not token:
        raise SystemExit("Set PARTDB_TOKEN to an edit-scope Part-DB API token")
    done, skipped = apply_changes(changes, args.url, token)
    print(f"Updated {done} records, skipped {len(skipped)}")
    for line in skipped:
        print(f"  {line}")


if __name__ == "__main__":
    main()
