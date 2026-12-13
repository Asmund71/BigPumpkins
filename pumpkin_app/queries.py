"""Queries shared by the API and report exports."""
import math
import re
from uuid import UUID

from fastapi import HTTPException

from analysis.model import FEATURES, LB_PER_KG
from analysis.predict import forecast_from_weights

PUMPKIN = """p.id, p.name, p.year, p.weight_lbs, p.weight_kg, p.ott, p.pct_chart,
             p.color, p.sources, g.name AS grower, g.country"""
JOIN_GROWER = "LEFT JOIN growers g ON g.id = p.grower_id"


def search(cur, query, limit):
    term = " ".join(query.casefold().split())
    weight = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(кг|kg|lb|lbs|фунт(?:ов|а)?)?", term)
    if weight:
        amount = float(weight[1].replace(",", "."))
        unit = weight[2]
        if amount <= 0 or amount > 10000:
            return []
        return cur.execute(f"""
            SELECT {PUMPKIN} FROM pumpkins p {JOIN_GROWER}
            WHERE (%s AND p.weight_kg BETWEEN %s - 0.5 AND %s + 0.5)
               OR (%s AND p.weight_lbs BETWEEN %s - 0.5 AND %s + 0.5)
            ORDER BY LEAST(CASE WHEN %s THEN abs(p.weight_kg - %s) END,
                           CASE WHEN %s THEN abs(p.weight_lbs - %s) END),
                     p.year DESC, p.id
            LIMIT %s
            """, (unit in {None, "кг", "kg"}, amount, amount,
                  unit not in {"кг", "kg"}, amount, amount,
                  unit in {None, "кг", "kg"}, amount, unit not in {"кг", "kg"}, amount, limit)).fetchall()
    literal = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return cur.execute(f"""
        SELECT {PUMPKIN} FROM pumpkins p {JOIN_GROWER}
        WHERE p.search_text LIKE %s
        ORDER BY (lower(p.name) = %s) DESC, (p.search_text LIKE %s) DESC,
                 p.weight_lbs DESC, p.year DESC, p.id LIMIT %s
        """, (f"%{literal}%", term, f"{literal}%", limit)).fetchall()


def get_pumpkin(cur, pumpkin_id):
    item = cur.execute(f"SELECT {PUMPKIN} FROM pumpkins p {JOIN_GROWER} WHERE p.id = %s",
                       (pumpkin_id,)).fetchone()
    if item is None:
        raise HTTPException(404, "Тыква не найдена")
    return item


def wilson(successes, n):
    if not n:
        return None
    z = 1.959963984540054
    proportion = successes / n
    denominator = 1 + z * z / n
    center = (proportion + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / n + z * z / (4 * n * n)) / denominator
    return [max(0, center - margin), min(1, center + margin)]


def forecast_year(cur, latest):
    return max(latest, cur.execute("SELECT max(year) AS year FROM pumpkins").fetchone()["year"] or latest) + 1


def predict_pair(cur, model, mother_id, father_id, threshold_kg, grower_id: UUID | None):
    mother = get_pumpkin(cur, mother_id)
    father = mother if father_id == mother_id else get_pumpkin(cur, father_id)
    year = forecast_year(cur, int(model["train_years"].split("-")[-1]))
    grower = None
    if grower_id is not None:
        grower = cur.execute("""
            SELECT g.name, g.country, count(p.id) AS n, avg(p.weight_lbs) AS mean_lbs
            FROM growers g LEFT JOIN pumpkins p ON p.grower_id = g.id AND p.year < %s
            WHERE g.id = %s GROUP BY g.id
            """, (year, grower_id)).fetchone()
        if grower is None:
            raise HTTPException(404, "Выращиватель не найден")
    forecast = forecast_from_weights(
        model, float(mother["weight_lbs"]), float(father["weight_lbs"]), year, threshold_kg,
        float(grower["mean_lbs"]) if grower and grower["mean_lbs"] is not None else None,
        grower["n"] if grower else 0,
    )
    arguments = (mother_id, father_id)
    history = cur.execute("""
        SELECT count(*) AS n, count(*) FILTER (WHERE p.weight_lbs > %s) AS above,
               avg(p.weight_kg) AS mean_kg, max(p.weight_kg) AS max_kg
        FROM pedigree d JOIN pumpkins p ON p.id = d.child_id
        WHERE d.mother_id = %s AND d.father_id = %s
        """, (threshold_kg * LB_PER_KG, *arguments)).fetchone()
    examples = cur.execute(f"""
        SELECT {PUMPKIN} FROM pedigree d JOIN pumpkins p ON p.id = d.child_id {JOIN_GROWER}
        WHERE d.mother_id = %s AND d.father_id = %s
        ORDER BY p.weight_lbs DESC, p.id LIMIT 30
        """, arguments).fetchall()
    pair_n, above = history["n"], history["above"]
    forecast["prediction_interval_90_lbs"] = [round(x * LB_PER_KG, 1) for x in forecast["prediction_interval_90_kg"]]
    forecast["predicted_weight_lbs"] = round(forecast["predicted_weight_kg"] * LB_PER_KG, 1)
    forecast["threshold_lbs"] = round(threshold_kg * LB_PER_KG, 1)
    forecast["model_train_years"] = model["train_years"]
    return {
        **forecast, "mother": mother, "father": father, "grower_history": grower,
        "pair_history": {
            **history, "observed_probability": above / pair_n if pair_n else None,
            "observed_interval_95": wilson(above, pair_n), "examples": examples,
        },
    }


