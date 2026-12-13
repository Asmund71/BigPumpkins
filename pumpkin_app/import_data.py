"""Import one or more scraper CSVs and rebuild resolved pedigree links atomically."""
import argparse
import csv
import json
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import psycopg
from psycopg.types.json import Jsonb

from analysis.data import decimal, resolve_parents
from scrapers.names import parse_pumpkin_name

SCHEMA = Path(__file__).with_name("schema.sql")
REQUIRED_FIELDS = {"source", "name", "year", "weight_lbs", "grower", "mother", "father"}


def normalize(value):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def name_tokens(value):
    return " ".join(sorted(normalize(value).split()))


def numeric(value):
    result = decimal(value)
    return result if result is not None and result.is_finite() else None


def valid_rows(paths):
    rows = {}
    rejected = 0
    for path in paths:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not REQUIRED_FIELDS.issubset(reader.fieldnames or []):
                raise ValueError(f"{path}: missing required CSV columns: {sorted(REQUIRED_FIELDS - set(reader.fieldnames or []))}")
            for record in reader:
                row = {key: (value or "").strip() for key, value in record.items() if key is not None}
                weight = numeric(row["weight_lbs"])
                kg = numeric(row.get("weight_kg", ""))
                if (not row["source"] or not row["year"].isdigit() or len(row["year"]) != 4
                        or not 1900 <= int(row["year"]) <= 2199 or weight is None or weight <= 0
                        or (kg is not None and kg <= 0)):
                    rejected += 1
                    continue
                row["weight_lbs"] = format(weight.normalize(), "f")
                key = source_key(row)
                rows[key] = row
    return rows, rejected


def source_key(row):
    if row["source"] == "pumpkinfanatic" and row.get("source_url"):
        identity = [row["source"], row["source_url"]]
    else:
        identity = [row["source"], row["year"], row["weight_lbs"], name_tokens(row["grower"]),
                    normalize(row.get("country", "")), normalize(row.get("weighoff_site", ""))]
        if not row["grower"]:
            identity.append(normalize(row["name"]))
    return json.dumps(identity, ensure_ascii=False, separators=(",", ":"))


def cross_source_key(row):
    country = normalize(row.get("country", ""))
    if not (row["grower"] and country):
        return None
    return row["year"], row["weight_lbs"], country


def parent_signature(row, role):
    name = parse_pumpkin_name(row[role], reference_year=int(row["year"]))
    return name.kind, name.weight_lbs, normalize(name.grower or ""), name.year


def corroborates(primary, secondary):
    a = set(name_tokens(primary["grower"]).split())
    b = set(name_tokens(secondary["grower"]).split())
    primary_surname = normalize(parse_pumpkin_name(primary["name"]).grower or "")
    secondary_surname = normalize(parse_pumpkin_name(secondary["name"]).grower or "")
    if not secondary_surname or (primary_surname and primary_surname != secondary_surname):
        return False
    if not primary_surname and not set(secondary_surname.split()).issubset(a & b):
        return False
    if a == b:
        return True
    return ((a < b or b < a)
            and all(primary.get(key) and normalize(primary[key]) == normalize(secondary.get(key, ""))
                    for key in ("city", "weighoff_site"))
            and all(primary[role] and secondary[role] and
                    parent_signature(primary, role) == parent_signature(secondary, role)
                    for role in ("mother", "father")))


def cluster_rows(staged):
    groups = defaultdict(list)
    for key, row in staged.items():
        match = cross_source_key(row)
        if match and row["source"] in {"bigpumpkins_gpc", "pumpkinfanatic"}:
            groups[match].append(key)
    matched = {}
    for keys in groups.values():
        primaries = [key for key in keys if staged[key]["source"] == "bigpumpkins_gpc"]
        secondaries = [key for key in keys if staged[key]["source"] == "pumpkinfanatic"]
        possible = [(primary, secondary) for primary in primaries for secondary in secondaries
                    if corroborates(staged[primary], staged[secondary])]
        counts = defaultdict(int)
        for primary, secondary in possible:
            counts[primary] += 1
            counts[secondary] += 1
        matched.update((primary, secondary) for primary, secondary in possible
                       if counts[primary] == counts[secondary] == 1)
    secondary_keys = set(matched.values())
    return [(key, matched.get(key)) for key in staged if key not in secondary_keys]


def uuid_key(value):
    return uuid5(NAMESPACE_URL, f"bigpumpkins:{value}")


