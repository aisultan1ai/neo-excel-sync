"""Мониторинг сделок: настройки, исключённые счета, алерты, запуски проверок,
снимки балансов / параметров инструментов и кеш эталонных (EOD) цен."""
from __future__ import annotations

import copy
import logging
from datetime import date, datetime

from psycopg2.extras import RealDictCursor, execute_values

from core.database import get_db, to_jsonb

log = logging.getLogger(__name__)

# Пороги по категориям Unity (FX, FU, EQ, BO, OP, CFD, CASH): допустимое отклонение цены сделки
# от рынка в % (и от EOD Unity, и от медианы других сделок). Ошибки, ради которых всё затевается,
# — это разы и порядки (100 → 1), поэтому пороги умышленно широкие.
DEFAULT_SETTINGS: dict = {
    "enabled": False,
    "chat_id": "",
    "run_time": "09:00",            # локальное время ежедневной проверки
    "tz_offset_hours": 5,           # Казахстан — UTC+5
    "skip_weekends": False,
    "lookback_days": 2,             # сколько прошедших дней проверять каждый раз
    "intraday_interval_min": 0,     # 0 = выкл; иначе проверка сделок текущего дня каждые N минут
    "unity_user_id": None,          # чьи настройки Unity API использует фоновая проверка
    "show_client_names": False,     # имена клиентов в сообщениях Telegram
    "send_empty_summary": True,     # слать сводку, даже если аномалий нет
    "max_alerts_in_telegram": 40,

    "checks": {
        "price": True,              # цена против рынка (EOD Unity + медиана других сделок)
        "eod_jump": True,           # скачок эталонной цены день-к-дню
        "amount_mismatch": True,    # сумма ≠ количество × цена
        "invalid": True,            # цена или количество ≤ 0
        "commission": True,         # отрицательная комиссия
        "instrument_changed": True,
        "balance_jump": True,
        "transfer": True,           # переводы между счетами (транзакции TRANSFER)
        "net_commission": True,     # net commission (комиссия клиента − комиссия LP) по FU и др.
    },

    "price_dev_pct": {"default": 20, "FX": 10, "EQ": 20, "BO": 10, "FU": 20, "CFD": 20, "OP": 60},
    "peer_min_trades": 3,           # минимум сделок, чтобы считать медиану цены
    "min_trade_amount": 100,        # сделки меньше (в валюте котировки) по цене и сумме не проверяются
    "eod_jump_pct": 40,
    "eod_jump_scope": "traded",     # traded = инструменты со сделками в окне; all = все инструменты брокера
    "amount_tolerance_pct": 3,
    "balance_jump_ratio": 3,
    "balance_jump_abs": 1_000_000,
    "balance_min": 10_000,
    "transfer_scope": "all",        # own = только между счетами одного клиента; all = все переводы
    "transfer_min_amount": 0,       # переводы меньше (в валюте перевода) не присылать
    "net_comm_categories": ["FU"],  # по каким категориям инструментов проверять net commission
    "net_comm_window_sec": 5,       # окно сопоставления сделки клиента со сделкой LP, секунд
    "net_comm_no_lp": True,         # сообщать, если сделка LP не найдена (тогда net = commission)
}

# Проверки прежней версии → новые ключи (чтобы выключенная пользователем проверка не включилась сама)
_LEGACY_CHECKS = {"price_vs_eod": "price", "qty": "invalid"}

