import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from pumpkin_app import queries
from pumpkin_app.import_data import cluster_rows, import_files
from scrapers.names import parse_pumpkin_name

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "pedigree.csv"
MODEL = json.loads((ROOT / "reports" / "calibrated_model.json").read_text(encoding="utf-8"))


@unittest.skipUnless(os.environ.get("TEST_DATABASE"), "Set TEST_DATABASE to run PostgreSQL integration checks")
class TestImportAndQueries(unittest.TestCase):
    def test_import_lineage_forecast_and_scale(self):
        schema = sql.Identifier(f"test_{uuid4().hex}")
        with psycopg.connect(os.environ["TEST_DATABASE"]) as connection:
            with connection.transaction(force_rollback=True):
                connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
                connection.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(schema))
                result = import_files(connection, [FIXTURE])
                self.assertEqual(result["pumpkins"], 15)
                self.assertEqual(result, import_files(connection, [FIXTURE]))

                with connection.cursor(row_factory=dict_row) as cur:
                    mother = queries.search(cur, "1700 lb", 10)[0]
                    father = queries.search(cur, "816.5 кг", 10)[0]
                    self.assertEqual(mother["name"], "1700 Maple 2024")
                    self.assertEqual(father["name"], "1800 Plum 2024")
                    self.assertEqual(queries.search(cur, "' OR 1=1 --", 10), [])

                    prediction = queries.predict_pair(cur, MODEL, mother["id"], father["id"], 1000, None)
                    history = prediction["pair_history"]
                    self.assertEqual((history["n"], history["above"]), (3, 1))
                    self.assertLess(history["observed_interval_95"][0], 1 / 3)
                    self.assertGreater(history["observed_interval_95"][1], 1 / 3)
                    self.assertTrue(prediction["calibration_applied"])
                    swapped = queries.predict_pair(cur, MODEL, father["id"], mother["id"], 800, None)
                    self.assertEqual(swapped["pair_history"]["n"], 0)
                    self.assertIsNone(swapped["pair_history"]["observed_interval_95"])
                    self.assertFalse(swapped["calibration_applied"])

                    root = queries.search(cur, "2400 Apple 2025", 2)[0]
                    graph = queries.tree(cur, root["id"], 5)
                    self.assertEqual(max(item["generation"] for item in graph["nodes"]), 5)
                    ranked = queries.rankings(cur, "lines", 3, 10)
                    self.assertEqual(ranked[0]["mother_id"], mother["id"])
                    candidates = queries.recommend(cur, MODEL, mother["id"], 1000, 15, "mother")["candidates"]
                    self.assertEqual(next(row["n"] for row in candidates if row["id"] == father["id"]), 3)

                    # Check query performance after adding a synthetic season in the isolated schema.
                    cur.execute("""
                        INSERT INTO pumpkins (id, name, year, weight_lbs, weight_kg, sources, search_text)
                        SELECT md5('scale-' || n)::uuid, 'Scale ' || n, 2025, 800, 362.9, '[]', 'scale ' || n
                        FROM generate_series(1, 50050) AS g(n)
                        """)
                    cur.execute("""
                        INSERT INTO pedigree (child_id, mother_id, father_id)
                        SELECT id, %s, %s FROM pumpkins WHERE search_text LIKE 'scale %%'
                        """, (mother["id"], father["id"]))
                    cur.execute("ANALYZE pumpkins")
                    cur.execute("ANALYZE pedigree")
                    self.assertEqual(cur.execute("SELECT count(*) AS n FROM pumpkins").fetchone()["n"], 50065)
                    start = perf_counter()
                    loaded = queries.predict_pair(cur, MODEL, mother["id"], father["id"], 1000, None)
                    elapsed = perf_counter() - start
                    self.assertEqual(loaded["pair_history"]["n"], 50053)
                    self.assertLess(elapsed, 2)
                    print(f"50,065 pumpkins, 50,053 matching descendants; prediction: {elapsed:.3f}s")

    def test_new_season_and_invalid_weight(self):
        schema = sql.Identifier(f"test_{uuid4().hex}")
        with tempfile.TemporaryDirectory() as folder, psycopg.connect(os.environ["TEST_DATABASE"]) as connection:
            next_season = Path(folder) / "season.csv"
            with FIXTURE.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                row = next(reader)
                with next_season.open("w", encoding="utf-8", newline="") as output:
                    writer = csv.DictWriter(output, fieldnames=reader.fieldnames)
                    writer.writeheader()
                    writer.writerow({**row, "name": "1000 Test 2026", "year": 2026, "weight_lbs": 1000})
                    writer.writerow({**row, "name": "Invalid", "year": 2026, "weight_lbs": -10})
            with connection.transaction(force_rollback=True):
                connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
                connection.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(schema))
                import_files(connection, [FIXTURE])
                result = import_files(connection, [next_season])
                self.assertEqual((result["pumpkins"], result["rejected"]), (16, 1))


class TestFixtureNames(unittest.TestCase):
    def test_cross_source_joint_grower_requires_corroboration(self):
        primary = {
            "source": "bigpumpkins_gpc", "name": "2819.3 Paton 2025", "year": "2025",
            "weight_lbs": "2819.3", "country": "United Kingdom", "grower": "Paton, Ian & Stuart",
            "city": "Lymington", "weighoff_site": "Wargrave", "mother": "2641.1 Paton 2024",
            "father": "2144 Barron 2022",
        }
        secondary = {**primary, "source": "pumpkinfanatic", "grower": "Ian Paton"}
        self.assertEqual(cluster_rows({"a": primary, "b": secondary}), [("a", "b")])
        without_title = {**primary, "name": "", "mother": primary["mother"] + " DMG"}
        self.assertEqual(cluster_rows({"a": without_title, "b": secondary}), [("a", "b")])
        secondary["mother"] = ""
        self.assertEqual(cluster_rows({"a": primary, "b": secondary}), [("a", None), ("b", None)])

    def test_labeled_fixture_names(self):
        with FIXTURE.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                with self.subTest(name=row["name"]):
                    pumpkin = parse_pumpkin_name(row["name"])
                    self.assertEqual(pumpkin.kind, "pumpkin")
                    self.assertEqual(pumpkin.weight_lbs, int(row["weight_lbs"]))
                    self.assertEqual(pumpkin.grower, row["grower"].split(",")[0])
                    self.assertEqual(pumpkin.year, int(row["year"]))
