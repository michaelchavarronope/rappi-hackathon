"""Analista semántico local (sin API key de LLM).

Interpreta la pregunta en español con reglas (intención + fechas), selecciona la herramienta
analítica adecuada (las mismas de agent.TOOLS, con la misma validación Pydantic), la ejecuta
contra la base de datos y redacta la respuesta solo con las cifras devueltas.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta

from .agent import _Ctx, execute_tool

MONTHS = {"enero": 1, "ene": 1, "febrero": 2, "feb": 2, "marzo": 3, "mar": 3, "abril": 4, "abr": 4,
          "mayo": 5, "may": 5, "junio": 6, "jun": 6, "julio": 7, "jul": 7, "agosto": 8, "ago": 8,
          "septiembre": 9, "sep": 9, "sept": 9, "octubre": 10, "oct": 10, "noviembre": 11, "nov": 11,
          "diciembre": 12, "dic": 12}
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


# ------------------------------------------------------------------ utilidades de formato
def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _n(v) -> str:
    return "—" if v is None else f"{int(v):,}".replace(",", ".")


def _pct(v, d: int = 2) -> str:
    return "—" if v is None else f"{float(v):.{d}f}".replace(".", ",") + " %"


def _dur(s) -> str:
    if s is None:
        return "sin recuperación observada"
    s = int(s)
    if s < 60:
        return f"{s} s"
    h, m = divmod(round(s / 60), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def _d(iso: str) -> str:
    y, m, dd = iso[:10].split("-")
    return f"{int(dd)}/{int(m)}"


def _day_label(iso: str) -> str:
    dt = date.fromisoformat(iso[:10])
    return f"{WEEKDAYS[dt.weekday()]} {dt.day}/{dt.month}"


def _local_ts(iso) -> str:
    """ISO UTC -> 'dd/mm HH:MM' hora Colombia (UTC-5 fijo)."""
    if iso is None:
        return "—"
    from datetime import datetime
    dt = datetime.fromisoformat(str(iso)) - timedelta(hours=5)
    return dt.strftime("%d/%m %H:%M")


def _range_txt(f: dict) -> str:
    s, e = f["start_date"], f["end_date"]
    return f"el {_day_label(s)}" if s == e else f"del {_d(s)} al {_d(e)} de 2026"


# ------------------------------------------------------------------ extracción de fechas
def _mk(day: int, month: int | None, bounds: dict) -> date | None:
    month = month or bounds["max_date"].month
    try:
        return date(bounds["max_date"].year, month, day)
    except ValueError:
        return None


def extract_ranges(q: str, bounds: dict) -> list[tuple[date, date]]:
    """Devuelve 0, 1 o 2 rangos (inicio, fin) mencionados en la pregunta normalizada."""
    lo, hi = bounds["min_date"], bounds["max_date"]
    out: list[tuple[date, date]] = []
    used: list[tuple[int, int]] = []

    def free(m):
        return all(m.end() <= a or m.start() >= b for a, b in used)

    # ISO yyyy-mm-dd (opcionalmente rango "a"/"-"/"al")
    for m in re.finditer(r"(\d{4})-(\d{2})-(\d{2})(?:\s*(?:a|al|-|–|hasta)\s*(\d{4})-(\d{2})-(\d{2}))?", q):
        s = date(int(m[1]), int(m[2]), int(m[3]))
        e = date(int(m[4]), int(m[5]), int(m[6])) if m[4] else s
        out.append((s, e)); used.append(m.span())
    # "del 1 al 5 de febrero", "1-5 feb", "1 y 5 de feb"
    pat = rf"(?:del?\s+|entre\s+(?:el\s+)?)?(\d{{1,2}})\s*(?:de\s+({_MON}))?\s*(?:al|a|-|–|y|hasta(?:\s+el)?)\s*(?:el\s+)?(\d{{1,2}})(?:\s*(?:de\s+)?({_MON}))?"
    for m in re.finditer(pat, q):
        if not free(m) or not (m[2] or m[4]):
            continue
        s = _mk(int(m[1]), MONTHS.get(m[2] or m[4]), bounds)
        e = _mk(int(m[3]), MONTHS.get(m[4] or m[2]), bounds)
        if s and e:
            out.append((min(s, e), max(s, e))); used.append(m.span())
    # dd/mm
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})\b", q):
        if free(m) and (d := _mk(int(m[1]), int(m[2]), bounds)):
            out.append((d, d)); used.append(m.span())
    # "10 de febrero", "10 feb"
    for m in re.finditer(rf"\b(\d{{1,2}})\s*(?:de\s+)?({_MON})\b", q):
        if free(m) and (d := _mk(int(m[1]), MONTHS[m[2]], bounds)):
            out.append((d, d)); used.append(m.span())
    # "el día 10", "el 10"
    if not out:
        for m in re.finditer(r"\b(?:el\s+dia|dia|el)\s+(\d{1,2})\b(?!\s*(?:%|h|horas|min))", q):
            if (d := _mk(int(m[1]), None, bounds)):
                out.append((d, d)); used.append(m.span())
    # relativos al final de los datos
    if not out:
        if m := re.search(r"ultim[oa]s?\s+(\d{1,2})\s+dias", q):
            out.append((max(lo, hi - timedelta(days=int(m[1]) - 1)), hi))
        elif re.search(r"ultima semana|ultimos 7 dias", q):
            out.append((max(lo, hi - timedelta(days=6)), hi))
        elif re.search(r"primera semana", q):
            out.append((lo, min(hi, lo + timedelta(days=6))))
        elif re.search(r"\bayer\b|penultimo dia", q):
            out.append((hi - timedelta(days=1),) * 2)
        elif re.search(r"\bhoy\b|ultimo dia|dia mas reciente", q):
            out.append((hi, hi))
        elif re.search(r"fin(?:es)? de semana", q):
            d, days = lo, []
            while d <= hi:
                if d.weekday() >= 5:
                    days.append(d)
                d += timedelta(days=1)
            if days:
                out.append((days[0], days[-1]))
    return out[:2]


# ------------------------------------------------------------------ intención
INTENTS = [
    ("help", r"^(hola|buenas|hey|ayuda|que puedes|que sabes|como funcionas)"),
    ("compare", r"\bvs\b|versus|compar|frente a|contra el"),
    ("store_level", r"(que|cuales)\s+tiendas|tienda\s+(con|que)|por tienda|tiendas individuales|nombre de (la|las) tienda"),
    ("hours", r"horario|que hora|a que horas|franja|hora del dia|horas? pico|por hora"),
    ("longest", r"mas larga|mas largo|mayor duracion|duro|duracion|mayor tiempo|tiempo offline|tiempo fuera|cuanto tiempo"),
    ("worst_drop", r"peor caida|mayor caida|caida mas (grande|fuerte|grave)|mas grave|mas tiendas perdid"),
    ("ranking", r"mas interrupciones|mas caidas|ranking|peores|top|mas incidentes|mas afectad|mas problemas"),
    ("trend", r"evolu|tendencia|dia a dia|por dia|historic|comporto|comportamiento|como ha ido|como fue"),
    ("events", r"eventos|incidentes|caidas|interrupciones|offline|indisponib|que paso"),
    ("stores", r"cuantas tiendas|tiendas visibles|pico|nivel de tiendas|maximo de tiendas|promedio de tiendas"),
    ("availability", r"disponib|uptime|porcentaje|online"),
]


def detect_intent(q: str) -> str:
    for name, pat in INTENTS:
        if re.search(pat, q):
            return name
    return "availability"


# ------------------------------------------------------------------ respuestas
def _call(name: str, args: dict, ctx: _Ctx, calls: list) -> dict:
    calls.append({"name": name, "input": args})
    return json.loads(execute_tool(name, args, ctx))


def _rng(r: tuple[date, date] | None) -> dict:
    return {"start_date": r[0].isoformat(), "end_date": r[1].isoformat()} if r else {}


def _notes(d: dict) -> str:
    return ("\n\n> " + " ".join(d["notes"])) if d.get("notes") else ""


DEFS = ("_Disponibilidad = % de muestras (cada 10 s) fuera de eventos de caída. Caída = descenso ≥10 % de tiendas "
        "visibles frente a la mediana de los 5 min previos; termina al recuperar el 95 % del nivel previo._")


def answer_availability(r, ctx, calls) -> str:
    d = _call("get_availability", _rng(r), ctx, calls)
    s = d["summary"]
    f = ctx.filters
    if not s["samples"]:
        return f"No hay datos {_range_txt(f)}." + _notes(d)
    lines = [f"La disponibilidad {_range_txt(f)} fue de **{_pct(s['availability_pct'])}**.", "",
             "| Indicador | Valor |", "|---|---|",
             f"| Muestras analizadas | {_n(s['samples'])} ({str(s['observed_hours']).replace('.', ',')} h observadas) |",
             f"| Muestras en estado degradado | {_n(s['degraded_samples'])} |",
             f"| Eventos de caída | {s['incidents']} |",
             f"| Tiempo total degradado | {_dur(s['downtime_seconds']) if s['incidents'] else '0'} |",
             f"| Mayor pérdida en un evento | {_n(s['max_stores_lost'])} tiendas |" if s['incidents'] else "",
             "", DEFS]
    return "\n".join(l for l in lines if l is not None) + _notes(d)


def answer_stores(r, ctx, calls) -> str:
    d = _call("get_stores", _rng(r), ctx, calls)
    lat = d.get("latest") or {}
    return "\n".join([
        f"Tiendas visibles {_range_txt(ctx.filters)} (métrica `synthetic_monitoring_visible_stores`):", "",
        "| Indicador | Valor |", "|---|---|",
        f"| Pico | {_n(d['peak_visible_stores'])} |",
        f"| Promedio | {_n(d['avg_visible_stores'])} |",
        f"| Mínimo | {_n(d['min_visible_stores'])} |",
        f"| Último valor ({_local_ts(lat.get('ts'))}) | {_n(lat.get('visible_stores'))} |", "",
        "_" + d["note"] + "_",
    ]) + _notes(d)


def answer_ranking(r, ctx, calls, by: str = "day", order: str = "incidents") -> str:
    d = _call("get_downtime", {**_rng(r), "rank_by": by, "order": order, "top": 5}, ctx, calls)
    rows = d["ranking"]
    if not rows:
        return f"No se detectaron interrupciones {_range_txt(ctx.filters)}." + _notes(d)
    label = (lambda p: _day_label(p)) if by == "day" else (lambda p: f"{_d(p)} {p[11:13]}:00")
    out = [f"{'Días' if by == 'day' else 'Horas'} con más interrupciones {_range_txt(ctx.filters)}:", "",
           "| Período | Eventos | Tiempo degradado | Tiendas perdidas | Caída máx. |", "|---|---|---|---|---|"]
    out += [f"| {label(x['period'])} | {x['incidents']} | {_dur(x['downtime_s'])} | {_n(x['stores_lost'])} | {_pct(x['max_drop_pct'], 1)} |" for x in rows]
    out += ["", "_Los datos no incluyen identificador de tienda, por eso el ranking es por períodos._"]
    return "\n".join(out) + _notes(d)


def answer_store_level(r, ctx, calls, order: str = "stores_lost") -> str:
    return ("Los 201 CSV solo contienen la métrica agregada **`synthetic_monitoring_visible_stores`** "
            "(total de tiendas visibles cada 10 s); **no hay identificador de tienda**, así que no puedo decir qué "
            "tiendas específicas fallaron sin inventar datos. Lo más cercano es el ranking de períodos:\n\n"
            + answer_ranking(r, ctx, calls, "day", order))


def answer_events(r, ctx, calls, sort: str = "recent") -> str:
    d = _call("get_downtime", {**_rng(r), "rank_by": "day", "top": 5, "include_events": True,
                               "event_sort": sort, "event_limit": 10}, ctx, calls)
    ev = d.get("events", {})
    items = ev.get("items", [])
    if not items:
        return f"No se detectaron eventos de caída {_range_txt(ctx.filters)}." + _notes(d)
    out = [f"Se detectaron **{ev['total']} eventos de caída** {_range_txt(ctx.filters)}:", "",
           "| Inicio | Duración | Nivel previo | Mínimo | Caída |", "|---|---|---|---|---|"]
    out += [f"| {_local_ts(e['start_ts'])} | {_dur(e['duration_s'])} | {_n(e['baseline'])} | {_n(e['min_value'])} | −{_pct(e['drop_pct'], 1)} |" for e in items]
    tot = sum(e["duration_s"] or 0 for e in items)
    out += ["", f"Tiempo degradado acumulado de estos eventos: **{_dur(tot)}**. Horas en hora Colombia.", "", DEFS]
    return "\n".join(out) + _notes(d)


def answer_longest(r, ctx, calls) -> str:
    d = _call("get_downtime", {**_rng(r), "rank_by": "day", "order": "downtime", "top": 5,
                               "include_events": True, "event_sort": "duration", "event_limit": 5}, ctx, calls)
    items = d.get("events", {}).get("items", [])
    if not items:
        return f"No hubo eventos de caída {_range_txt(ctx.filters)}, así que no hay tiempo offline que reportar." + _notes(d)
    e = items[0]
    out = [f"La caída más larga {_range_txt(ctx.filters)} empezó el **{_local_ts(e['start_ts'])}** y duró **{_dur(e['duration_s'])}** "
           f"(hasta {_local_ts(e['end_ts'])}): las tiendas visibles bajaron de {_n(e['baseline'])} a {_n(e['min_value'])} "
           f"(−{_pct(e['drop_pct'], 1)}, {_n(e['stores_lost'])} tiendas).", "",
           "Días con mayor tiempo degradado:", "", "| Día | Tiempo degradado | Eventos |", "|---|---|---|"]
    out += [f"| {_day_label(x['period'])} | {_dur(x['downtime_s'])} | {x['incidents']} |" for x in d["ranking"]]
    return "\n".join(out) + _notes(d)


def answer_worst(r, ctx, calls) -> str:
    return answer_events(r, ctx, calls, sort="drop").replace("Se detectaron", "Ordenados por magnitud de la caída, se detectaron", 1)


def answer_hours(r, ctx, calls) -> str:
    d = _call("get_trends", {**_rng(r), "by_hour_of_day": True}, ctx, calls)
    rows = [x for x in d.get("hourly_profile", []) if x["samples"]]
    if not rows:
        return "No hay datos para ese período." + _notes(d)
    bad = sorted([x for x in rows if x["degraded_pct"]], key=lambda x: -x["degraded_pct"])
    if not bad:
        return f"No hubo estados degradados {_range_txt(ctx.filters)} en ninguna franja horaria." + _notes(d)
    out = [f"Franjas horarias con más tiempo en estado degradado {_range_txt(ctx.filters)} (hora Colombia):", "",
           "| Hora | % tiempo degradado | Eventos iniciados | Tiempo degradado | Tiendas visibles prom. |", "|---|---|---|---|---|"]
    out += [f"| {x['hour']:02d}:00–{x['hour']:02d}:59 | {_pct(x['degraded_pct'])} | {x['incidents']} | {_dur(x['downtime_s']) if x['downtime_s'] else '—'} | {_n(x['avg_visible'])} |" for x in bad[:6]]
    peak = max(rows, key=lambda x: x["avg_visible"])
    out += ["", f"La franja más afectada es **{bad[0]['hour']:02d}:00**. Como referencia, el pico de tiendas visibles es a las "
                f"{peak['hour']:02d}:00 ({_n(peak['avg_visible'])} en promedio). Entre ~00:06 y ~06:11 no hay datos de monitoreo."]
    return "\n".join(out) + _notes(d)


def answer_trend(r, ctx, calls) -> str:
    single = r and r[0] == r[1]
    d = _call("get_trends", {**_rng(r), "granularity": "hour" if single else "day"}, ctx, calls)
    pts = d.get("points", [])
    if not pts:
        return "No hay datos para ese período." + _notes(d)
    if single:
        out = [f"Comportamiento {_range_txt(ctx.filters)} por hora:", "",
               "| Hora | Tiendas prom. | Mínimo | Disponibilidad | Eventos |", "|---|---|---|---|---|"]
        out += [f"| {p['bucket'][11:16]} | {_n(p['avg_visible'])} | {_n(p['min_visible'])} | {_pct(p['availability_pct'])} | {p['incidents']} |" for p in pts]
    else:
        out = [f"Evolución diaria {_range_txt(ctx.filters)}:", "",
               "| Día | Disponibilidad | Eventos | Tiempo degradado | Tiendas prom. | Pico |", "|---|---|---|---|---|---|"]
        out += [f"| {_day_label(p['bucket'])} | {_pct(p['availability_pct'])} | {p['incidents']} | {_dur(p['downtime_s']) if p['downtime_s'] else '—'} | {_n(p['avg_visible'])} | {_n(p['max_visible'])} |" for p in pts]
        worst = min(pts, key=lambda p: p["availability_pct"] if p["availability_pct"] is not None else 101)
        clean = sum(1 for p in pts if p["availability_pct"] == 100)
        out += ["", f"{clean} de {len(pts)} días tuvieron 100 % de disponibilidad. El peor día fue **{_day_label(worst['bucket'])}** "
                    f"con {_pct(worst['availability_pct'])}."]
    return "\n".join(out) + _notes(d)


def answer_compare(ranges, ctx, calls, bounds) -> str:
    if len(ranges) < 2:
        lo, hi = bounds["min_date"], bounds["max_date"]
        mid = lo + timedelta(days=(hi - lo).days // 2)
        ranges = [(lo, mid), (mid + timedelta(days=1), hi)]
        pre = "No identifiqué dos períodos en la pregunta; comparo la primera mitad contra la segunda.\n\n"
    else:
        pre = ""
    (a0, a1), (b0, b1) = ranges
    d = _call("compare_periods", {"a_start": a0.isoformat(), "a_end": a1.isoformat(),
                                  "b_start": b0.isoformat(), "b_end": b1.isoformat()}, ctx, calls)
    A, B, D = d["period_a"], d["period_b"], d["delta_b_minus_a"]
    la, lb = f"{_d(a0.isoformat())}–{_d(a1.isoformat())}", f"{_d(b0.isoformat())}–{_d(b1.isoformat())}"
    sign = lambda v, f: "—" if v is None else ("+" if v > 0 else "") + f(v)
    out = [pre + f"Comparación **A ({la})** vs **B ({lb})**:", "",
           f"| Indicador | A | B | B − A |", "|---|---|---|---|",
           f"| Disponibilidad | {_pct(A['availability_pct'])} | {_pct(B['availability_pct'])} | {sign(D['availability_pct'], lambda v: f'{v:.2f} pp'.replace('.', ','))} |",
           f"| Eventos de caída | {A['incidents']} | {B['incidents']} | {sign(D['incidents'], str)} |",
           f"| Tiempo degradado | {_dur(A['downtime_seconds'])} | {_dur(B['downtime_seconds'])} | {sign(D['downtime_seconds'], _dur)} |",
           f"| Tiendas visibles prom. | {_n(A['avg_visible_stores'])} | {_n(B['avg_visible_stores'])} | {sign(D['avg_visible_stores'], _n)} |",
           f"| Pico de tiendas | {_n(A['peak_visible_stores'])} | {_n(B['peak_visible_stores'])} | {sign(D['peak_visible_stores'], _n)} |"]
    return "\n".join(out) + _notes(d)


HELP = ("Soy el analista de disponibilidad. Consulto la base de datos real (201 CSV, {samples} muestras del "
        "{lo} al {hi}) y respondo con cifras. Puedes preguntarme, por ejemplo:\n\n"
        "- ¿Cuál es el porcentaje de disponibilidad?\n- ¿Qué días tuvieron más interrupciones?\n"
        "- ¿En qué horarios hay más estados offline?\n- ¿Cómo evolucionó la disponibilidad día a día?\n"
        "- ¿Cuál fue la caída más larga?\n- ¿Qué pasó el 10 de febrero?\n- Compara del 1 al 5 de feb vs del 6 al 11 de feb")


def run_local_agent(messages: list[dict]) -> dict:
    user_msgs = [m["content"] for m in messages if m.get("role") == "user" and str(m.get("content", "")).strip()]
    if not user_msgs:
        raise ValueError("El historial debe incluir un mensaje de usuario")
    q = _norm(user_msgs[-1])
    ctx, calls = _Ctx(), []
    bounds = ctx.bounds
    ranges = extract_ranges(q, bounds)
    # Seguimiento: "¿y el 8 de febrero?" hereda la intención de la pregunta anterior.
    intent = detect_intent(q)
    if len(user_msgs) > 1 and re.match(r"^\s*(y|que tal|y el|y la|y en)\b", q) and intent == "availability":
        intent = detect_intent(_norm(user_msgs[-2]))
    r = ranges[0] if ranges else None

    if intent == "help":
        answer = HELP.format(samples=_n(bounds["samples"]), lo=_d(bounds["min_date"].isoformat()), hi=_d(bounds["max_date"].isoformat()))
    elif intent == "compare":
        answer = answer_compare(ranges, ctx, calls, bounds)
    elif intent == "store_level":
        answer = answer_store_level(r, ctx, calls, "downtime" if re.search(r"tiempo|duracion|offline", q) else "stores_lost")
    elif intent == "hours":
        answer = answer_hours(r, ctx, calls)
    elif intent == "longest":
        answer = answer_longest(r, ctx, calls)
    elif intent == "worst_drop":
        answer = answer_worst(r, ctx, calls)
    elif intent == "ranking":
        answer = answer_ranking(r, ctx, calls, "hour" if re.search(r"\bhoras?\b", q) else "day")
    elif intent == "trend":
        answer = answer_trend(r, ctx, calls)
    elif intent == "events":
        answer = answer_events(r, ctx, calls)
        if r and r[0] == r[1]:
            s = json.loads(execute_tool("get_availability", _rng(r), ctx))["summary"]
            calls.append({"name": "get_availability", "input": _rng(r)})
            answer = (f"El {_day_label(r[0].isoformat())} la disponibilidad fue de **{_pct(s['availability_pct'])}**, "
                      f"con {_n(s['samples'])} muestras y tiendas visibles entre {_n(s['min_visible_stores'])} y "
                      f"{_n(s['peak_visible_stores'])} (promedio {_n(s['avg_visible_stores'])}).\n\n" + answer)
    elif intent == "stores":
        answer = answer_stores(r, ctx, calls)
    else:
        answer = answer_availability(r, ctx, calls)
        if not ranges and not re.search(r"disponib|uptime|porcentaje|online", q):
            answer = ("No estoy seguro de haber entendido; te muestro el resumen de disponibilidad. "
                      "Escribe **ayuda** para ver ejemplos de preguntas.\n\n" + answer)

    # Solo sincronizar filtros del dashboard si la pregunta mencionó un período.
    filters = ctx.filters if ranges else None
    return {"answer": answer, "tool_calls": calls, "filters": filters, "engine": "local"}