DDL = [
    """CREATE TABLE IF NOT EXISTS tm_settings (
        id INTEGER PRIMARY KEY DEFAULT 1,
        data JSONB NOT NULL DEFAULT '{}'::jsonb,
        state JSONB NOT NULL DEFAULT '{}'::jsonb,
        updated_by TEXT,
        updated_at TIMESTAMPTZ DEFAULT NOW(),
        CONSTRAINT tm_settings_single CHECK (id = 1)
    )""",
    """CREATE TABLE IF NOT EXISTS tm_excluded_accounts (
        account_id BIGINT PRIMARY KEY,
        comment TEXT,
        created_by TEXT,
        created_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    """CREATE TABLE IF NOT EXISTS tm_runs (
        id SERIAL PRIMARY KEY,
        trigger TEXT NOT NULL,                 -- daily | intraday | manual
        started_by TEXT,
        date_from DATE,
        date_to DATE,
        status TEXT NOT NULL DEFAULT 'running', -- running | ok | error
        progress TEXT,
        stats JSONB DEFAULT '{}'::jsonb,
        error TEXT,
        report_file TEXT,
        notified BOOLEAN DEFAULT FALSE,
        started_at TIMESTAMPTZ DEFAULT NOW(),
        finished_at TIMESTAMPTZ
    )""",
    "CREATE INDEX IF NOT EXISTS idx_tm_runs_started ON tm_runs(started_at DESC)",
    """CREATE TABLE IF NOT EXISTS tm_alerts (
        id SERIAL PRIMARY KEY,
        alert_key TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'warning',
        account_id BIGINT,
        instrument_id BIGINT,
        ticker TEXT,
        trade_id TEXT,
        event_date DATE,
        title TEXT,
        message TEXT,
        details JSONB DEFAULT '{}'::jsonb,
        status TEXT NOT NULL DEFAULT 'new',     -- new | error (подтверждено) | ok (ложное)
        sent BOOLEAN NOT NULL DEFAULT FALSE,
        first_run_id INTEGER,
        last_run_id INTEGER,
        reviewed_by TEXT,
        reviewed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_tm_alerts_created ON tm_alerts(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_tm_alerts_event ON tm_alerts(event_date)",
    "CREATE INDEX IF NOT EXISTS idx_tm_alerts_last_run ON tm_alerts(last_run_id)",
    # второй счёт аномалии (счёт зачисления у перевода) — тоже учитывается при исключении счетов
    "ALTER TABLE tm_alerts ADD COLUMN IF NOT EXISTS counter_account_id BIGINT",
    # какие аномалии нашёл каждый запуск (у запуска свой полный список, даже если позже
    # их нашёл и другой запуск); удаление запуска удаляет только связи, сами аномалии остаются
    """CREATE TABLE IF NOT EXISTS tm_run_alerts (
        run_id INTEGER NOT NULL REFERENCES tm_runs(id) ON DELETE CASCADE,
        alert_id INTEGER NOT NULL REFERENCES tm_alerts(id) ON DELETE CASCADE,
        PRIMARY KEY (run_id, alert_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_tm_run_alerts_alert ON tm_run_alerts(alert_id)",
    """CREATE TABLE IF NOT EXISTS tm_balance_snapshots (
        snap_date DATE NOT NULL,
        account_id BIGINT NOT NULL,
        balance DOUBLE PRECISION,
        asset_id BIGINT,
        account_name TEXT,
        relation TEXT,
        PRIMARY KEY (snap_date, account_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_tm_bal_account ON tm_balance_snapshots(account_id, snap_date DESC)",
    """CREATE TABLE IF NOT EXISTS tm_instruments (
        instrument_id BIGINT PRIMARY KEY,
        ticker TEXT,
        data JSONB NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    """CREATE TABLE IF NOT EXISTS tm_eod_days (
        rate_date DATE PRIMARY KEY,
        count INTEGER NOT NULL DEFAULT 0,
        fetched_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    """CREATE TABLE IF NOT EXISTS tm_eod_rates (
        rate_date DATE NOT NULL,
        instrument_id BIGINT NOT NULL,
        rate DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (rate_date, instrument_id)
    )""",
    # цены сделок по дням (медиана по инструменту) — эталон на случай, когда Unity не отдаёт EOD
    """CREATE TABLE IF NOT EXISTS tm_trade_price_days (
        trade_date DATE PRIMARY KEY,
        count INTEGER NOT NULL DEFAULT 0,
        saved_at TIMESTAMPTZ DEFAULT NOW()
    )""",
    """CREATE TABLE IF NOT EXISTS tm_trade_prices (
        trade_date DATE NOT NULL,
        instrument_id BIGINT NOT NULL,
        price DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (trade_date, instrument_id)
    )""",
]


def init_tables():
    with get_db() as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            for sql in DDL:
                cur.execute(sql)
            cur.execute("INSERT INTO tm_settings (id) VALUES (1) ON CONFLICT DO NOTHING")
            # аномалии запусков, удалённых до того, как удаление стало убирать и их
            n = delete_orphan_alerts(cur)
            if n:
                log.info("Trade monitor: удалено аномалий от удалённых запусков: %d", n)
    log.info("Trade monitor tables initialized.")


# ── Настройки ────────────────────────────────────────────────────────────────

def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def get_settings() -> dict:
    """Настройки поверх значений по умолчанию (новые ключи подхватываются автоматически)."""
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT data, updated_by, updated_at FROM tm_settings WHERE id = 1")
        row = cur.fetchone() or {}
    data = copy.deepcopy(row.get("data") or {})
    old_checks = data.get("checks") or {}
    for old, new in _LEGACY_CHECKS.items():
        if old in old_checks and new not in old_checks:
            old_checks[new] = old_checks[old]
    s = _merge(DEFAULT_SETTINGS, data)
    # только актуальные ключи: устаревшие пороги/проверки прежней версии в интерфейс не отдаём
    s = {k: s[k] for k in DEFAULT_SETTINGS}
    s["checks"] = {k: bool(s["checks"].get(k, v)) for k, v in DEFAULT_SETTINGS["checks"].items()}
    s["_updated_by"] = row.get("updated_by")
    s["_updated_at"] = row.get("updated_at")
    return s


def save_settings(patch: dict, username: str | None) -> dict:
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT data FROM tm_settings WHERE id = 1 FOR UPDATE")
            row = cur.fetchone() or {}
            data = _merge(row.get("data") or {}, patch)
            if "price_dev_pct" in patch:   # очищенный порог категории → значение по умолчанию
                data["price_dev_pct"] = patch["price_dev_pct"]
            cur.execute(
                """INSERT INTO tm_settings (id, data, updated_by, updated_at) VALUES (1, %s, %s, NOW())
                   ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data,
                       updated_by = EXCLUDED.updated_by, updated_at = NOW()""",
                (to_jsonb(data), username),
            )
        conn.commit()
    return get_settings()


def get_state() -> dict:
    """Служебное состояние планировщика (дата последнего ежедневного запуска и т.п.)."""
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT state FROM tm_settings WHERE id = 1")
        row = cur.fetchone()
    return (row[0] if row else None) or {}


def update_state(patch: dict) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE tm_settings SET state = COALESCE(state, '{}'::jsonb) || %s WHERE id = 1",
                        (to_jsonb(patch),))
        conn.commit()


def income_roles(account_ids: list[int]) -> dict[int, str]:
    """Роли счетов (client / provider), заданные вручную в разделе «Доходы»."""
    if not account_ids:
        return {}
    try:
        with get_db() as conn, conn.cursor() as cur:
            cur.execute("SELECT account_id, role FROM inc_accounts WHERE role IS NOT NULL AND account_id = ANY(%s)",
                        (list(account_ids),))
            return {int(a): r for a, r in cur.fetchall()}
    except Exception as e:  # noqa: BLE001 — таблицы «Доходов» может не быть
        log.warning("trade monitor: inc_accounts roles: %s", e)
        return {}


# ── Исключённые счета ────────────────────────────────────────────────────────

def list_excluded() -> list[dict]:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT e.account_id, e.comment, e.created_by, e.created_at, s.account_name, s.balance
            FROM tm_excluded_accounts e
            LEFT JOIN LATERAL (
                SELECT account_name, balance FROM tm_balance_snapshots b
                WHERE b.account_id = e.account_id ORDER BY snap_date DESC LIMIT 1
            ) s ON TRUE
            ORDER BY e.created_at DESC
        """)
        return [dict(r) for r in cur.fetchall()]


def excluded_ids() -> set[int]:
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT account_id FROM tm_excluded_accounts")
        return {int(r[0]) for r in cur.fetchall()}


def add_excluded(account_ids: list[int], comment: str | None, username: str) -> int:
    if not account_ids:
        return 0
    with get_db() as conn:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """INSERT INTO tm_excluded_accounts (account_id, comment, created_by) VALUES %s
                   ON CONFLICT (account_id) DO UPDATE SET comment = COALESCE(EXCLUDED.comment, tm_excluded_accounts.comment)""",
                [(a, comment, username) for a in account_ids],
            )
            n = cur.rowcount
        conn.commit()
    return n


def remove_excluded(account_id: int) -> bool:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tm_excluded_accounts WHERE account_id = %s", (account_id,))
            ok = cur.rowcount > 0
        conn.commit()
    return ok


# ── Запуски ──────────────────────────────────────────────────────────────────

_RUN_COLS = ("id, trigger, started_by, date_from, date_to, status, progress, stats, error, "
             "report_file IS NOT NULL AS has_report, notified, started_at, finished_at")


def create_run(trigger: str, date_from: date, date_to: date, started_by: str | None) -> int:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO tm_runs (trigger, started_by, date_from, date_to, progress)
                   VALUES (%s, %s, %s, %s, 'Запуск…') RETURNING id""",
                (trigger, started_by, date_from, date_to),
            )
            run_id = cur.fetchone()[0]
        conn.commit()
    return run_id


def update_run(run_id: int, **fields) -> None:
    if not fields:
        return
    cols, vals = [], []
    for k, v in fields.items():
        cols.append(f"{k} = %s")
        vals.append(to_jsonb(v) if k == "stats" else v)
    if fields.get("status") in ("ok", "error"):
        cols.append("finished_at = NOW()")
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE tm_runs SET {', '.join(cols)} WHERE id = %s", (*vals, run_id))
        conn.commit()


def get_run(run_id: int) -> dict | None:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT {_RUN_COLS} FROM tm_runs WHERE id = %s", (run_id,))
        row = cur.fetchone()
    return dict(row) if row else None


def get_run_report_file(run_id: int) -> str | None:
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT report_file FROM tm_runs WHERE id = %s", (run_id,))
        row = cur.fetchone()
    return row[0] if row else None


def list_runs(limit: int = 30) -> list[dict]:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT {_RUN_COLS} FROM tm_runs ORDER BY started_at DESC LIMIT %s", (limit,))
        return [dict(r) for r in cur.fetchall()]


def last_run(trigger: str | None = None) -> dict | None:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if trigger:
            cur.execute(f"SELECT {_RUN_COLS} FROM tm_runs WHERE trigger = %s ORDER BY started_at DESC LIMIT 1", (trigger,))
        else:
            cur.execute(f"SELECT {_RUN_COLS} FROM tm_runs ORDER BY started_at DESC LIMIT 1")
        row = cur.fetchone()
    return dict(row) if row else None


def fail_stale_runs(minutes: int = 120) -> None:
    """Запуски, которые «висят» дольше N минут (процесс упал/перезапущен) — помечаем ошибкой."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE tm_runs SET status = 'error', error = 'Прервано (перезапуск сервиса)', finished_at = NOW()
                   WHERE status = 'running' AND started_at < NOW() - (%s || ' minutes')::interval""",
                (str(minutes),),
            )
        conn.commit()


def report_files_older_than(days: int) -> list[tuple[int, str]]:
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, report_file FROM tm_runs
               WHERE report_file IS NOT NULL AND started_at < NOW() - (%s || ' days')::interval""",
            (str(days),),
        )
        return [(r[0], r[1]) for r in cur.fetchall()]


def clear_report_file(run_id: int) -> None:
    update_run(run_id, report_file=None)


# Аномалия «осиротела», если её не нашёл ни один оставшийся запуск: нет связи в tm_run_alerts
# и last_run_id (у запусков, сделанных до появления tm_run_alerts) не ведёт на существующий запуск.
_DELETE_ORPHAN_ALERTS = """
    DELETE FROM tm_alerts a
    WHERE NOT EXISTS (SELECT 1 FROM tm_run_alerts ra WHERE ra.alert_id = a.id)
      AND (a.last_run_id IS NULL OR NOT EXISTS (SELECT 1 FROM tm_runs r WHERE r.id = a.last_run_id))
"""


def delete_orphan_alerts(cur) -> int:
    cur.execute(_DELETE_ORPHAN_ALERTS)
    return cur.rowcount


def delete_runs(run_ids: list[int]) -> tuple[list[int], list[str], list[int], int]:
    """Удаляет завершённые запуски (выполняющиеся не трогает) вместе с найденными ими аномалиями.
    Аномалию, которую нашёл и другой, оставшийся запуск, не трогаем — она нужна в его результатах.
    Возвращает (удалённые id, имена их Excel-файлов, пропущенные как выполняющиеся, удалено аномалий)."""
    if not run_ids:
        return [], [], [], 0
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM tm_runs WHERE id = ANY(%s) AND status = 'running'", (list(run_ids),))
            busy = [r[0] for r in cur.fetchall()]
            cur.execute("DELETE FROM tm_runs WHERE id = ANY(%s) AND status <> 'running' RETURNING id, report_file",
                        (list(run_ids),))
            rows = cur.fetchall()
            ids = [r[0] for r in rows]
            alerts_deleted = 0
            if ids:   # связи tm_run_alerts удалились каскадно; ссылки на удалённые запуски обнуляем
                cur.execute("UPDATE tm_alerts SET last_run_id = NULL WHERE last_run_id = ANY(%s)", (ids,))
                cur.execute("UPDATE tm_alerts SET first_run_id = NULL WHERE first_run_id = ANY(%s)", (ids,))
                alerts_deleted = delete_orphan_alerts(cur)
        conn.commit()
    return ids, [r[1] for r in rows if r[1]], busy, alerts_deleted


# ── Алерты ───────────────────────────────────────────────────────────────────

_ALERT_COLS = ("id, alert_key, kind, severity, account_id, counter_account_id, instrument_id, ticker, trade_id, event_date, "
               "title, message, details, status, sent, first_run_id, last_run_id, reviewed_by, reviewed_at, created_at")


def upsert_alerts(alerts: list[dict], run_id: int) -> list[dict]:
    """Сохраняет алерты; уже известные (тот же alert_key) только помечаются последним запуском.
    Возвращает все алерты запуска с флагом is_new."""
    if not alerts:
        return []
    rows = [(
        a["key"], a["kind"], a.get("severity", "warning"), a.get("account_id"), a.get("counter_account_id"),
        a.get("instrument_id"),
        a.get("ticker"), a.get("trade_id"), a.get("event_date"), a.get("title"), a.get("text"),
        to_jsonb(a.get("details") or {}), run_id, run_id,
    ) for a in alerts]
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            res = execute_values(
                cur,
                f"""INSERT INTO tm_alerts (alert_key, kind, severity, account_id, counter_account_id, instrument_id,
                        ticker, trade_id,
                        event_date, title, message, details, first_run_id, last_run_id)
                    VALUES %s
                    ON CONFLICT (alert_key) DO UPDATE SET last_run_id = EXCLUDED.last_run_id
                    RETURNING {_ALERT_COLS}, (xmax = 0) AS is_new""",
                rows, page_size=500, fetch=True,
            )
            execute_values(cur, "INSERT INTO tm_run_alerts (run_id, alert_id) VALUES %s ON CONFLICT DO NOTHING",
                           [(run_id, r["id"]) for r in res], page_size=1000)
        conn.commit()
    return [dict(r) for r in res]


def mark_sent(alert_ids: list[int]) -> None:
    if not alert_ids:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE tm_alerts SET sent = TRUE WHERE id = ANY(%s)", (alert_ids,))
        conn.commit()


_IS_EXCLUDED = ("(account_id IN (SELECT account_id FROM tm_excluded_accounts)"
                " OR counter_account_id IN (SELECT account_id FROM tm_excluded_accounts))")
_NOT_EXCLUDED = f"NOT COALESCE({_IS_EXCLUDED}, FALSE)"


def list_alerts(status=None, kind=None, severity=None, date_from=None, date_to=None,
                account_id=None, run_id=None, q=None, limit: int = 500,
                include_excluded: bool = False) -> dict:
    """Аномалии по фильтрам. По умолчанию без исключённых счетов — в том числе найденных
    до того, как счёт исключили (в БД они остаются и вернутся, если счёт вернуть в мониторинг)."""
    where, params = [], []
    if status:
        where.append("status = %s"); params.append(status)
    if kind:
        where.append("kind = %s"); params.append(kind)
    if severity:
        where.append("severity = %s"); params.append(severity)
    if date_from:
        where.append("event_date >= %s"); params.append(date_from)
    if date_to:
        where.append("event_date <= %s"); params.append(date_to)
    if account_id:
        where.append("(account_id = %s OR counter_account_id = %s)"); params += [account_id, account_id]
    if run_id:   # last_run_id — для запусков, сделанных до появления tm_run_alerts
        where.append("(id IN (SELECT alert_id FROM tm_run_alerts WHERE run_id = %s) OR last_run_id = %s)")
        params += [run_id, run_id]
    if q:
        where.append("(ticker ILIKE %s OR message ILIKE %s OR trade_id ILIKE %s OR account_id::text = %s"
                     " OR counter_account_id::text = %s)")
        like = f"%{q}%"
        params += [like, like, like, q.strip(), q.strip()]
    base_where = list(where)
    if not include_excluded:
        where.append(_NOT_EXCLUDED)
    w = f"WHERE {' AND '.join(where)}" if where else ""
    w_hidden = f"WHERE {' AND '.join(base_where + [_IS_EXCLUDED])}"
    status_where = "" if include_excluded else f"WHERE {_NOT_EXCLUDED}"
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT {_ALERT_COLS} FROM tm_alerts {w} ORDER BY created_at DESC, id DESC LIMIT %s",
                    (*params, limit))
        items = [dict(r) for r in cur.fetchall()]
        cur.execute(f"SELECT COUNT(*) AS total FROM tm_alerts {w}", params)
        total = cur.fetchone()["total"]
        cur.execute(f"SELECT COUNT(*) AS n FROM tm_alerts {w_hidden}", params)
        hidden_excluded = cur.fetchone()["n"]
        cur.execute(f"SELECT status, COUNT(*) AS n FROM tm_alerts {status_where} GROUP BY status")
        by_status = {r["status"]: r["n"] for r in cur.fetchall()}
    return {"items": items, "total": total, "by_status": by_status,
            "hidden_excluded": 0 if include_excluded else hidden_excluded}


def set_alert_status(alert_id: int, status: str, username: str) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""UPDATE tm_alerts SET status = %s, reviewed_by = %s, reviewed_at = NOW()
                    WHERE id = %s RETURNING {_ALERT_COLS}""",
                (status, username, alert_id),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row) if row else None


# ── Балансы ──────────────────────────────────────────────────────────────────

def save_balance_snapshot(snap_date: date, accounts: list[dict]) -> int:
    rows = [(snap_date, a["account_id"], a.get("balance"), a.get("asset_id"), a.get("name"), a.get("relation"))
            for a in accounts if a.get("account_id") is not None]
    if not rows:
        return 0
    with get_db() as conn:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """INSERT INTO tm_balance_snapshots (snap_date, account_id, balance, asset_id, account_name, relation)
                   VALUES %s ON CONFLICT (snap_date, account_id) DO UPDATE SET
                     balance = EXCLUDED.balance, asset_id = EXCLUDED.asset_id,
                     account_name = EXCLUDED.account_name, relation = EXCLUDED.relation""",
                rows, page_size=1000,
            )
        conn.commit()
    return len(rows)


