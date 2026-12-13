"""Local web dashboard and authenticated BigPumpkins API."""
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from . import exports, queries

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
MODEL = ROOT.parent / "reports" / "calibrated_model.json"
Threshold = Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False)]
QueryThreshold = Annotated[float, Query(gt=0, le=10000, allow_inf_nan=False)]
ReportFormat = Literal["csv", "pdf"]
BasicAuth = HTTPBasic()


class PredictionRequest(BaseModel):
    mother_id: UUID
    father_id: UUID
    threshold_kg: Threshold = 1000
    grower_id: UUID | None = None


@asynccontextmanager
async def lifespan(app):
    app.state.model = json.loads(MODEL.read_text(encoding="utf-8"))
    app.state.user = os.environ.get("APP_USER", "pumpkin").encode("utf-8")
    app.state.password = os.environ["APP_PASSWORD"].encode("utf-8")
    if not app.state.password:
        raise ValueError("APP_PASSWORD must be set")
    pool = ConnectionPool("", min_size=1, max_size=8, open=False, kwargs={"row_factory": dict_row})
    pool.open(wait=True)
    app.state.pool = pool
    try:
        yield
    finally:
        pool.close()


app = FastAPI(title="BigPumpkins", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


def authenticate(request: Request, credentials: Annotated[HTTPBasicCredentials, Depends(BasicAuth)]):
    state = request.app.state
    correct_user = secrets.compare_digest(credentials.username.encode("utf-8"), state.user)
    correct_password = secrets.compare_digest(credentials.password.encode("utf-8"), state.password)
    if not (correct_user and correct_password):
        raise HTTPException(401, "Неверное имя пользователя или пароль",
                            headers={"WWW-Authenticate": "Basic"})


def database(request: Request):
    with request.app.state.pool.connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield cur


Cursor = Annotated[object, Depends(database)]
api = APIRouter(dependencies=[Depends(authenticate)])


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB / "index.html")


@app.get("/health", include_in_schema=False)
def health(cur: Cursor):
    cur.execute("SELECT id FROM pumpkins LIMIT 1")
    if not cur.fetchone():
        raise HTTPException(503, "Данные не загружены")
    return {"status": "ok"}


@api.get("/stats")
def stats(cur: Cursor):
    pumpkin_stats = cur.execute(
        "SELECT count(*) AS pumpkins, min(year) AS first_year, max(year) AS last_year FROM pumpkins"
    ).fetchone()
    crosses = cur.execute("SELECT count(*) AS linked_crosses FROM pedigree WHERE mother_id IS NOT NULL AND father_id IS NOT NULL").fetchone()
    return {**pumpkin_stats, **crosses}


@api.get("/search")
def search(cur: Cursor, q: Annotated[str, Query(min_length=1, max_length=100)],
           limit: Annotated[int, Query(ge=1, le=30)] = 10):
    return queries.search(cur, q, limit) if q.strip() else []


@api.get("/growers")
def growers(cur: Cursor, q: Annotated[str, Query(min_length=2, max_length=100)]):
    return cur.execute("""
        SELECT id, name, country FROM growers WHERE strpos(lower(name), %s) > 0
        ORDER BY name, id LIMIT 10
        """, (q.strip().lower(),)).fetchall() if q.strip() else []


@api.post("/predict")
def predict(body: PredictionRequest, request: Request, cur: Cursor):
    return queries.predict_pair(cur, request.app.state.model, **body.model_dump())


@api.get("/recommend/{pumpkin_id}")
def recommend(pumpkin_id: UUID, request: Request, cur: Cursor, threshold_kg: QueryThreshold = 1000,
              limit: Annotated[int, Query(ge=1, le=50)] = 10,
              role: Literal["mother", "father"] = "mother"):
    return queries.recommend(cur, request.app.state.model, pumpkin_id, threshold_kg, limit, role)


@api.get("/tree/{pumpkin_id}")
def tree(pumpkin_id: UUID, cur: Cursor, depth: Annotated[int, Query(ge=1, le=7)] = 5):
    return queries.tree(cur, pumpkin_id, depth)


@api.get("/rankings")
def rankings(cur: Cursor, kind: Literal["seeds", "lines"] = "seeds",
             minimum: Annotated[int, Query(ge=1, le=1000)] = 3,
             limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return queries.rankings(cur, kind, minimum, limit)


@api.post("/export/predict/{format}")
def export_prediction(format: ReportFormat, body: PredictionRequest, request: Request, cur: Cursor):
    result = queries.predict_pair(cur, request.app.state.model, **body.model_dump())
    return exports.download(exports.prediction_rows(result), format, "pumpkin-forecast", "Прогноз скрещивания")


@api.get("/export/tree/{pumpkin_id}/{format}")
def export_tree(pumpkin_id: UUID, format: ReportFormat, cur: Cursor,
                depth: Annotated[int, Query(ge=1, le=7)] = 5):
    return exports.download(exports.tree_rows(queries.tree(cur, pumpkin_id, depth)), format,
                            "pumpkin-pedigree", "Родословная тыквы")


app.include_router(api)
