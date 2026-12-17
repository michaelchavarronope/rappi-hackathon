"""Agente de IA (Claude + tool use) para consultar la disponibilidad de tiendas Rappi.

Las herramientas solo llaman a funciones de `queries.py` (sin SQL arbitrario).
Función pública: `run_agent(messages) -> {"answer", "tool_calls", "filters"}`.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import queries

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_ITERATIONS = 6
TOTAL_TIMEOUT_S = 60.0
MAX_POINTS = 300
MAX_TOKENS = 4096

DateStr = Field(description="Fecha local de Colombia en formato YYYY-MM-DD (inclusiva)", pattern=r"^\d{4}-\d{2}-\d{2}$")
OptDateStr = Field(default=None, description="Fecha YYYY-MM-DD; si se omite se usa el límite del rango de datos",
                   pattern=r"^\d{4}-\d{2}-\d{2}$")
State = Literal["all", "online", "degraded"]


# ---------------------------------------------------------------- modelos de argumentos
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RangeArgs(_Args):
    start_date: str | None = OptDateStr
    end_date: str | None = OptDateStr


class AvailabilityArgs(RangeArgs):
    state: State = "all"


class StoresArgs(RangeArgs):
    state: State = "all"


class DowntimeArgs(RangeArgs):
    rank_by: Literal["day", "hour"] = "day"
    order: Literal["incidents", "downtime", "stores_lost"] = "incidents"
    top: int = Field(default=10, ge=1, le=20)
    include_events: bool = False
    event_cause: Literal["drop", "window_end", "all"] = "drop"
    event_sort: Literal["recent", "drop", "duration"] = "drop"
    event_limit: int = Field(default=10, ge=1, le=20)
    min_drop_pct: float = Field(default=0, ge=0, le=100)
    recovered: bool | None = None


class TrendsArgs(RangeArgs):
    granularity: Literal["hour", "day"] = "day"
    state: State = "all"
    by_hour_of_day: bool = False


class CompareArgs(_Args):
    a_start: str = DateStr
    a_end: str = DateStr
    b_start: str = DateStr
    b_end: str = DateStr


# ---------------------------------------------------------------- utilidades
def _json_default(o: Any):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return float(o)
    return str(o)


def to_json(obj: Any) -> str:
    return json.dumps(obj, default=_json_default, ensure_ascii=False)


def _parse_date(v: str | None, field: str) -> date | None:
    if v is None:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError as exc:
        raise ValueError(f"{field}: fecha inválida '{v}' (use YYYY-MM-DD)") from exc


def _clamp(start: date | None, end: date | None, bounds: dict) -> tuple[date, date, list[str]]:
    """Recorta el rango a los datos disponibles. Lanza ValueError si no se solapa."""
    lo, hi = bounds["min_date"], bounds["max_date"]
    notes: list[str] = []
    s, e = start or lo, end or hi
    if e < lo or s > hi:
        raise ValueError(f"El rango pedido no tiene datos; los datos van de {lo} a {hi}")
    if s > e:
        raise ValueError("start_date debe ser anterior o igual a end_date")
    if s < lo:
        notes.append(f"start_date recortada a {lo} (inicio de los datos)")
        s = lo
    if e > hi:
        notes.append(f"end_date recortada a {hi} (fin de los datos)")
        e = hi
    return s, e, notes


def _cap_rows(rows: list, limit: int = MAX_POINTS) -> tuple[list, str | None]:
    if len(rows) <= limit:
        return rows, None
    return rows[:limit], f"Resultado truncado a los primeros {limit} de {len(rows)} puntos; use un rango menor o granularidad 'day'."


class _Ctx:
    """Estado de una ejecución: límites de datos y últimos filtros usados."""

    def __init__(self) -> None:
        self._bounds: dict | None = None
        self.filters: dict | None = None

    @property
    def bounds(self) -> dict:
        if self._bounds is None:
            self._bounds = queries.data_bounds()
        return self._bounds

    def resolve(self, a: RangeArgs, state: str | None = None) -> tuple[date, date, list[str]]:
        s, e, notes = _clamp(_parse_date(a.start_date, "start_date"), _parse_date(a.end_date, "end_date"), self.bounds)
        self.filters = {"start_date": s.isoformat(), "end_date": e.isoformat(), "state": state or "all"}
        return s, e, notes


def _with_notes(data: dict, notes: list[str]) -> dict:
    if notes:
        data["notes"] = notes
    return data


# ---------------------------------------------------------------- herramientas
def _t_availability(a: AvailabilityArgs, ctx: _Ctx) -> dict:
    s, e, notes = ctx.resolve(a, a.state)
    out = {"summary": queries.summary(s, e, a.state), "state_distribution": queries.state_distribution(s, e)}
    return _with_notes(out, notes)


def _t_stores(a: StoresArgs, ctx: _Ctx) -> dict:
    s, e, notes = ctx.resolve(a, a.state)
    r = queries.summary(s, e, a.state)
    keys = ["period", "state_filter", "samples", "observed_hours", "latest", "peak_visible_stores",
            "min_visible_stores", "avg_visible_stores"]
    out = {k: r.get(k) for k in keys}
    out["note"] = ("Los datos son una serie agregada de tiendas visibles; no hay identificador de tienda, "
                   "por lo que no se puede dar información por tienda individual.")
    return _with_notes(out, notes)


def _t_downtime(a: DowntimeArgs, ctx: _Ctx) -> dict:
    s, e, notes = ctx.resolve(a)
    out: dict[str, Any] = {
        "ranking": queries.top_periods(s, e, a.rank_by, a.order, a.top),
        "ranking_by": a.rank_by,
        "ranking_order": a.order,
    }
    if a.include_events:
        out["events"] = queries.events(s, e, a.event_cause, a.recovered, a.min_drop_pct, a.event_sort, 1, a.event_limit)
    return _with_notes(out, notes)


def _t_trends(a: TrendsArgs, ctx: _Ctx) -> dict:
    s, e, notes = ctx.resolve(a, a.state)
    if a.by_hour_of_day:
        rows, cap = _cap_rows(queries.hourly_profile(s, e))
        out = {"hourly_profile": rows, "note": "hour = hora del día 0-23 (America/Bogota)"}
    else:
        gran = a.granularity
        if gran == "hour" and (e - s).days + 1 > MAX_POINTS // 24:
            gran = "day"
            notes.append(f"Rango largo: granularidad cambiada de 'hour' a 'day' para limitar filas (máx ~{MAX_POINTS} puntos).")
        rows, cap = _cap_rows(queries.trends(s, e, gran, a.state))
        out = {"granularity": gran, "points": rows}
    if cap:
        notes.append(cap)
    return _with_notes(out, notes)


def _t_compare(a: CompareArgs, ctx: _Ctx) -> dict:
    pa = _clamp(_parse_date(a.a_start, "a_start"), _parse_date(a.a_end, "a_end"), ctx.bounds)
    pb = _clamp(_parse_date(a.b_start, "b_start"), _parse_date(a.b_end, "b_end"), ctx.bounds)
    out = queries.compare_periods(pa[0], pa[1], pb[0], pb[1])
    ctx.filters = {"start_date": pb[0].isoformat(), "end_date": pb[1].isoformat(), "state": "all"}
    return _with_notes(out, [f"A: {n}" for n in pa[2]] + [f"B: {n}" for n in pb[2]])


_DATE_NOTE = " Fechas YYYY-MM-DD (hora Colombia); si se omiten se usa todo el rango disponible."

TOOLS: dict[str, tuple[type[_Args], Any, str]] = {
    "get_availability": (AvailabilityArgs, _t_availability,
        "Porcentaje de disponibilidad (% de muestras en estado 'online'), número de incidentes, tiempo de caída, "
        "duración promedio/máxima y distribución de estados (online/degraded) para un rango." + _DATE_NOTE),
    "get_stores": (StoresArgs, _t_stores,
        "Nivel de tiendas visibles en Rappi en el período: valor más reciente, pico, promedio y mínimo. "
        "IMPORTANTE: no existen datos por tienda individual (no hay identificador de tienda); solo cifras agregadas." + _DATE_NOTE),
    "get_downtime": (DowntimeArgs, _t_downtime,
        "Ranking de días u horas con más interrupciones (ordenable por número de incidentes, tiempo de caída o tiendas perdidas) "
        "y, opcionalmente, el listado de eventos/incidentes individuales (include_events=true). "
        "Los cortes 'window_end' son fin de ventana de monitoreo, no incidentes." + _DATE_NOTE),
    "get_trends": (TrendsArgs, _t_trends,
        "Serie temporal por hora o por día (tiendas promedio/mín/máx, % disponibilidad, incidentes). "
        "Con by_hour_of_day=true devuelve el perfil por hora del día (0-23) agregado en el rango: "
        "úsalo para '¿en qué horarios hay más caídas?'." + _DATE_NOTE),
    "compare_periods": (CompareArgs, _t_compare,
        "Compara dos rangos de fechas (A y B): disponibilidad, tiendas promedio/pico, incidentes y tiempo de caída; "
        "devuelve delta B - A. Todas las fechas son obligatorias (YYYY-MM-DD)."),
}


def tool_definitions() -> list[dict]:
    defs = []
    for name, (model, _fn, desc) in TOOLS.items():
        schema = model.model_json_schema()
        schema.pop("title", None)
        schema["additionalProperties"] = False
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        defs.append({"name": name, "description": desc, "input_schema": schema})
    return defs


def execute_tool(name: str, raw_input: Any, ctx: _Ctx) -> str:
    """Valida con Pydantic y ejecuta. Lanza excepciones; el bucle las convierte en is_error."""
    if name not in TOOLS:
        raise ValueError(f"Herramienta desconocida: {name}")
    model, fn, _ = TOOLS[name]
    try:
        args = model.model_validate(raw_input or {})
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in exc.errors())
        raise ValueError(f"Argumentos inválidos: {details}") from exc
    return to_json(fn(args, ctx))


# ---------------------------------------------------------------- prompt y cliente
def build_system_prompt(bounds: dict | None) -> str:
    if bounds:
        rango = (f"Los datos disponibles van de {bounds['min_date']} a {bounds['max_date']} "
                 f"(hora Colombia, America/Bogota; {bounds.get('samples', '?')} muestras).")
    else:
        rango = "No se pudo determinar el rango de datos disponible; consúltalo con las herramientas."
    return f"""Eres un analista de datos de disponibilidad de tiendas de Rappi. Respondes en español.