def balance_pairs(date_from: date, date_to: date) -> list[dict]:
    """Для каждого снимка в [date_from, date_to] — предыдущий снимок того же счёта."""
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT c.account_id, c.snap_date, c.balance, c.asset_id, c.account_name,
                   p.snap_date AS prev_date, p.balance AS prev_balance
            FROM tm_balance_snapshots c
            JOIN LATERAL (
                SELECT snap_date, balance FROM tm_balance_snapshots p
                WHERE p.account_id = c.account_id AND p.snap_date < c.snap_date
                ORDER BY p.snap_date DESC LIMIT 1
            ) p ON TRUE
            WHERE c.snap_date BETWEEN %s AND %s
        """, (date_from, date_to))
        return [dict(r) for r in cur.fetchall()]


def latest_balances() -> dict[int, dict]:
    """{account_id: {balance, name, asset_id, snap_date}} по последнему снимку."""
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT DISTINCT ON (account_id) account_id, balance, account_name, asset_id, snap_date
            FROM tm_balance_snapshots ORDER BY account_id, snap_date DESC
        """)
        return {int(r["account_id"]): dict(r) for r in cur.fetchall()}


def search_accounts(q: str | None, limit: int = 50) -> list[dict]:
    q = (q or "").strip()
    where, params = "", []
    if q:
        where = "WHERE account_id::text LIKE %s OR account_name ILIKE %s"
        params = [f"%{q}%", f"%{q}%"]
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"""
            SELECT * FROM (
                SELECT DISTINCT ON (account_id) account_id, account_name, balance, asset_id, relation, snap_date
                FROM tm_balance_snapshots ORDER BY account_id, snap_date DESC
            ) t
            {where}
            ORDER BY balance DESC NULLS LAST LIMIT %s
        """, (*params, limit))
        return [dict(r) for r in cur.fetchall()]


