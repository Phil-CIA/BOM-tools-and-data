"""Preview, then apply, a filled generic-bin review sheet to Part-DB.

Without --apply nothing is changed. With --apply, edits go through the Part-DB API
using the token in the PARTDB_TOKEN environment variable.
"""

import argparse
import csv
import html
import json
import os
import re
import sqlite3
import urllib.request
from contextlib import closing
from datetime import date
from pathlib import Path

from generic_review import chip_size


MARK = "Owner check"
UNI_ROYAL = ("0603WAF", "0805W8F", "1206W4F")
VOLTAGE = re.compile(r"(\d*\.?\d+)\s*V\b")
FIELDS = ("kind", "id", "name", "field", "old", "new")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def parse_row(row, override):
    """Combine one sheet row with its override; blank override cells are ignored."""
    def pick(column, sheet_column):
        value = override.get(column) or row.get(sheet_column) or ""
        return value.strip().strip("`").strip()

    facts = {"chip": "", "package": "", "tolerance": pick("tolerance", "confirmed_tolerance"),
             "voltage": pick("voltage", "confirmed_voltage").rstrip("Vv "),
             "count": None, "approximate": False,
             "preferred": (override.get("preferred") or "").strip(),
             "note": (override.get("note") or "").strip()}

    package = pick("package", "confirmed_package")
    chip = re.fullmatch(r"(?:mix )?\(?(0?603|0?805|1206|2512)(?:, (±\d+%)\)| only)?", package)
    if chip:
        facts["chip"] = chip[1].zfill(4)
        facts["tolerance"] = facts["tolerance"] or chip[2] or ""
    else:
        facts["package"] = package

    count = pick("count", "count")
    if count:
        match = re.fullmatch(r"(~|app |approx )?\s*(\d+)", count)
        if not match:
            raise ValueError(f"{row['location']}: count {count!r} is not a number")
        facts["count"] = int(match[2])
        facts["approximate"] = bool(match[1])

    if not facts["preferred"] and facts["chip"] and "resistor" in row["current_name"]:
        for entry in row["purchased_candidates"].split(" | "):
            mpn = entry.split(" (")[0]
            if mpn.startswith(UNI_ROYAL) and chip_size(entry[len(mpn):]) == facts["chip"]:
                facts["preferred"] = mpn
                break
    return facts


def new_name(name, facts, location):
    if facts["chip"]:
        existing = chip_size(name)
        if existing and existing != facts["chip"]:
            raise ValueError(f"{location}: name says {existing}, sheet says {facts['chip']}")
        if not existing and name.endswith(" (generic)"):
            name = f"{name.removesuffix(' (generic)')} {facts['chip']} (generic)"
    if facts["voltage"]:
        name = VOLTAGE.sub(f"{facts['voltage']} V", name)
    return name


def fact_text(facts):
    parts = [facts["chip"] or facts["package"], facts["tolerance"],
             f"{facts['voltage']} V" if facts["voltage"] else "",
             f"preferred part {facts['preferred']}" if facts["preferred"] else "",
             facts["note"]]
    return "; ".join(p for p in parts if p)


def append_line(text, line):
    text = text or ""
    if not line or MARK in text:
        return text
    return f"{text}\n\n{line}" if text else line


def load_state(database):
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        parts = {r["id"]: dict(r) for r in connection.execute(
            "select id, name, description, comment, id_footprint footprint from parts")}
        lots = {r["id"]: dict(r) for r in connection.execute(
            "select id, id_part, amount, instock_unknown, comment from part_lots")}
        footprints = {name: i for i, name in connection.execute(
            "select id, name from footprints")}
    return parts, lots, footprints