{rango}

Datos: serie temporal agregada de la métrica `synthetic_monitoring_visible_stores` (número de tiendas visibles en Rappi según monitoreo sintético), con una muestra cada 10 s. NO existe identificador de tienda: no se puede rankear ni consultar tiendas individuales. Si te lo piden, dilo con honestidad y ofrece el ranking de períodos (días/horas) con más interrupciones.

Definiciones (explícalas cuando aporte):
- Disponibilidad % = porcentaje de muestras en estado 'online' (fuera de un evento de caída).
- Incidente = caída brusca de tiendas visibles (>= umbral %) respecto a la mediana de los 5 min previos; su duración llega hasta recuperar el 95% del nivel previo. Incidentes sin recuperación observada tienen duración desconocida.
- Los cortes nocturnos (~00:06, cause 'window_end') seguidos de un hueco sin datos hasta ~06:11 NO son incidentes: son el fin de la ventana de monitoreo.

Reglas:
- Responde SOLO con cifras obtenidas de las herramientas. Nunca inventes ni estimes datos. Si no hay datos suficientes, dilo.
- Usa las herramientas antes de responder cualquier pregunta con datos. Convierte fechas relativas ("ayer", "última semana") usando el rango disponible, no la fecha de hoy.
- Si una herramienta devuelve notas (p. ej. rango recortado), menciónalas brevemente.
- Formato markdown conciso; usa tablas cuando ayuden. No des consejos no solicitados."""


def _get_client(timeout: float):
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key or key.endswith("..."):  # vacía o placeholder de .env.example
        raise RuntimeError("ANTHROPIC_API_KEY no está configurada; el asistente de IA no está disponible.")
    import anthropic

    return anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=1)


def _clean_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages or []:
        role, content = m.get("role"), m.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            out.append({"role": role, "content": content})
    if not out or out[-1]["role"] != "user":
        raise ValueError("El historial debe terminar con un mensaje de usuario no vacío")
    return out


def _text(response) -> str:
    return "\n".join(b.text for b in response.content if getattr(b, "type", None) == "text").strip()


# ---------------------------------------------------------------- bucle agentic
def run_agent(messages: list[dict]) -> dict:
    history = _clean_messages(messages)
    deadline = time.monotonic() + TOTAL_TIMEOUT_S
    client = _get_client(TOTAL_TIMEOUT_S)
    model = os.getenv("ANTHROPIC_MODEL") or DEFAULT_MODEL
    ctx = _Ctx()
    try:
        bounds = ctx.bounds
    except Exception as exc:  # BD sin datos o inaccesible: el agente lo informará vía herramientas
        log.warning("data_bounds falló: %s", exc)
        bounds = None
    system = build_system_prompt(bounds)
    tools = tool_definitions()
    convo: list[dict] = list(history)
    calls: list[dict] = []
    response = None

    for _ in range(MAX_ITERATIONS):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _result("Se agotó el tiempo de respuesta antes de completar el análisis. Intenta con una pregunta más específica.", calls, ctx)
        response = client.messages.create(
            model=model, max_tokens=MAX_TOKENS, system=system, tools=tools, messages=convo, timeout=remaining,
        )
        if response.stop_reason != "tool_use":
            return _result(_text(response) or "No obtuve una respuesta.", calls, ctx)

        convo.append({"role": "assistant", "content": response.content})
        results = []
        for block in response.content:
            if getattr(block, "type", None) != "tool_use":
                continue
            calls.append({"name": block.name, "input": block.input})
            try:
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": execute_tool(block.name, block.input, ctx)})
            except Exception as exc:  # error de herramienta -> el modelo lo ve y se corrige
                log.info("tool %s falló: %s", block.name, exc)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": f"Error: {exc}", "is_error": True})
        convo.append({"role": "user", "content": results})

    # Límite de iteraciones: última llamada sin permitir más herramientas.
    remaining = max(deadline - time.monotonic(), 5.0)
    response = client.messages.create(
        model=model, max_tokens=MAX_TOKENS, system=system, tools=tools, tool_choice={"type": "none"},
        messages=convo, timeout=remaining,
    )
    answer = _text(response) or "No se pudo completar el análisis dentro del límite de pasos."
    return _result(answer, calls, ctx)


def _result(answer: str, calls: list[dict], ctx: _Ctx) -> dict:
    return {"answer": answer, "tool_calls": calls, "filters": ctx.filters}
