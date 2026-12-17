"""ETL transform: data/raw/*.csv -> etl/output/{samples,incidents,import_files}.parquet + report.json

Uso:  python etl/transform.py [--raw data/raw] [--out etl/output]

Criterios (ver tambien README / report.json):
  * Dedup por (metric, ts): mismo instante de la misma metrica = misma medicion. Ante conflicto de valor
    se conserva el del archivo mas reciente (numero entre parentesis del nombre 'AVAILABILITY-data (N).csv';
    los nombres no traen timestamp, es el unico orden disponible).
  * Segmentos continuos: se cortan si hay hueco > GAP_BREAK_S (60 s).
  * Incidente: baseline = mediana de los 30 puntos previos (5 min) del segmento (min. MIN_HISTORY puntos).
    Inicia cuando valor < baseline * (1 - DROP_THRESHOLD); termina cuando valor >= baseline_inicio * RECOVER_RATIO.
    Se ignoran baselines < MIN_BASELINE (madrugada / valores pequenos).
  * Segmento termina sin recuperacion: recovered=false, end_ts/duration NULL;
    si el hueco siguiente es > NIGHT_GAP_S (1 h) => cause_hint='window_end' (corte nocturno), si no 'drop'.
  * state='degraded' solo para muestras dentro de incidentes cause_hint='drop' (recuperados o censurados
    por fin de datos); las de 'window_end' quedan 'online'.
"""
import argparse
import json
import sys
from collections import deque
from pathlib import Path
from statistics import median

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest  # noqa: E402

GAP_BREAK_S = 60
NIGHT_GAP_S = 3600
WINDOW = 30
MIN_HISTORY = 12
DROP_THRESHOLD = 0.10
RECOVER_RATIO = 0.95
MIN_BASELINE = 1000


def detect(df: pl.DataFrame):
    """df ordenado por ts con columnas metric, ts, visible_stores. Devuelve (incidents list, degraded ts set)."""
    ts = df["ts"].to_list()
    vs = df["visible_stores"].to_list()
    metric = df["metric"][0]
    n = len(ts)
    # segmentos
    segs, s = [], 0
    for i in range(1, n):
        if (ts[i] - ts[i - 1]).total_seconds() > GAP_BREAK_S:
            segs.append((s, i - 1))
            s = i
    segs.append((s, n - 1))
    incidents, degraded_idx = [], []
    for si, (a, b) in enumerate(segs):
        next_gap = (ts[segs[si + 1][0]] - ts[b]).total_seconds() if si + 1 < len(segs) else None
        hist = deque(maxlen=WINDOW)
        inc = None
        for i in range(a, b + 1):
            v = vs[i]
            if inc is None:
                if len(hist) >= MIN_HISTORY:
                    base = median(hist)
                    if base >= MIN_BASELINE and v < base * (1 - DROP_THRESHOLD):
                        inc = {"start": i, "baseline": base, "min": v}
                        continue
                hist.append(v)
            else:
                if v >= inc["baseline"] * RECOVER_RATIO:
                    inc.update(end=i, recovered=True)
                    inc["cause"] = "drop"
                    incidents.append(inc)
                    inc = None
                    hist.clear()
                    hist.append(v)
                else:
                    inc["min"] = min(inc["min"], v)
        if inc is not None:
            inc.update(end=None, recovered=False, last=b)
            inc["cause"] = "window_end" if (next_gap is not None and next_gap > NIGHT_GAP_S) else "drop"
            incidents.append(inc)
    rows = []
    for inc in incidents:
        base = int(round(inc["baseline"]))
        last_idx = (inc["end"] - 1) if inc["recovered"] else inc["last"]
        if inc["cause"] == "drop":
            degraded_idx.extend(range(inc["start"], last_idx + 1))
        rows.append({
            "metric": metric,
            "start_ts": ts[inc["start"]],
            "end_ts": ts[inc["end"]] if inc["recovered"] else None,
            "duration_s": int((ts[inc["end"]] - ts[inc["start"]]).total_seconds()) if inc["recovered"] else None,
            "baseline": base,
            "min_value": int(inc["min"]),
            "drop_pct": round((base - inc["min"]) / base * 100, 3),
            "stores_lost": base - int(inc["min"]),
            "recovered": inc["recovered"],
            "cause_hint": inc["cause"],
        })
    return rows, [ts[i] for i in degraded_idx]


