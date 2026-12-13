"""Use the same report rows for downloadable CSV and PDF documents."""
import csv
from io import BytesIO, StringIO
from xml.sax.saxutils import escape

from fastapi import Response
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from analysis.model import LB_PER_KG

FONT = "PumpkinSans"
pdfmetrics.registerFont(TTFont(FONT, "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
FEATURE_LABELS = {
    "intercept": "Базовый вес",
    "year_decades": "Поправка на сезон",
    "mother_weight_delta": "Вес материнского плода",
    "mother_known": "Вес материнского плода известен",
    "father_weight_delta": "Вес плода-опылителя",
    "father_known": "Вес плода-опылителя известен",
    "grower_skill": "История выращивателя",
}


def kg_lb(kg, lbs=None):
    weight = float(kg)
    return f"{weight:.1f} кг / {float(lbs) if lbs is not None else weight * LB_PER_KG:.1f} фунт."


def pct(value):
    return f"{value * 100:.2f}%" if value is not None else "Нет данных"


def prediction_rows(result):
    pair = result["pair_history"]
    low, high = result["prediction_interval_90_kg"]
    interval = pair["observed_interval_95"]
    observed_interval = " – ".join(map(pct, interval)) if interval else "Нет наблюдений"
    grower = result["grower_history"]
    rows = [
        ("Показатель", "Значение"),
        ("Материнский плод", result["mother"]["name"]),
        ("Плод-опылитель", result["father"]["name"]),
        ("Сезон", result["year"]),
        ("Порог", kg_lb(result["threshold_kg"])),
        ("Оценка вероятности по модели", pct(result["probability_above_threshold"])),
        ("Калибровка порога", result["calibration_years"] or "Для этого порога отсутствует"),
        ("Прогноз веса", kg_lb(result["predicted_weight_kg"])),
        ("90% прогнозный интервал веса", f"{kg_lb(low)} – {kg_lb(high)}"),
        ("История пары", f'{pair["above"]} выше порога из {pair["n"]} связанных потомков'),
        ("Наблюдаемая доля пары", pct(pair["observed_probability"])),
        ("95% доверительный интервал доли", observed_interval),
        ("Обучающая выборка модели", f'{result["training_n"]} записей, {result["model_train_years"]}'),
        ("Выращиватель", f'{grower["name"]} ({grower["n"]} замеров)' if grower else "Без поправки"),
    ]
    for role, label in (("mother", "Материнский плод"), ("father", "Плод-опылитель")):
        parent = result[role]
        rows.append((f"{label} · вес", kg_lb(parent["weight_kg"], parent["weight_lbs"])))
        rows.append((f"{label} · OTT", f'{parent["ott"]} дюйм.' if parent["ott"] else "Нет данных"))
        rows.append((f"{label} · отклонение от таблицы", f'{parent["pct_chart"]} %' if parent["pct_chart"] is not None else "Нет данных"))
        rows.extend((f"{label} · источник", source["url"]) for source in parent["sources"] if source["url"])
    rows.append(("Данные OTT", "Показаны для справки. Текущая модель использует вес родителей, сезон и историю выращивателя."))
    rows.extend((label, kg_lb(result["contributions_lbs"][feature] / LB_PER_KG))
                for feature, label in FEATURE_LABELS.items())
    rows.extend((f'Потомок · {item["name"]}', kg_lb(item["weight_kg"], item["weight_lbs"]))
                for item in pair["examples"])
    return rows


def tree_rows(result):
    ids = {node["id"]: node["name"] for node in result["nodes"]}
    return [("Поколение", "Тыква", "Вес", "Мать", "Отец", "OTT, дюйм.")] + [
        (node["generation"], node["name"], kg_lb(node["weight_kg"], node["weight_lbs"]),
         ids.get(node["mother_id"]) or node["mother_label"] or "—",
         ids.get(node["father_id"]) or node["father_label"] or "—",
         node["ott"] or "—")
        for node in result["nodes"]
    ]


def spreadsheet_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def download(rows, format, filename, title):
    if format == "csv":
        stream = StringIO()
        csv.writer(stream).writerows([spreadsheet_cell(value) for value in row] for row in rows)
        content = stream.getvalue().encode("utf-8-sig")
        media = "text/csv"
    else:
        stream = BytesIO()
        wide = len(rows[0]) > 2
        document = SimpleDocTemplate(stream, pagesize=landscape(A4) if wide else A4,
                                     title=title, leftMargin=36, rightMargin=36,
                                     topMargin=36, bottomMargin=36)
        heading = ParagraphStyle("Heading", fontName=FONT, fontSize=19, leading=24,
                                 textColor=colors.HexColor("#183425"))
        cell = ParagraphStyle("Cell", fontName=FONT, fontSize=9, leading=13)
        header = ParagraphStyle("Header", parent=cell, textColor=colors.white)
        proportions = [0.09, 0.21, 0.19, 0.20, 0.20, 0.11] if wide else [0.37, 0.63]
        table = Table([[Paragraph(escape(str(value)), header if index == 0 else cell)
                        for value in row] for index, row in enumerate(rows)],
                      colWidths=[document.width * width for width in proportions], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#264d38")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#eff4ee")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        document.build([Paragraph(title, heading), Spacer(1, 14), table])
        content = stream.getvalue()
        media = "application/pdf"
    return Response(content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{filename}.{format}"'})