# ── Инструменты ──────────────────────────────────────────────────────────────

def get_instrument_snapshots(ids: list[int] | None = None) -> dict[int, dict]:
    with get_db() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if ids is None:
            cur.execute("SELECT instrument_id, data FROM tm_instruments")
        else:
            cur.execute("SELECT instrument_id, data FROM tm_instruments WHERE instrument_id = ANY(%s)", (list(ids),))
        return {int(r["instrument_id"]): r["data"] for r in cur.fetchall()}


def save_instrument_snapshots(details: dict[int, dict]) -> None:
    if not details:
        return
    rows = [(int(iid), d.get("ticker"), to_jsonb(d)) for iid, d in details.items()]
    with get_db() as conn:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """INSERT INTO tm_instruments (instrument_id, ticker, data) VALUES %s
                   ON CONFLICT (instrument_id) DO UPDATE SET ticker = EXCLUDED.ticker,
                     data = EXCLUDED.data, updated_at = NOW()""",
                rows, page_size=500,
            )
        conn.commit()


# ── Кеш EOD-цен ──────────────────────────────────────────────────────────────

def cached_eod_days(dates: list[date]) -> dict[date, datetime]:
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT rate_date, fetched_at FROM tm_eod_days WHERE rate_date = ANY(%s)", (list(dates),))
        return {r[0]: r[1] for r in cur.fetchall()}


