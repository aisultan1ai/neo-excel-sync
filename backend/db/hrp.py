"""Риск и маржа (Hidden Road): настройки, замеры маржи, разрешённые активы."""
from __future__ import annotations

import copy
import logging

from psycopg2.extras import RealDictCursor

from core.database import get_db, to_jsonb

log = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict = {
    "enabled": False,
    "chat_id": "",            # пусто — та же группа, что у бота мониторинга сделок
    "interval_min": 5,
    "warn_pct": 80,           # использование маржи = требуемая маржа / equity
    "crit_pct": 90,
    "repeat_min": 60,         # напоминание, пока маржа выше критичного порога; 0 — не напоминать
    "stale_min": 180,         # предупредить, если Hidden Road давно не пересчитывал маржу; 0 — выкл
}

KEEP_MARGIN_DAYS = 365

DDL = [
    """CREATE TABLE IF NOT EXISTS hrp_settings (
        id INTEGER PRIMARY KEY DEFAULT 1,
        data JSONB NOT NULL DEFAULT '{}'::jsonb,
        state JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_by TEXT,
        updated_at TIMESTAMPTZ DEFAULT NOW(),
        CONSTRAINT hrp_settings_single CHECK (id = 1)
    )""",
    """CREATE TABLE IF NOT EXISTS hrp_margin (
        id SERIAL PRIMARY KEY,
        taken_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        equity DOUBLE PRECISION NOT NULL,
        margin_req DOUBLE PRECISION NOT NULL,
        excess DOUBLE PRECISION NOT NULL,
        nop DOUBLE PRECISION,
        source_time TIMESTAMPTZ                 -- когда показатели посчитал сам Hidden Road
    )""",
    "CREATE INDEX IF NOT EXISTS idx_hrp_margin_taken ON hrp_margin(taken_at DESC)",
    """CREATE TABLE IF NOT EXISTS hrp_permitted (
        id INTEGER PRIMARY KEY DEFAULT 1,
        assets JSONB NOT NULL,
        fetched_at TIMESTAMPTZ DEFAULT NOW(),
        CONSTRAINT hrp_permitted_single CHECK (id = 1)
    )""",
]


def init_tables() -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            for sql in DDL:
                cur.execute(sql)
            cur.execute("INSERT INTO hrp_settings (id) VALUES (1) ON CONFLICT DO NOTHING")
        conn.commit()


def _one(sql: str, params=()) -> dict | None:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row else None


# ── настройки / состояние ────────────────────────────────────────────────────

def get_settings() -> dict:
    row = _one("SELECT data, updated_by, updated_at FROM hrp_settings WHERE id = 1") or {}
    data = row.get("data") or {}
    s = {k: data.get(k, copy.deepcopy(v)) for k, v in DEFAULT_SETTINGS.items()}
    s["_updated_by"], s["_updated_at"] = row.get("updated_by"), row.get("updated_at")
    return s


def save_settings(patch: dict, username: str | None) -> dict:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""UPDATE hrp_settings SET data = data || %s, updated_by = %s, updated_at = NOW()
                           WHERE id = 1""", (to_jsonb(patch), username))
        conn.commit()
    return get_settings()


def get_state() -> dict:
    return (_one("SELECT state FROM hrp_settings WHERE id = 1") or {}).get("state") or {}


def update_state(patch: dict) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE hrp_settings SET state = state || %s WHERE id = 1", (to_jsonb(patch),))
        conn.commit()


# ── замеры маржи ─────────────────────────────────────────────────────────────

_MARGIN_COLS = "id, taken_at, equity, margin_req, excess, nop, source_time"


def add_margin(m: dict) -> dict:
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(f"""INSERT INTO hrp_margin (equity, margin_req, excess, nop, source_time)
                            VALUES (%s, %s, %s, %s, %s) RETURNING {_MARGIN_COLS}""",
                        (m["equity"], m["margin_req"], m["excess"], m.get("nop"), m.get("source_time")))
            row = dict(cur.fetchone())
            cur.execute("DELETE FROM hrp_margin WHERE taken_at < NOW() - make_interval(days => %s)",
                        (KEEP_MARGIN_DAYS,))
        conn.commit()
    return row


def latest_margin() -> dict | None:
    return _one(f"SELECT {_MARGIN_COLS} FROM hrp_margin ORDER BY taken_at DESC, id DESC LIMIT 1")


def margin_history(hours: int, points: int = 300) -> list[dict]:
    """Замеры за период. На длинном периоде из каждого интервала берём замер с наименьшим запасом —
    чтобы короткий провал маржи не потерялся при прореживании."""
    bucket = max(int(hours * 3600 / points), 1)
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""SELECT * FROM (
                            SELECT DISTINCT ON (FLOOR(EXTRACT(EPOCH FROM taken_at) / %s)) {_MARGIN_COLS}
                            FROM hrp_margin WHERE taken_at >= NOW() - make_interval(hours => %s)
                            ORDER BY FLOOR(EXTRACT(EPOCH FROM taken_at) / %s), excess ASC
                        ) x ORDER BY taken_at""", (bucket, hours, bucket))
        return [dict(r) for r in cur.fetchall()]


# ── разрешённые активы ───────────────────────────────────────────────────────

def save_permitted(assets: list[dict]) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO hrp_permitted (id, assets, fetched_at) VALUES (1, %s, NOW())
                           ON CONFLICT (id) DO UPDATE SET assets = EXCLUDED.assets, fetched_at = NOW()""",
                        (to_jsonb(assets),))
        conn.commit()


def get_permitted() -> dict | None:
    return _one("SELECT assets, fetched_at FROM hrp_permitted WHERE id = 1")
