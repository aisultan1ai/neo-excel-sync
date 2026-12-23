"""Выгрузка сделок по счёту: очередь и история заданий."""
from __future__ import annotations

from psycopg2.extras import RealDictCursor

from core.database import get_db

ACTIVE = ("queued", "running")

DDL = [
    """CREATE TABLE IF NOT EXISTS trade_exports (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL,
        account_ids TEXT NOT NULL,              -- через запятую
        account_names TEXT,
        date_from DATE NOT NULL,
        date_to DATE NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',  -- queued | running | done | partial | error | cancelled
        done_to DATE,                           -- по какую дату сделки уже выгружены
        rows_count INTEGER NOT NULL DEFAULT 0,
        file_name TEXT,
        file_size BIGINT,
        message TEXT,
        summary JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        finished_at TIMESTAMPTZ
    )""",
    "CREATE INDEX IF NOT EXISTS idx_trade_exports_user ON trade_exports(username, id DESC)",
]

_FIELDS = {"status", "done_to", "rows_count", "file_name", "file_size", "message", "summary"}


def init_tables() -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            for sql in DDL:
                cur.execute(sql)
        conn.commit()


def _rows(sql: str, params=()) -> list[dict]:
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]
        conn.commit()
    return rows


def create(username: str, account_ids: list[str], names: str | None, date_from, date_to) -> int:
    return _rows(
        """INSERT INTO trade_exports (username, account_ids, account_names, date_from, date_to)
           VALUES (%s, %s, %s, %s, %s) RETURNING id""",
        (username, ",".join(account_ids), names, date_from, date_to))[0]["id"]


def get(export_id: int, username: str) -> dict | None:
    rows = _rows("SELECT * FROM trade_exports WHERE id = %s AND username = %s", (export_id, username))
    return rows[0] if rows else None


def list_for(username: str, limit: int = 50) -> list[dict]:
    return _rows("SELECT * FROM trade_exports WHERE username = %s ORDER BY id DESC LIMIT %s", (username, limit))


def count_active(username: str) -> int:
    return _rows("SELECT COUNT(*) AS n FROM trade_exports WHERE username = %s AND status IN %s",
                 (username, ACTIVE))[0]["n"]


def update_active(export_id: int, **fields) -> bool:
    """Меняет задание, только пока оно активно. False — задание отменили (или его больше нет)."""
    assert fields and set(fields) <= _FIELDS
    finished = fields.get("status", "running") not in ACTIVE
    sets = ", ".join(f"{k} = %s" for k in fields) + (", finished_at = NOW()" if finished else "")
    return bool(_rows(f"UPDATE trade_exports SET {sets} WHERE id = %s AND status IN %s RETURNING id",
                      (*fields.values(), export_id, ACTIVE)))


def delete(export_id: int, username: str) -> bool:
    return bool(_rows("DELETE FROM trade_exports WHERE id = %s AND username = %s AND status NOT IN %s RETURNING id",
                      (export_id, username, ACTIVE)))


def fail_interrupted() -> None:
    """После перезапуска backend потоков выгрузки уже нет — незавершённые задания закрываем."""
    _rows("""UPDATE trade_exports SET status = 'error', finished_at = NOW(),
                    message = 'Выгрузка прервана перезапуском сервера — запустите её ещё раз'
             WHERE status IN %s RETURNING id""", (ACTIVE,))


def expire_files(days: int) -> list[str]:
    """Снимает ссылки на старые файлы и возвращает их имена."""
    return [r["name"] for r in _rows(
        """WITH old AS (SELECT id, file_name FROM trade_exports
                        WHERE file_name IS NOT NULL AND finished_at < NOW() - make_interval(days => %s))
           UPDATE trade_exports t SET file_name = NULL FROM old WHERE t.id = old.id
           RETURNING old.file_name AS name""", (days,))]