def plan_changes(rows, overrides, parts, lots, footprints, today):
    by_lot = {o["lot_id"]: o for o in overrides}
    unused = set(by_lot) - {r["lot_id"] for r in rows}
    if unused:
        raise ValueError(f"Overrides for lots that are not in the sheet: {sorted(unused)}")
    per_part = {}
    for lot in lots.values():
        per_part[lot["id_part"]] = per_part.get(lot["id_part"], 0) + 1

    changes = []

    def change(kind, identifier, name, field, old, new):
        if old != new:
            changes.append(dict(zip(FIELDS, (kind, identifier, name, field, old, new))))

    for row in rows:
        override = by_lot.get(row["lot_id"], {})
        facts = parse_row(row, override)
        part, lot = parts[int(row["part_id"])], lots[int(row["lot_id"])]
        text = fact_text(facts)
        if not text and facts["count"] is None:
            continue
        name = new_name(part["name"], facts, row["location"])
        shared = per_part[part["id"]] == 1
        line = f"{MARK} {today}: {text}." if text else ""

        change("part", part["id"], part["name"], "name", part["name"], name)
        lot_line = ""
        if shared:
            # The description repeats the value, so a corrected voltage applies there too.
            description = html.unescape(part["description"] or "")
            fixed = (VOLTAGE.sub(f"{facts['voltage']} V", description)
                     if facts["voltage"] else description)
            change("part", part["id"], name, "description",
                   description, append_line(fixed, line))
            if facts["chip"]:
                change("part", part["id"], name, "footprint",
                       part["footprint"], footprints[facts["chip"]])
        else:
            lot_line = line

        if facts["count"] is not None:
            change("lot", lot["id"], name, "amount",
                   float(lot["amount"]), float(facts["count"]))
            change("lot", lot["id"], name, "instock_unknown",
                   bool(lot["instock_unknown"]), False)
            estimate = "approximate owner estimate" if facts["approximate"] else "owner count"
            suffix = f"Quantity is an {estimate}."
            lot_line = f"{lot_line} {suffix}" if lot_line else f"{MARK} {today}: {estimate}."
        comment = html.unescape(lot["comment"] or "")
        updated = append_line(comment, lot_line)
        if facts["count"] is not None:
            updated = updated.replace("; quantity not counted.", ".")
        change("lot", lot["id"], name, "comment", comment, updated)
    return changes


def api(base, token, method, path, body=None):
    request = urllib.request.Request(
        base + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                 "Content-Type": "application/merge-patch+json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def current_value(record, field):
    value = record.get(field)
    if field == "footprint":
        if isinstance(value, dict):
            value = value.get("id") or value.get("@id")
        return int(str(value).rsplit("/", 1)[-1]) if value else None
    if field == "amount":
        return float(value or 0)
    if field == "instock_unknown":
        return bool(value)
    return html.unescape(value or "").replace("\r\n", "\n")


def apply_changes(changes, base, token):
    grouped = {}
    for item in changes:
        grouped.setdefault((item["kind"], item["id"]), []).append(item)
    done, skipped = 0, []
    for (kind, identifier), items in grouped.items():
        path = f"/api/{'parts' if kind == 'part' else 'part_lots'}/{identifier}"
        record = api(base, token, "GET", path)
        body = {}
        for item in items:
            current = current_value(record, item["field"])
            old = item["old"]
            if isinstance(old, str):
                old = old.replace("\r\n", "\n")
            if current == item["new"]:
                continue
            if current != old:
                skipped.append(f"{path} {item['field']}: changed since the preview")
                body = {}
                break
            body[item["field"]] = (f"/api/footprints/{item['new']}"
                                   if item["field"] == "footprint" else item["new"])
        if body:
            api(base, token, "PATCH", path, body)
            done += 1
    return done, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True,
                        help="Snapshot copy of Part-DB app.db, never the live file")
    parser.add_argument("--sheet", type=Path, required=True, help="Filled review sheet")
    parser.add_argument("--overrides", type=Path,
                        help="Optional CSV: lot_id, package, voltage, tolerance, count, "
                             "preferred, note")
    parser.add_argument("--preview", type=Path, required=True,
                        help="Private CSV listing every change")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--url", default="http://localhost:8080")
    args = parser.parse_args()

    changes = plan_changes(
        read_csv(args.sheet), read_csv(args.overrides) if args.overrides else [],
        *load_state(args.database), date.today().isoformat())
    with args.preview.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(changes)
    print(f"{len(changes)} field changes -> {args.preview}")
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
