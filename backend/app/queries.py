"""Capa de consultas analíticas (solo lectura, parametrizadas).

Contrato compartido por los endpoints REST y por las herramientas del agente IA.
Las fechas son fechas locales de Colombia (America/Bogota), rango inclusivo.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Literal
from datetime import timezone

from .db import fetch_all, fetch_one

TZ = timezone(timedelta(hours=-5), "America/Bogota")  # Colombia: UTC-5 fijo, sin horario de verano
METRIC = "synthetic_monitoring_visible_stores"

Granularity = Literal["hour", "day"]
State = Literal["all", "online", "degraded"]
MAX_LIMIT = 100


def _bounds(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    b = data_bounds()
    s = start or b["min_date"]
    e = end or b["max_date"]
    if s > e:
        raise ValueError("start_date debe ser anterior o igual a end_date")
    return datetime.combine(s, time.min, TZ), datetime.combine(e + timedelta(days=1), time.min, TZ)


def _state_clause(state: State) -> str:
    return "" if state == "all" else "AND state = %(state)s"


_bounds_cache: tuple[float, dict] | None = None
BOUNDS_TTL_S = 300  # los datos son estáticos tras la importación


def data_bounds() -> dict:
    global _bounds_cache
    import time as _t
    if _bounds_cache and _t.monotonic() - _bounds_cache[0] < BOUNDS_TTL_S:
        return _bounds_cache[1]
    r = fetch_one(
        """SELECT MIN(ts) AS min_ts, MAX(ts) AS max_ts, COUNT(*) AS samples,
                  (SELECT COUNT(*) FROM import_files WHERE status = 'ok') AS files_ok,
                  (SELECT COUNT(*) FROM import_files) AS files_total
           FROM availability_samples"""
    )
    if not r or r["min_ts"] is None:
        raise LookupError("No hay datos cargados")
    _bounds_cache = (_t.monotonic(), {
        "min_date": r["min_ts"].astimezone(TZ).date(),
        "max_date": r["max_ts"].astimezone(TZ).date(),
        "min_ts": r["min_ts"],
        "max_ts": r["max_ts"],
        "samples": r["samples"],
        "files_ok": r["files_ok"],
        "files_total": r["files_total"],
    })
    return _bounds_cache[1]


def summary(start: date | None = None, end: date | None = None, state: State = "all") -> dict:
    s, e = _bounds(start, end)
    p = {"s": s, "e": e, "m": METRIC, "state": state}
    agg = fetch_one(
        f"""SELECT COUNT(*) AS samples,
                   COUNT(*) FILTER (WHERE state = 'degraded') AS degraded_samples,
                   MAX(visible_stores) AS peak_visible,
                   MIN(visible_stores) AS min_visible,
                   AVG(visible_stores)::BIGINT AS avg_visible,
                   MIN(ts) AS first_ts, MAX(ts) AS last_ts
            FROM availability_samples
            WHERE metric = %(m)s AND ts >= %(s)s AND ts < %(e)s {_state_clause(state)}""",
        p,
    )
    latest = fetch_one(
        """SELECT ts, visible_stores FROM availability_samples
           WHERE metric = %(m)s AND ts >= %(s)s AND ts < %(e)s ORDER BY ts DESC LIMIT 1""",
        p,
    )
    inc = fetch_one(
        """SELECT COUNT(*) FILTER (WHERE cause_hint = 'drop') AS incidents,
                  COUNT(*) FILTER (WHERE cause_hint = 'drop' AND NOT recovered) AS unrecovered,
                  COUNT(*) FILTER (WHERE cause_hint = 'window_end') AS window_end_cuts,
                  COALESCE(SUM(duration_s) FILTER (WHERE cause_hint = 'drop' AND recovered), 0) AS downtime_s,
                  AVG(duration_s) FILTER (WHERE cause_hint = 'drop' AND recovered) AS avg_duration_s,
                  MAX(duration_s) FILTER (WHERE cause_hint = 'drop' AND recovered) AS max_duration_s,
                  MAX(stores_lost) FILTER (WHERE cause_hint = 'drop') AS max_stores_lost,
                  AVG(drop_pct) FILTER (WHERE cause_hint = 'drop') AS avg_drop_pct
           FROM availability_incidents
           WHERE metric = %(m)s AND start_ts >= %(s)s AND start_ts < %(e)s""",
        p,
    )
    n = agg["samples"] or 0
    return {
        "period": {"start": s.date().isoformat(), "end": (e - timedelta(days=1)).date().isoformat()},
        "state_filter": state,
        "samples": n,
        "observed_hours": round(n * 10 / 3600, 2),
        "first_ts": agg["first_ts"],
        "last_ts": agg["last_ts"],
        "peak_visible_stores": agg["peak_visible"],
        "min_visible_stores": agg["min_visible"],
        "avg_visible_stores": agg["avg_visible"],
        "latest": latest,
        "availability_pct": round(100 * (1 - (agg["degraded_samples"] or 0) / n), 3) if n else None,
        "degraded_samples": agg["degraded_samples"],
        "incidents": inc["incidents"],
        "unrecovered_incidents": inc["unrecovered"],
        "nightly_window_cuts": inc["window_end_cuts"],
        "downtime_seconds": int(inc["downtime_s"] or 0),
        "avg_incident_duration_s": round(float(inc["avg_duration_s"]), 1) if inc["avg_duration_s"] else None,
        "max_incident_duration_s": inc["max_duration_s"],
        "max_stores_lost": inc["max_stores_lost"],
        "avg_drop_pct": round(float(inc["avg_drop_pct"]), 2) if inc["avg_drop_pct"] else None,
    }


def trends(start: date | None = None, end: date | None = None,
           granularity: Granularity = "hour", state: State = "all") -> list[dict]:
    if granularity not in ("hour", "day"):
        raise ValueError("granularity debe ser 'hour' o 'day'")
    s, e = _bounds(start, end)
    p = {"s": s, "e": e, "m": METRIC, "g": granularity, "state": state}
    rows = fetch_all(
        f"""SELECT date_trunc(%(g)s, (ts AT TIME ZONE 'UTC' - INTERVAL '5 hours')) AS bucket,
                   COUNT(*) AS samples,
                   AVG(visible_stores)::BIGINT AS avg_visible,
                   MIN(visible_stores) AS min_visible,
                   MAX(visible_stores) AS max_visible,
                   COUNT(*) FILTER (WHERE state = 'online') AS online_samples,
                   COUNT(*) FILTER (WHERE state = 'degraded') AS degraded_samples
            FROM availability_samples
            WHERE metric = %(m)s AND ts >= %(s)s AND ts < %(e)s {_state_clause(state)}
            GROUP BY 1 ORDER BY 1""",
        p,
    )
    incs = fetch_all(
        """SELECT date_trunc(%(g)s, (start_ts AT TIME ZONE 'UTC' - INTERVAL '5 hours')) AS bucket,
                  COUNT(*) AS incidents, COALESCE(SUM(duration_s), 0) AS downtime_s
           FROM availability_incidents
           WHERE metric = %(m)s AND cause_hint = 'drop' AND start_ts >= %(s)s AND start_ts < %(e)s
           GROUP BY 1""",
        p,
    )
    by = {r["bucket"]: r for r in incs}
    out = []
    for r in rows:
        i = by.get(r["bucket"], {})
        n = r["samples"]
        out.append({
            "bucket": r["bucket"].isoformat(),
            "samples": n,
            "avg_visible": r["avg_visible"],
            "min_visible": r["min_visible"],
            "max_visible": r["max_visible"],
            "online_samples": r["online_samples"],
            "degraded_samples": r["degraded_samples"],
            "availability_pct": round(100 * r["online_samples"] / n, 3) if n else None,
            "incidents": i.get("incidents", 0),
            "downtime_s": int(i.get("downtime_s", 0) or 0),
        })
    return out


def hourly_profile(start: date | None = None, end: date | None = None) -> list[dict]:
    """Perfil por hora del día (0-23, hora Colombia): nivel medio, % degradado e incidentes."""
    s, e = _bounds(start, end)
    p = {"s": s, "e": e, "m": METRIC}
    rows = fetch_all(
        """SELECT EXTRACT(HOUR FROM (ts AT TIME ZONE 'UTC' - INTERVAL '5 hours'))::INT AS hour,
                  COUNT(*) AS samples, AVG(visible_stores)::BIGINT AS avg_visible,
                  COUNT(*) FILTER (WHERE state = 'degraded') AS degraded_samples
           FROM availability_samples
           WHERE metric = %(m)s AND ts >= %(s)s AND ts < %(e)s GROUP BY 1 ORDER BY 1""",
        p,
    )
    incs = {r["hour"]: r for r in fetch_all(
        """SELECT EXTRACT(HOUR FROM (start_ts AT TIME ZONE 'UTC' - INTERVAL '5 hours'))::INT AS hour,
                  COUNT(*) AS incidents, COALESCE(SUM(duration_s), 0) AS downtime_s
           FROM availability_incidents
           WHERE metric = %(m)s AND cause_hint = 'drop' AND start_ts >= %(s)s AND start_ts < %(e)s
           GROUP BY 1""",
        p,
    )}
    return [{
        "hour": r["hour"],
        "samples": r["samples"],
        "avg_visible": r["avg_visible"],
        "degraded_pct": round(100 * r["degraded_samples"] / r["samples"], 3) if r["samples"] else None,
        "incidents": incs.get(r["hour"], {}).get("incidents", 0),
        "downtime_s": int(incs.get(r["hour"], {}).get("downtime_s", 0) or 0),
    } for r in rows]


def state_distribution(start: date | None = None, end: date | None = None) -> list[dict]:
    s, e = _bounds(start, end)
    rows = fetch_all(
        """SELECT state, COUNT(*) AS samples FROM availability_samples
           WHERE metric = %(m)s AND ts >= %(s)s AND ts < %(e)s GROUP BY 1 ORDER BY 1""",
        {"s": s, "e": e, "m": METRIC},
    )
    total = sum(r["samples"] for r in rows) or 1
    return [{**r, "pct": round(100 * r["samples"] / total, 3), "seconds": r["samples"] * 10} for r in rows]


def top_periods(start: date | None = None, end: date | None = None, by: Granularity = "day",
                order: Literal["incidents", "downtime", "stores_lost"] = "incidents", limit: int = 10) -> list[dict]:
    """Ranking de períodos con más interrupciones (los datos no traen identificador de tienda)."""
    if by not in ("hour", "day"):
        raise ValueError("by debe ser 'hour' o 'day'")
    order_col = {"incidents": "incidents", "downtime": "downtime_s", "stores_lost": "stores_lost"}[order]
    limit = max(1, min(int(limit), MAX_LIMIT))
    s, e = _bounds(start, end)
    rows = fetch_all(
        f"""SELECT date_trunc(%(g)s, (start_ts AT TIME ZONE 'UTC' - INTERVAL '5 hours')) AS period,
                   COUNT(*) AS incidents,
                   COALESCE(SUM(duration_s), 0) AS downtime_s,
                   COALESCE(SUM(stores_lost), 0) AS stores_lost,
                   MAX(drop_pct) AS max_drop_pct
            FROM availability_incidents
            WHERE metric = %(m)s AND cause_hint = 'drop' AND start_ts >= %(s)s AND start_ts < %(e)s
            GROUP BY 1 ORDER BY {order_col} DESC, period LIMIT %(lim)s""",
        {"s": s, "e": e, "m": METRIC, "g": by, "lim": limit},
    )
    return [{**r, "period": r["period"].isoformat(),
             "max_drop_pct": round(float(r["max_drop_pct"]), 2)} for r in rows]


def events(start: date | None = None, end: date | None = None,
           cause: Literal["drop", "window_end", "all"] = "drop", recovered: bool | None = None,
           min_drop_pct: float = 0, sort: Literal["recent", "drop", "duration"] = "recent",
           page: int = 1, page_size: int = 20) -> dict:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), MAX_LIMIT))
    s, e = _bounds(start, end)
    where = ["metric = %(m)s", "start_ts >= %(s)s", "start_ts < %(e)s", "drop_pct >= %(mdp)s"]
    if cause != "all":
        where.append("cause_hint = %(cause)s")
    if recovered is not None:
        where.append("recovered = %(rec)s")
    order_by = {"recent": "start_ts DESC", "drop": "drop_pct DESC",
                "duration": "duration_s DESC NULLS LAST"}[sort]
    p = {"m": METRIC, "s": s, "e": e, "mdp": float(min_drop_pct), "cause": cause, "rec": recovered,
         "lim": page_size, "off": (page - 1) * page_size}
    w = " AND ".join(where)
    total = fetch_one(f"SELECT COUNT(*) AS n FROM availability_incidents WHERE {w}", p)["n"]
    rows = fetch_all(
        f"""SELECT id, start_ts, end_ts, duration_s, baseline, min_value, stores_lost,
                   ROUND(drop_pct::numeric, 2) AS drop_pct, recovered, cause_hint
            FROM availability_incidents WHERE {w} ORDER BY {order_by} LIMIT %(lim)s OFFSET %(off)s""",
        p,
    )
    for r in rows:
        r["drop_pct"] = float(r["drop_pct"])
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


def compare_periods(a_start: date, a_end: date, b_start: date, b_end: date) -> dict:
    a, b = summary(a_start, a_end), summary(b_start, b_end)
    keys = ["availability_pct", "avg_visible_stores", "peak_visible_stores", "incidents", "downtime_seconds"]
    delta = {k: (b[k] - a[k]) if a[k] is not None and b[k] is not None else None for k in keys}
    return {"period_a": a, "period_b": b, "delta_b_minus_a": delta}