def recommend(cur, model, pumpkin_id, threshold_kg, limit, role):
    selected = get_pumpkin(cur, pumpkin_id)
    year = forecast_year(cur, int(model["train_years"].split("-")[-1]))
    partner = "father" if role == "mother" else "mother"
    # For this linear model and fixed first parent, the score is monotonic in partner weight.
    direction = "DESC" if model["coefficients"][f"{partner}_weight_delta"] >= 0 else "ASC"
    candidates = cur.execute(f"""
        WITH history AS (
            SELECT d.{partner}_id AS partner_id, count(*) AS n,
                   avg(child.weight_kg) AS mean_kg, max(child.weight_kg) AS max_kg
            FROM pedigree d JOIN pumpkins child ON child.id = d.child_id
            WHERE d.{role}_id = %s AND d.{partner}_id IS NOT NULL GROUP BY d.{partner}_id
        )
        SELECT {PUMPKIN}, coalesce(h.n, 0) AS n, h.mean_kg, h.max_kg
        FROM pumpkins p {JOIN_GROWER} LEFT JOIN history h ON h.partner_id = p.id
        WHERE p.id <> %s AND p.year < %s
        ORDER BY p.weight_lbs {direction}, coalesce(h.n, 0) DESC, p.id LIMIT %s
        """, (pumpkin_id, pumpkin_id, year, limit)).fetchall()
    selected_weight = float(selected["weight_lbs"])
    for candidate in candidates:
        partner_weight = float(candidate["weight_lbs"])
        mother, father = (selected_weight, partner_weight) if role == "mother" else (partner_weight, selected_weight)
        forecast = forecast_from_weights(model, mother, father, year, threshold_kg)
        candidate["probability_above_threshold"] = forecast["probability_above_threshold"]
    return {"selected": selected, "role": role, "threshold_kg": threshold_kg,
            "year": year, "candidates": candidates}


def tree(cur, root_id, depth):
    get_pumpkin(cur, root_id)
    nodes = cur.execute(f"""
        WITH RECURSIVE tree(id, depth) AS (
            SELECT %s::uuid, 0
            UNION
            SELECT parent.id, t.depth + 1 FROM tree t JOIN pedigree d ON d.child_id = t.id
            CROSS JOIN LATERAL (VALUES (d.mother_id), (d.father_id)) AS parent(id)
            WHERE t.depth < %s AND parent.id IS NOT NULL
        ), levels AS (SELECT id, min(depth) AS generation FROM tree GROUP BY id)
        SELECT {PUMPKIN}, l.generation, d.mother_id, d.father_id, d.mother_label, d.father_label
        FROM levels l JOIN pumpkins p ON p.id = l.id {JOIN_GROWER}
        LEFT JOIN pedigree d ON d.child_id = p.id ORDER BY l.generation, p.id
        """, (root_id, depth)).fetchall()
    ids = {node["id"] for node in nodes}
    edges = [{"child_id": node["id"], "parent_id": node[f"{role}_id"], "role": role}
             for node in nodes if node["generation"] < depth for role in ("mother", "father")
             if node[f"{role}_id"] in ids]
    return {"root_id": root_id, "depth": depth, "nodes": nodes, "edges": edges}


def rankings(cur, kind, minimum, limit):
    if kind == "seeds":
        rows = cur.execute("""
            SELECT parent.id, parent.name, count(*) AS n,
                   avg(p.weight_kg) AS mean_kg, max(p.weight_kg) AS max_kg
            FROM progeny a JOIN pumpkins parent ON parent.id = a.seed_id
            JOIN pumpkins p ON p.id = a.child_id GROUP BY parent.id HAVING count(*) >= %s
            ORDER BY mean_kg DESC, n DESC, parent.id LIMIT %s
            """, (minimum, limit))
    else:
        rows = cur.execute("""
            SELECT m.id AS mother_id, m.name AS mother, f.id AS father_id, f.name AS father,
                   count(*) AS n, avg(p.weight_kg) AS mean_kg, max(p.weight_kg) AS max_kg
            FROM pedigree d JOIN pumpkins m ON m.id = d.mother_id JOIN pumpkins f ON f.id = d.father_id
            JOIN pumpkins p ON p.id = d.child_id GROUP BY m.id, f.id HAVING count(*) >= %s
            ORDER BY mean_kg DESC, n DESC, m.id, f.id LIMIT %s
            """, (minimum, limit))
    return rows.fetchall()
