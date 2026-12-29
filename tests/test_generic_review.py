import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tools.generic_review import read_order, review_rows


SCHEMA = """
create table storelocations (id integer, name text, parent_id integer);
create table footprints (id integer, name text);
create table parts (id integer, name text, manufacturer_product_number text,
                    description text, id_footprint integer);
create table part_lots (id integer, id_part integer, id_store_location integer);
insert into storelocations values (1,'BOX-01',null), (2,'B1',1), (3,'B2',1), (4,'B10',1);
insert into footprints values (1,'0805');
insert into parts values
  (1,'10K ohm resistor (generic)','','',null),
  (2,'10M ohm resistor (generic)','','',null),
  (3,'100nF 0603 capacitor (generic)',null,null,null),
  (4,'RES10K','RES-A','10k&Omega; &plusmn;1% Chip Resistor 0805',1),
  (5,'CAP100N','CAP-A','100nF &plusmn;10% 50V Ceramic Capacitor',1);
insert into part_lots values (11,1,2), (12,2,3), (13,3,4);
"""

ORDER = """Value,Package,Designator
10k,R_0805_2012Metric,Board:R1
10M 0.1%,R_0805_2012Metric,Board:R2
100nF,C_0805_2012Metric,Board:C1
10k,SOT-23,Board:Q1
"""


class GenericReviewTests(unittest.TestCase):
    def test_flags_order_bins_and_lists_candidates(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder, "app.db")
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript(SCHEMA)
            order = Path(folder, "order.csv")
            order.write_text(ORDER, encoding="utf-8")
            rows = {r["part_id"]: r for r in review_rows(database, read_order(order))}

        self.assertEqual("ORDER", rows[1]["priority"])
        self.assertEqual("BOX-01>B1", rows[1]["location"])
        self.assertEqual("RES-A (0805, ±1%)", rows[1]["purchased_candidates"])
        # Precision order line, and 10M must not match 10k.
        self.assertEqual("later", rows[2]["priority"])
        self.assertEqual("", rows[2]["purchased_candidates"])
        # A 0603 bin neither covers an 0805 line nor matches an 0805 part.
        self.assertEqual("later", rows[3]["priority"])
        self.assertEqual("", rows[3]["purchased_candidates"])


if __name__ == "__main__":
    unittest.main()