def rebuild(cur):
    staged = dict(cur.execute("SELECT source_key, payload FROM imported_rows ORDER BY source_key").fetchall())
    previous = dict(cur.execute("SELECT source_key, pumpkin_id FROM source_alias").fetchall())
    clusters = cluster_rows(staged)
    used_ids = set()
    growers, pumpkins, aliases, normalized = {}, [], [], []
    for primary, secondary in sorted(clusters, key=lambda pair: staged[pair[0]]["source"] != "bigpumpkins_gpc"):
        row = dict(staged[primary])
        keys = [primary] if secondary is None else [primary, secondary]
        existing = previous.get(primary) or previous.get(secondary)
        pumpkin_id = existing or uuid_key(primary)
        if pumpkin_id in used_ids:
            pumpkin_id = uuid_key(f"split:{primary}")
        used_ids.add(pumpkin_id)
        if secondary:
            for key, value in staged[secondary].items():
                if value and not row.get(key):
                    row[key] = value
        weight_lbs = Decimal(row["weight_lbs"])
        weight_kg = numeric(row.get("weight_kg")) or weight_lbs * Decimal("0.45359237")
        name = row["name"] or f'{row["weight_lbs"]} {row["grower"] or "—"} {row["year"]}'
        country = row.get("country") or None
        grower = row["grower"]
        surname = parse_pumpkin_name(name).grower
        grower_id = uuid_key(json.dumps(["grower", name_tokens(grower), normalize(country or "")])) if grower else None
        if grower_id:
            growers[grower_id] = (grower_id, grower, surname, country)
        sources = [{"name": staged[key]["source"], "url": staged[key].get("source_url", ""),
                    "inferred_name": staged[key].get("name_inferred") == "1"} for key in keys]
        pumpkins.append((pumpkin_id, name, int(row["year"]), weight_lbs, weight_kg, grower_id,
                         numeric(row.get("ott")), numeric(row.get("pct_chart")), row.get("color"),
                         Jsonb(sources), " ".join(f"{name} {grower}".casefold().split())))
        aliases.extend((key, pumpkin_id) for key in keys)
        normalized.append({**row, "record_id": pumpkin_id, "name": name})

    links = resolve_parents(normalized)
    pedigrees = []
    for row in normalized:
        child = row["record_id"]
        pedigrees.append((child, links.get((child, "mother")), links.get((child, "father")),
                          row["mother"] or None, row["father"] or None))

    cur.executemany("""
        INSERT INTO growers VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO UPDATE
        SET name = EXCLUDED.name, surname = EXCLUDED.surname, country = EXCLUDED.country
        """, growers.values())
    cur.executemany("""
        INSERT INTO pumpkins VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, year = EXCLUDED.year,
        weight_lbs = EXCLUDED.weight_lbs, weight_kg = EXCLUDED.weight_kg,
        grower_id = EXCLUDED.grower_id, ott = EXCLUDED.ott, pct_chart = EXCLUDED.pct_chart,
        color = EXCLUDED.color, sources = EXCLUDED.sources, search_text = EXCLUDED.search_text
        """, pumpkins)
    cur.execute("DELETE FROM pedigree")
    cur.executemany("INSERT INTO pedigree VALUES (%s, %s, %s, %s, %s)", pedigrees)
    cur.executemany("""
        INSERT INTO source_alias VALUES (%s, %s) ON CONFLICT (source_key)
        DO UPDATE SET pumpkin_id = EXCLUDED.pumpkin_id
        """, aliases)
    cur.execute("DELETE FROM pumpkins WHERE NOT EXISTS (SELECT 1 FROM source_alias a WHERE a.pumpkin_id = pumpkins.id)")
    return {"pumpkins": len(pumpkins), "source_rows": len(staged),
            "linked_crosses": sum(bool(mother and father) for _, mother, father, *_ in pedigrees)}


def import_files(connection, paths):
    rows, rejected = valid_rows(paths)
    if not rows:
        raise ValueError("The supplied CSV files have no valid rows")
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(708202412)")
        cur.execute(SCHEMA.read_text(encoding="utf-8"))
        cur.executemany("""
            INSERT INTO imported_rows VALUES (%s, %s)
            ON CONFLICT (source_key) DO UPDATE SET payload = EXCLUDED.payload
            """, [(key, Jsonb(row)) for key, row in rows.items()])
        return {**rebuild(cur), "input_keys": len(rows), "rejected": rejected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="+", type=Path)
    args = parser.parse_args()
    with psycopg.connect("") as connection:
        result = import_files(connection, args.csv)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
