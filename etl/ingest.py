"""Lectura/validacion de CSV anchos -> formato largo (Polars). Un archivo a la vez."""
import hashlib
import re
from pathlib import Path

import polars as pl

HEADER_FIXED = ["Plot name", "metric (sf_metric)", "Value Prefix", "Value Suffix"]
TS_RE = re.compile(r"^[A-Za-z]{3} [A-Za-z]{3} \d{2} \d{4} \d{2}:\d{2}:\d{2} GMT[+-]\d{4}")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_order(p: Path) -> int:
    """Orden de 'recencia' por el numero en el nombre: 'AVAILABILITY-data (12).csv' -> 12 (sin numero = 0)."""
    m = re.search(r"\((\d+)\)", p.name)
    return int(m.group(1)) if m else 0


def read_one(p: Path):
    """Devuelve (long_df | None, info dict)."""
    info = {"file_name": p.name, "sha256": sha256_file(p), "plot_name": None, "metric": None,
            "n_points": 0, "n_invalid": 0, "min_ts": None, "max_ts": None,
            "status": "ok", "error": None, "n_cells": 0}
    try:
        raw = pl.read_csv(p, has_header=False, infer_schema=False, encoding="utf8-lossy")
    except Exception as e:  # noqa: BLE001
        info.update(status="error", error=f"lectura CSV: {e}")
        return None, info
    if raw.height < 2 or raw.width < 5:
        info.update(status="error", error=f"estructura invalida: {raw.height} filas x {raw.width} cols")
        return None, info
    header, values = raw.row(0), raw.row(1)
    if [h.strip() if h else "" for h in header[:4]] != HEADER_FIXED:
        info.update(status="error", error=f"header inesperado: {header[:4]}")
        return None, info
    plot, metric = values[0], values[1]
    info["plot_name"], info["metric"] = plot, metric
    if not plot or not metric:
        info.update(status="error", error="plot name o metrica vacios")
        return None, info
    ts_raw = [h or "" for h in header[4:]]
    val_raw = list(values[4:])
    info["n_cells"] = len(ts_raw)
    if len(val_raw) != len(ts_raw):
        info.update(status="error", error="columnas de valores != timestamps")
        return None, info
    df = pl.DataFrame({"ts_raw": ts_raw, "val_raw": val_raw}, schema={"ts_raw": pl.Utf8, "val_raw": pl.Utf8})
    # ignora el texto entre parentesis (encoding variable)
    df = df.with_columns(
        pl.col("ts_raw").str.extract(r"^(\w{3} \w{3} \d{2} \d{4} \d{2}:\d{2}:\d{2} GMT[+-]\d{4})", 1).alias("ts_clean")
    ).with_columns(
        pl.col("ts_clean").str.strptime(pl.Datetime("us", "UTC"), "%a %b %d %Y %H:%M:%S GMT%z", strict=False).alias("ts"),
        pl.col("val_raw").str.strip_chars().cast(pl.Float64, strict=False).alias("v"),
    )
    bad = df.filter(pl.col("ts").is_null() | pl.col("v").is_null() | (pl.col("v") < 0)
                    | (pl.col("v") != pl.col("v").round(0)))
    info["n_invalid"] = bad.height
    good = df.filter(~(pl.col("ts").is_null() | pl.col("v").is_null() | (pl.col("v") < 0)
                       | (pl.col("v") != pl.col("v").round(0))))
    if good.height == 0:
        info.update(status="error", error="ningun punto valido")
        return None, info
    out = good.select(
        pl.lit(metric).alias("metric"), pl.col("ts"),
        pl.col("v").cast(pl.Int64).alias("visible_stores"),
        pl.lit(p.name).alias("source_file"),
    )
    info["n_points"] = out.height
    info["min_ts"], info["max_ts"] = out["ts"].min(), out["ts"].max()
    return out, info