def main():
    root = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(root / "data" / "raw"))
    ap.add_argument("--out", default=str(root / "etl" / "output"))
    args = ap.parse_args()
    raw, out = Path(args.raw), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    files = sorted(raw.glob("*.csv"), key=lambda p: (ingest.file_order(p), p.name))
    infos, parts, errors = [], [], []
    for p in files:
        df, info = ingest.read_one(p)
        info["_order"] = ingest.file_order(p)
        infos.append(info)
        if df is None:
            errors.append({"file": p.name, "error": info["error"]})
        else:
            parts.append(df.with_columns(pl.lit(info["_order"]).alias("_order")))
        if info["n_invalid"]:
            errors.append({"file": p.name, "error": f"{info['n_invalid']} celdas invalidas descartadas"})

    allrows = pl.concat(parts)
    valid_cells = allrows.height
    # conflictos: mismo (metric, ts) con valores distintos
    conflicts = (allrows.group_by(["metric", "ts"]).agg(pl.col("visible_stores").n_unique().alias("nu"))
                 .filter(pl.col("nu") > 1).height)
    samples = (allrows.sort(["_order", "source_file"]).unique(subset=["metric", "ts"], keep="last", maintain_order=True)
               .drop("_order").sort(["metric", "ts"]))
    dup_removed = valid_cells - samples.height

    incidents_rows, deg_ts = [], set()
    for m in samples["metric"].unique().to_list():
        r, d = detect(samples.filter(pl.col("metric") == m))
        incidents_rows += [{**x} for x in r]
        deg_ts |= {(m, t) for t in d}
    inc_schema = {"metric": pl.Utf8, "start_ts": pl.Datetime("us", "UTC"), "end_ts": pl.Datetime("us", "UTC"),
                  "duration_s": pl.Int64, "baseline": pl.Int64, "min_value": pl.Int64, "drop_pct": pl.Float64,
                  "stores_lost": pl.Int64, "recovered": pl.Boolean, "cause_hint": pl.Utf8}
    incidents = pl.DataFrame(incidents_rows, schema=inc_schema).sort("start_ts")

    deg_df = pl.DataFrame({"metric": [m for m, _ in deg_ts], "ts": [t for _, t in deg_ts],
                           "_deg": [True] * len(deg_ts)},
                          schema={"metric": pl.Utf8, "ts": pl.Datetime("us", "UTC"), "_deg": pl.Boolean})
    samples = (samples.join(deg_df, on=["metric", "ts"], how="left")
               .with_columns(pl.when(pl.col("_deg").fill_null(False)).then(pl.lit("degraded")).otherwise(pl.lit("online")).alias("state"))
               .drop("_deg").select("metric", "ts", "visible_stores", "state", "source_file").sort(["metric", "ts"]))

    import_files = pl.DataFrame([{k: v for k, v in i.items() if k not in ("n_cells", "_order")} for i in infos],
                                schema={"file_name": pl.Utf8, "sha256": pl.Utf8, "plot_name": pl.Utf8, "metric": pl.Utf8,
                                        "n_points": pl.Int64, "n_invalid": pl.Int64,
                                        "min_ts": pl.Datetime("us", "UTC"), "max_ts": pl.Datetime("us", "UTC"),
                                        "status": pl.Utf8, "error": pl.Utf8}).sort("file_name")

    samples.write_parquet(out / "samples.parquet")
    incidents.write_parquet(out / "incidents.parquet")
    import_files.write_parquet(out / "import_files.parquet")

    by_cause = {c: int(n) for c, n in incidents.group_by("cause_hint").len().iter_rows()}
    drops = incidents.filter(pl.col("cause_hint") == "drop")
    rec = drops.filter(pl.col("recovered"))
    report = {
        "files_total": len(files),
        "files_ok": sum(i["status"] == "ok" for i in infos),
        "files_error": sum(i["status"] == "error" for i in infos),
        "file_errors": errors,
        "cells_total": int(sum(i["n_cells"] for i in infos)),
        "cells_invalid": int(sum(i["n_invalid"] for i in infos)),
        "cells_valid": valid_cells,
        "duplicates_removed": dup_removed,
        "value_conflicts": conflicts,
        "final_rows": samples.height,
        "ts_min": str(samples["ts"].min()), "ts_max": str(samples["ts"].max()),
        "samples_degraded": int((samples["state"] == "degraded").sum()),
        "incidents_total": incidents.height,
        "incidents_by_cause": by_cause,
        "incidents_drop_recovered": rec.height,
        "incidents_drop_unrecovered": drops.height - rec.height,
        "incident_duration_s_mean_recovered_drop": float(rec["duration_s"].mean()) if rec.height else None,
        "incident_duration_s_median_recovered_drop": float(rec["duration_s"].median()) if rec.height else None,
        "params": {"gap_break_s": GAP_BREAK_S, "night_gap_s": NIGHT_GAP_S, "baseline_window_points": WINDOW,
                   "min_history_points": MIN_HISTORY, "drop_threshold": DROP_THRESHOLD,
                   "recover_ratio": RECOVER_RATIO, "min_baseline": MIN_BASELINE},
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
