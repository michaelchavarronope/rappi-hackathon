"""FastAPI — Rappi AI-Powered Dashboard (disponibilidad de tiendas visibles)."""
import logging
import os
from datetime import date
from typing import Literal

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from . import queries as q  # noqa: E402

log = logging.getLogger("api")
app = FastAPI(title="Rappi AI-Powered Dashboard API", version="1.0.0")

origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=os.getenv("CORS_ORIGIN_REGEX") or None,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

StateQ = Literal["all", "online", "degraded"]


def _run(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except HTTPException:
        raise
    except Exception:
        log.exception("query failed")
        raise HTTPException(500, "Error consultando la base de datos")


@app.get("/", include_in_schema=False)
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/docs")


@app.get("/api/health")
def health():
    try:
        b = q.data_bounds()
        return {"status": "ok", "database": "ok", "samples": b["samples"],
                "files_imported": b["files_ok"], "range": [b["min_date"], b["max_date"]]}
    except Exception as e:  # noqa: BLE001
        log.warning("health db error: %s", e)
        return {"status": "degraded", "database": "unavailable"}


@app.get("/api/meta")
def meta():
    return _run(q.data_bounds)


@app.get("/api/dashboard/summary")
def summary(start_date: date | None = None, end_date: date | None = None, state: StateQ = "all"):
    return _run(lambda: {**q.summary(start_date, end_date, state),
                         "state_distribution": q.state_distribution(start_date, end_date)})


@app.get("/api/dashboard/trends")
def trends(start_date: date | None = None, end_date: date | None = None,
           granularity: Literal["hour", "day"] = "hour", state: StateQ = "all"):
    return _run(lambda: {"granularity": granularity,
                         "series": q.trends(start_date, end_date, granularity, state),
                         "hour_of_day": q.hourly_profile(start_date, end_date)})


@app.get("/api/dashboard/top-stores")
def top_stores(start_date: date | None = None, end_date: date | None = None,
               by: Literal["hour", "day"] = "day",
               order: Literal["incidents", "downtime", "stores_lost"] = "stores_lost",
               limit: int = Query(10, ge=1, le=100)):
    return _run(lambda: {
        "store_level_available": False,
        "note": ("Los CSV fuente solo contienen la métrica agregada synthetic_monitoring_visible_stores "
                 "(sin identificador de tienda). Se muestra el ranking de períodos con más interrupciones."),
        "items": q.top_periods(start_date, end_date, by, order, limit),
    })


@app.get("/api/dashboard/events")
def events(start_date: date | None = None, end_date: date | None = None,
           cause: Literal["drop", "window_end", "all"] = "drop", recovered: bool | None = None,
           min_drop_pct: float = Query(0, ge=0, le=100),
           sort: Literal["recent", "drop", "duration"] = "recent",
           page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    return _run(q.events, start_date, end_date, cause, recovered, min_drop_pct, sort, page, page_size)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=30)


def _anthropic_enabled() -> bool:
    k = os.getenv("ANTHROPIC_API_KEY", "").strip()
    return bool(k) and not k.endswith("...")


@app.post("/api/chat")
def chat(req: ChatRequest):
    """Motor: Claude si hay ANTHROPIC_API_KEY; LLM compatible OpenAI si hay LLM_API_KEY;
    si no (o si el LLM falla), el analista semántico local. Todos usan las mismas herramientas."""
    from . import llm_openai
    from .agent import run_agent
    from .local_agent import run_local_agent

    msgs = [m.model_dump() for m in req.messages]
    try:
        if _anthropic_enabled():
            try:
                return {**run_agent(msgs), "engine": "claude"}
            except Exception:
                log.exception("Claude falló; usando analista local")
        elif llm_openai.enabled():
            try:
                return llm_openai.run_openai_agent(msgs)
            except Exception:
                log.exception("LLM falló; usando analista local")
        return run_local_agent(msgs)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        log.exception("chat failed")
        raise HTTPException(502, "El asistente no pudo responder en este momento. Intenta de nuevo.")