def load_eod(dates: list[date]) -> dict[date, dict[int, float]]:
    out: dict[date, dict[int, float]] = {d: {} for d in dates}
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT rate_date, instrument_id, rate FROM tm_eod_rates WHERE rate_date = ANY(%s)", (list(dates),))
        for d, iid, rate in cur.fetchall():
            out.setdefault(d, {})[int(iid)] = float(rate)
    return out


def save_eod(rate_date: date, rates: dict[int, float]) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tm_eod_rates WHERE rate_date = %s", (rate_date,))
            if rates:
                execute_values(cur, "INSERT INTO tm_eod_rates (rate_date, instrument_id, rate) VALUES %s",
                               [(rate_date, iid, r) for iid, r in rates.items()], page_size=2000)
            cur.execute(
                """INSERT INTO tm_eod_days (rate_date, count, fetched_at) VALUES (%s, %s, NOW())
                   ON CONFLICT (rate_date) DO UPDATE SET count = EXCLUDED.count, fetched_at = NOW()""",
                (rate_date, len(rates)),
            )
        conn.commit()


# ── Цены сделок по дням ──────────────────────────────────────────────────────

def load_trade_prices(dates: list[date]) -> dict[date, dict[int, float]]:
    """{дата: {instrument_id: медиана}} — только дни, которые уже сохранены (в т.ч. пустые)."""
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT trade_date FROM tm_trade_price_days WHERE trade_date = ANY(%s)", (list(dates),))
        out: dict[date, dict[int, float]] = {r[0]: {} for r in cur.fetchall()}
        cur.execute("SELECT trade_date, instrument_id, price FROM tm_trade_prices WHERE trade_date = ANY(%s)",
                    (list(out),))
        for d, iid, price in cur.fetchall():
            out[d][int(iid)] = float(price)
    return out


def save_trade_prices(trade_date: date, prices: dict[int, float]) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tm_trade_prices WHERE trade_date = %s", (trade_date,))
            if prices:
                execute_values(cur, "INSERT INTO tm_trade_prices (trade_date, instrument_id, price) VALUES %s",
                               [(trade_date, iid, p) for iid, p in prices.items()], page_size=2000)
            cur.execute(
                """INSERT INTO tm_trade_price_days (trade_date, count, saved_at) VALUES (%s, %s, NOW())
                   ON CONFLICT (trade_date) DO UPDATE SET count = EXCLUDED.count, saved_at = NOW()""",
                (trade_date, len(prices)),
            )
        conn.commit()
