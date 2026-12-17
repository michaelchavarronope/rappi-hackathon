# Rappi AI-Powered Dashboard — Disponibilidad de tiendas

Dashboard de analítica operacional + **AI Data Analyst Agent** (LLM con tool calling) sobre los 201 CSV de monitoreo sintético de tiendas visibles.

- **Dashboard:** https://rappi-availability-web.vercel.app
- **API:** https://rappi-availability-api.vercel.app/api/health
- **Repositorio:** https://github.com/michaelchavarronope/rappi-hackathon

| Componente | Tecnología | Despliegue |
|---|---|---|
| Frontend | React 19 · Vite · TypeScript · Tailwind v4 · Recharts | Vercel |
| Backend | Python 3.12 · FastAPI · Pydantic · psycopg2 (SQL parametrizado) | Vercel (Python runtime) |
| Datos | Polars (ETL por archivo) → PostgreSQL | Supabase |
| IA | Gemini 2.5 Flash (API compatible OpenAI) · tool calling · 5 herramientas; Claude opcional; analista local como respaldo | Vercel (backend) |

## Arquitectura (monolito modular)

```
CSV (201) ──► etl/transform.py (Polars) ──► etl/output/*.parquet + report.json
                                              │
                                   etl/load.py (lotes 5k, idempotente, verifica conteos)
                                              ▼
                                   Supabase PostgreSQL  (db/schema.sql)
                                              ▲  transacciones READ ONLY + statement_timeout
                                   backend/app/queries.py  ← contrato único de consultas
                                     ▲                       ▲
                 backend/app/main.py (REST)        backend/app/agent.py (Claude + tools)
                                     ▲                       ▲
                          frontend (React) ── KPIs, gráficas, filtros, chat ──┘
```

## Qué contienen realmente los datos (inspección)

- Cada CSV tiene **una sola serie** en formato ancho: `Plot name=NOW`, `metric=synthetic_monitoring_visible_stores`, y una columna por timestamp (cada **10 s**, GMT-0500).
- Los archivos tienen entre 45 y 367 columnas y **se solapan** entre sí.
- **No hay identificador de tienda ni estado online/offline por tienda**: el valor es el número agregado de tiendas visibles. El dashboard no inventa esa dimensión; lo explica y rankea **períodos**.

## Procesamiento de los 201 CSV

1. Extracción del ZIP (se ignoran los artefactos `__MACOSX/._*`). Los originales no se modifican.
2. Validación por archivo (header, métrica, timestamps parseables, valores numéricos ≥ 0) con registro de errores en `import_files` (sha256, nº de puntos, rango).
3. Conversión a formato largo, archivo por archivo (sin cargar todo en memoria cruda).
4. **Deduplicación** por `(metric, ts)`: mismo instante de la misma métrica = misma medición. Si hay conflicto de valor, gana el archivo más reciente.
5. Carga por lotes con `ON CONFLICT DO NOTHING` (PK `(metric, ts)`), así que reimportar no duplica. Al final verifica `COUNT(*)` en BD contra el parquet.

| Métrica | Valor |
|---|---|
| Archivos procesados / con error | 201 / 0 |
| Celdas leídas / inválidas | 69,128 / 0 |
| Duplicados eliminados (solapamiento) | 1,987 (0 conflictos de valor) |
| **Muestras finales en BD** | **67,141** |
| Rango | 2026-02-01 06:11:20 → 2026-02-11 15:00:00 (hora Colombia) |

### Modelo de datos (`db/schema.sql`)

- `import_files`: trazabilidad por archivo.
- `availability_samples(metric, ts, visible_stores, state, source_file)`: serie normalizada, con índice por `ts`.
- `availability_incidents`: eventos de caída derivados, con duración.
- `v_hourly`: agregado horario.

### Definiciones (defendibles y documentadas)

- **Evento de indisponibilidad (caída)**: el valor cae **≥ 10 %** respecto a la mediana de los 30 puntos previos (5 min) dentro de un segmento continuo. Termina cuando vuelve al **95 %** del nivel previo.
  - El umbral se eligió mirando las variaciones 10 s a 10 s en horario diurno: el percentil 0.01 es −3.8 % y no hay ningún paso de −5 %. Entre 5 % y 10 % el conteo de eventos cae de 12 a 5, que es ruido de la rampa; desde 10 % hacia arriba es estable.
- **Duración offline**: sí se puede calcular, porque la serie es continua cada 10 s. Si no hay recuperación observada queda `NULL`.
- **Disponibilidad %** = % de muestras fuera de eventos de caída.
- **Corte nocturno** (`window_end`): cada noche el valor baja hasta ~0 a las 00:06 y no hay datos hasta las 06:11. Se registra, pero **no** se cuenta como caída, porque no se puede distinguir del fin de la ventana de monitoreo.

