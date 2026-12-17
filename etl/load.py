"""Carga etl/output/*.parquet a PostgreSQL (idempotente).

Uso: python etl/load.py            (DATABASE_URL desde entorno o backend/.env)
"""
import os
import sys
from pathlib import Path

import polars as pl
import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "etl" / "output"
BATCH = 5000


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        env = ROOT / "backend" / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    url = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not url:
        sys.exit("DATABASE_URL no definido (entorno o backend/.env)")
    if "xxxx" in url:
        sys.exit("DATABASE_URL es un placeholder (postgres.xxxx); configura el real antes de cargar.")
    return url


def batches(rows, n=BATCH):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def main():
    url = get_database_url()
    files = pl.read_parquet(OUT / "import_files.parquet")
    samples = pl.read_parquet(OUT / "samples.parquet")
    incidents = pl.read_parquet(OUT / "incidents.parquet")

    conn = psycopg2.connect(url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))

            rows = files.rows()
            execute_values(cur, """
                INSERT INTO import_files (file_name, sha256, plot_name, metric, n_points, n_invalid,
                                          min_ts, max_ts, status, error)
                VALUES %s
                ON CONFLICT (file_name) DO UPDATE SET sha256=EXCLUDED.sha256, plot_name=EXCLUDED.plot_name,
                  metric=EXCLUDED.metric, n_points=EXCLUDED.n_points, n_invalid=EXCLUDED.n_invalid,
                  min_ts=EXCLUDED.min_ts, max_ts=EXCLUDED.max_ts, status=EXCLUDED.status,
                  error=EXCLUDED.error, imported_at=now()
            """, rows)

            srows = samples.select("metric", "ts", "visible_stores", "state", "source_file").rows()
            for b in batches(srows):
                execute_values(cur, """
                    INSERT INTO availability_samples (metric, ts, visible_stores, state, source_file)
                    VALUES %s ON CONFLICT (metric, ts) DO NOTHING
                """, b)
            # 'state' es derivado de los incidentes: se resincroniza (reset + marcar degraded)
            cur.execute("UPDATE availability_samples SET state = 'online' WHERE state <> 'online'")
            deg = [(m, t.isoformat()) for m, t in
                   samples.filter(pl.col("state") == "degraded").select("metric", "ts").rows()]
            for b in batches(deg):
                execute_values(cur, """
                    UPDATE availability_samples s SET state = 'degraded'
                    FROM (VALUES %s) AS v(metric, ts)
                    WHERE s.metric = v.metric AND s.ts = v.ts::timestamptz
                """, b)

            # incidentes: derivados -> delete + insert atomico (misma transaccion)
            cur.execute("DELETE FROM availability_incidents")
            execute_values(cur, """
                INSERT INTO availability_incidents (metric, start_ts, end_ts, duration_s, baseline, min_value,
                    drop_pct, stores_lost, recovered, cause_hint) VALUES %s
            """, incidents.select("metric", "start_ts", "end_ts", "duration_s", "baseline", "min_value",
                                  "drop_pct", "stores_lost", "recovered", "cause_hint").rows())

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM availability_samples"); n_s = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM availability_samples WHERE state='degraded'"); n_d = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM availability_incidents"); n_i = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM import_files"); n_f = cur.fetchone()[0]
        exp_d = samples.filter(pl.col("state") == "degraded").height
        print(f"samples        BD={n_s}  parquet={samples.height}")
        print(f"degraded       BD={n_d}  parquet={exp_d}")
        print(f"incidents      BD={n_i}  parquet={incidents.height}")
        print(f"import_files   BD={n_f}  parquet={files.height}")
        ok = (n_s == samples.height and n_i == incidents.height and n_f == files.height and n_d == exp_d)
        print("VERIFICACION:", "OK" if ok else "FALLO")
        sys.exit(0 if ok else 1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
