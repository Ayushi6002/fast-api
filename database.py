"""PostgreSQL connection pooling wrapper preserving psycopg 3 semantics."""
import os
import threading

import psycopg
from psycopg.pq import TransactionStatus
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv

load_dotenv()

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def _reset_connection(conn: psycopg.Connection) -> None:
    """Clear transaction and session state so pooled connections never leak settings."""
    if conn.closed or conn.broken:
        return
    try:
        tx_status = conn.info.transaction_status
        if tx_status in (TransactionStatus.INTRANS, TransactionStatus.INERROR):
            conn.rollback()
        if conn.autocommit:
            conn.autocommit = False
        if conn.read_only:
            conn.read_only = False
        with conn.cursor() as cur:
            cur.execute("RESET ALL")
        if conn.info.transaction_status != TransactionStatus.IDLE:
            conn.rollback()
    except psycopg.Error:
        try:
            conn.close()
        except psycopg.Error:
            pass


class PooledConnection:
    """Wrapper around a pooled psycopg.Connection supporting existing close() callers."""

    def __init__(self, conn: psycopg.Connection, pool: ConnectionPool):
        self._conn = conn
        self._pool = pool
        self._returned = False

    @property
    def read_only(self):
        return self._conn.read_only

    @read_only.setter
    def read_only(self, value: bool) -> None:
        self._conn.read_only = value

    @property
    def autocommit(self):
        return self._conn.autocommit

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        self._conn.autocommit = value

    @property
    def closed(self) -> bool:
        return self._returned or self._conn.closed

    def close(self) -> None:
        if self._returned:
            return
        self._returned = True
        try:
            _reset_connection(self._conn)
        finally:
            self._pool.putconn(self._conn)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if not self._returned and not self._conn.closed and not self._conn.broken:
                if exc_type is not None:
                    self._conn.rollback()
                else:
                    self._conn.commit()
        finally:
            self.close()
        return False

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


def _build_conninfo() -> str:
    host = os.getenv("DB_HOST", "localhost")
    port = int(os.getenv("DB_PORT", "5432"))
    dbname = os.getenv("DB_NAME", "practice")
    user = os.getenv("DB_USER", "postgres")
    password = os.getenv("DB_PASSWORD")
    parts = [f"host={host}", f"port={port}", f"dbname={dbname}", f"user={user}"]
    if password is not None:
        parts.append(f"password={password}")
    return " ".join(parts)


def get_pool() -> ConnectionPool:
    """Return the lazily initialized module-level connection pool."""
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is None:
            min_size = int(os.getenv("DB_POOL_MIN_SIZE", "1"))
            max_size = int(os.getenv("DB_POOL_MAX_SIZE", "10"))
            timeout = float(os.getenv("DB_POOL_TIMEOUT", "10.0"))
            _pool = ConnectionPool(
                conninfo=_build_conninfo(),
                min_size=min_size,
                max_size=max_size,
                timeout=timeout,
                reset=_reset_connection,
                open=True,
            )
    return _pool


def get_connection() -> PooledConnection:
    """Check out a pooled connection preserving existing get_connection()/close() usage."""
    pool = get_pool()
    raw_conn = pool.getconn()
    return PooledConnection(raw_conn, pool)


def close_pool() -> None:
    """Close and reset the module-level connection pool (idempotent)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            try:
                _pool.close()
            finally:
                _pool = None
