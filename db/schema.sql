-- Rappi AI-Powered Dashboard — esquema PostgreSQL (Supabase)
-- Fuente: 201 CSV exportados de monitoreo sintético (métrica synthetic_monitoring_visible_stores).
-- Cada CSV = 1 fila de serie temporal en formato ancho (columnas = timestamps cada 10 s).
-- No hay identificador de tienda en los datos: la unidad de análisis es la serie agregada.

-- Registro de archivos importados (trazabilidad e idempotencia)
CREATE TABLE IF NOT EXISTS import_files (
    file_name      TEXT PRIMARY KEY,
    sha256         TEXT NOT NULL,
    plot_name      TEXT,
    metric         TEXT,
    n_points       INTEGER NOT NULL,
    n_invalid      INTEGER NOT NULL DEFAULT 0,
    min_ts         TIMESTAMPTZ,
    max_ts         TIMESTAMPTZ,
    status         TEXT NOT NULL,            -- 'ok' | 'error'
    error          TEXT,
    imported_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Serie temporal normalizada (formato largo). PK = (metric, ts) => deduplicación natural
-- de los archivos solapados y reimportaciones idempotentes (ON CONFLICT DO NOTHING).
CREATE TABLE IF NOT EXISTS availability_samples (
    metric          TEXT        NOT NULL,
    ts              TIMESTAMPTZ NOT NULL,
    visible_stores  BIGINT      NOT NULL CHECK (visible_stores >= 0),
    state           TEXT        NOT NULL DEFAULT 'online',  -- 'online' | 'degraded' (dentro de un evento de caída)
    source_file    TEXT        NOT NULL REFERENCES import_files(file_name),
    PRIMARY KEY (metric, ts)
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON availability_samples (ts);

-- Eventos de indisponibilidad detectados (caídas bruscas de tiendas visibles).
-- Calculados por el ETL; ver README para la definición exacta.
CREATE TABLE IF NOT EXISTS availability_incidents (
    id              SERIAL PRIMARY KEY,
    metric          TEXT        NOT NULL,
    start_ts        TIMESTAMPTZ NOT NULL,
    end_ts          TIMESTAMPTZ,                -- NULL si no se observó recuperación (censurado)
    duration_s      INTEGER,                    -- NULL si censurado
    baseline        BIGINT      NOT NULL,       -- nivel de referencia antes de la caída
    min_value       BIGINT      NOT NULL,       -- mínimo durante el evento
    drop_pct        DOUBLE PRECISION NOT NULL,  -- (baseline - min_value) / baseline * 100
    stores_lost     BIGINT      NOT NULL,       -- baseline - min_value
    recovered       BOOLEAN     NOT NULL,
    cause_hint      TEXT,                       -- 'drop' | 'window_end' (corte nocturno antes de hueco de datos)
    UNIQUE (metric, start_ts)
);
CREATE INDEX IF NOT EXISTS idx_incidents_start ON availability_incidents (start_ts);

-- Agregado por hora (zona America/Bogota) para tendencias rápidas
CREATE OR REPLACE VIEW v_hourly AS
SELECT date_trunc('hour', (ts AT TIME ZONE 'UTC' - INTERVAL '5 hours')) AS hour_local,
       metric,
       COUNT(*)                         AS samples,
       AVG(visible_stores)::BIGINT      AS avg_visible,
       MIN(visible_stores)              AS min_visible,
       MAX(visible_stores)              AS max_visible,
       COUNT(*) FILTER (WHERE state = 'degraded') AS degraded_samples
FROM availability_samples
GROUP BY 1, 2;

-- Rol de solo lectura para el backend / agente IA (ejecutar como owner si se desea)
-- CREATE ROLE dashboard_ro LOGIN PASSWORD '...';
-- GRANT USAGE ON SCHEMA public TO dashboard_ro;
-- GRANT SELECT ON ALL TABLES IN SCHEMA public TO dashboard_ro;

-- Supabase expone `public` vía Data API (PostgREST). RLS activado sin políticas = sin acceso
-- para los roles anon/authenticated; el backend usa el rol postgres (bypass RLS) en solo lectura.
ALTER TABLE import_files            ENABLE ROW LEVEL SECURITY;
ALTER TABLE availability_samples    ENABLE ROW LEVEL SECURITY;
ALTER TABLE availability_incidents  ENABLE ROW LEVEL SECURITY;
ALTER VIEW  v_hourly SET (security_invoker = true);