Resultado: **5 caídas reales**, todas recuperadas. Duración media 20.4 min. La peor fue el 10-feb a las 15:24, con −72 %, ~4.13 M tiendas perdidas y 79 min. Disponibilidad global: 99.09 %.

## Backend (FastAPI)

| Endpoint | Descripción |
|---|---|
| `GET /api/health` | Estado y conexión a BD |
| `GET /api/meta` | Rango de datos y archivos importados |
| `GET /api/dashboard/summary` | KPIs + distribución de estados (`start_date`, `end_date`, `state`) |
| `GET /api/dashboard/trends` | Serie por `hour`/`day` + perfil por hora del día |
| `GET /api/dashboard/top-stores` | Ranking de **períodos** con más interrupciones (`store_level_available: false`) |
| `GET /api/dashboard/events` | Historial de caídas paginado (`page`, `page_size ≤ 100`, `sort`) |
| `POST /api/chat` | Agente IA |

Todas las consultas pasan por `queries.py`: SQL parametrizado, transacción `READ ONLY`, `statement_timeout` y límites de filas. CORS se configura con `CORS_ORIGINS` / `CORS_ORIGIN_REGEX`.

## IA: AI Data Analyst Agent (tool calling)

`/api/chat` elige el motor según las credenciales disponibles; todos usan **las mismas herramientas y validación**:

1. **Claude** (`ANTHROPIC_API_KEY`) — tool calling nativo.
2. **LLM compatible OpenAI** (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`) — **motor en producción: Gemini 2.5 Flash** vía `generativelanguage.googleapis.com/v1beta/openai`; también sirve Groq u OpenRouter. Reintenta ante 429/5xx.
3. **Analista semántico local** (sin API key) — interpreta intención y fechas en español ("del 8 al 10 de febrero", "última semana", "A vs B"), elige la herramienta, la ejecuta y redacta la respuesta solo con las cifras devueltas. También es el *fallback* si el LLM falla.

Flujo: pregunta → Claude elige herramienta → FastAPI valida los argumentos (Pydantic) y ejecuta funciones de `queries.py` → los resultados vuelven al modelo → respuesta en markdown con cifras → React la muestra y **sincroniza los filtros** del dashboard con el período consultado.

| Herramienta | Uso |
|---|---|
| `get_availability` | % disponibilidad, muestras, distribución de estados |
| `get_stores` | Nivel de tiendas visibles (actual, pico, promedio, mínimo); declara que no hay datos por tienda |
| `get_downtime` | Ranking de períodos y eventos de caída con duración |
| `get_trends` | Evolución por hora/día y perfil por hora del día |
| `compare_periods` | Comparación A vs B con deltas |

Seguridad: no se acepta SQL del usuario, solo consultas de lectura; los argumentos se validan con enums, fechas y límites; máximo 6 iteraciones de herramienta y 60 s; el system prompt le exige no inventar cifras y avisar si no hay datos. No se usa RAG ni embeddings, porque los datos son estructurados y SQL basta.

## Ejecutar en local

```bash
# 1) ETL
pip install -r etl/requirements.txt
python etl/transform.py            # lee data/raw/*.csv
python etl/load.py                 # usa DATABASE_URL (backend/.env)

# 2) API
cd backend && pip install -r requirements.txt
cp .env.example .env               # DATABASE_URL, ANTHROPIC_API_KEY
uvicorn app.main:app --reload --port 8000
python -m pytest                   # tests del agente

# 3) Frontend
cd frontend && npm install
VITE_API_URL=http://localhost:8000 npm run dev
```

## Despliegue

- Supabase: proyecto en `us-west-2`, conexión por Session pooler; RLS activado (Data API anónima bloqueada).
- Backend: proyecto Vercel `rappi-availability-api` (preset FastAPI, `backend/index.py`). Variables: `DATABASE_URL`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `CORS_ORIGIN_REGEX`, `DB_POOL_MAX`.
- Frontend: proyecto Vercel `rappi-availability-web` con `VITE_API_URL`.
- Se usó Vercel para el backend en lugar de Railway para operar una sola plataforma; `backend/railway.json` queda listo si se prefiere Railway.

## Limitaciones conocidas

- No hay dimensión de tienda en la fuente, así que no existe filtro ni ranking por tienda individual (el filtro aparece deshabilitado y explicado).
- El significado exacto del valor (millones de "tiendas visibles") es el de la métrica exportada; no se reescala.
- Entre ~00:06 y ~06:11 no hay datos: esas horas no se cuentan como disponibles ni como indisponibles.
- La detección de caídas depende del umbral (10 %); la sensibilidad está documentada arriba.
- El chat con LLM tarda ~8–30 s (varias llamadas modelo↔herramienta); si Gemini está saturado responde el analista local.
