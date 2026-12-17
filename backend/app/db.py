"""Conexión a PostgreSQL (Supabase): pool, transacciones de solo lectura y timeout."""
import os
import threading
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool

STATEMENT_TIMEOUT_MS = int(os.getenv("STATEMENT_TIMEOUT_MS", "8000"))
POOL_MAX = int(os.getenv("DB_POOL_MAX", "8"))
_pool: ThreadedConnectionPool | None = None
_slots = threading.BoundedSemaphore(POOL_MAX)  # espera en vez de fallar si el pool está lleno
_lock = threading.Lock()


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ThreadedConnectionPool(1, POOL_MAX, dsn=os.environ["DATABASE_URL"], connect_timeout=10,
                                           keepalives=1, keepalives_idle=30)
    return _pool


@contextmanager
def read_cursor():
    """Cursor en transacción READ ONLY con statement_timeout: ninguna consulta puede escribir."""
    pool = _get_pool()
    if not _slots.acquire(timeout=20):
        raise TimeoutError("Base de datos ocupada, intenta de nuevo")
    conn = pool.getconn()
    broken = False
    try:
        conn.set_session(readonly=True, autocommit=False)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout = %s", (STATEMENT_TIMEOUT_MS,))
            yield cur
        conn.rollback()
    except psycopg2.OperationalError:
        broken = True  # conexión caída: descartarla del pool
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn, close=broken)
        _slots.release()


def fetch_all(sql: str, params: dict | None = None) -> list[dict]:
    with read_cursor() as cur:
        cur.execute(sql, params or {})
        return [dict(r) for r in cur.fetchall()]


def fetch_one(sql: str, params: dict | None = None) -> dict | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None
