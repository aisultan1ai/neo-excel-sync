"""Запуск проверки сделок: загрузка из Unity → правила → алерты в БД → Telegram → Excel.

Вызывается:
  * планировщиком (scheduler_worker.py → tick() раз в минуту): ежедневная проверка в заданное
    время и, если включено, внутридневные проверки каждые N минут;
  * вручную из интерфейса (start_manual) — в отдельном потоке backend-процесса.
Одновременно выполняется только одна проверка (pg advisory lock — общий для обоих процессов).
"""
from __future__ import annotations

import logging
import os
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import requests

from core.database import get_db_connection
from db import cashout as cashout_db
from db import trade_monitor as tm_db
from services import telegram, unity
from services.encryption import decrypt_value

from . import checks
from .excel import build_report

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "trade_monitor"
REPORT_KEEP_DAYS = 30
EOD_BACK_DAYS = 7              # сколько дней до начала периода грузим EOD, чтобы найти «предыдущую» цену
EOD_REFRESH_DAYS = 7           # EOD за последние N дней перечитываем из Unity (могли исправить)
EOD_SEARCH_DAYS = 45           # если за период нет ни одного EOD — насколько далеко искать последний закрытый день
HISTORY_DAYS = 7               # сколько дней до периода брать цены сделок, когда нет свежего EOD
MAX_BALANCE_DETAILS = 60       # лимит запросов balanceHistory за один запуск
MAX_MANUAL_DAYS = 31
_LOCK_ID = 5_380_777

TRIGGER_LABEL = {"daily": "ежедневная проверка", "intraday": "внутридневная проверка", "manual": "ручная проверка"}


class MonitorError(Exception):
    pass


# ── время / доступы ──────────────────────────────────────────────────────────

def local_now(cfg: dict) -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=float(cfg.get("tz_offset_hours") or 0))


def _parse_hhmm(s: str | None) -> dtime:
    try:
        h, m = str(s or "09:00").split(":")[:2]
        return dtime(int(h), int(m))
    except (ValueError, TypeError):
        return dtime(9, 0)


def unity_creds(cfg: dict, fallback_user_id: int | None = None) -> tuple[str, str]:
    """Доступ к Unity: env UNITY_BASE_URL/UNITY_AUTH_TOKEN → настройки Unity пользователя,
    указанного в мониторинге → настройки текущего пользователя (ручной запуск)."""
    env_url, env_token = os.getenv("UNITY_BASE_URL", "").strip(), os.getenv("UNITY_AUTH_TOKEN", "").strip()
    if env_url and env_token:
        return env_url.rstrip("/"), env_token
    for uid in (cfg.get("unity_user_id"), fallback_user_id):
        if not uid:
            continue
        c = cashout_db.get_unity_config(int(uid))
        if c.get("base_url") and c.get("auth_token_enc"):
            token = decrypt_value(c["auth_token_enc"])
            if token:
                return c["base_url"].rstrip("/"), token
    raise MonitorError("Unity API не настроен: укажите Base URL и токен в настройках Unity "
                       "(раздел «Остатки» → Настройки) и выберите их в настройках мониторинга")


@contextmanager
def _run_lock():
    conn = get_db_connection()
    if not conn:
        raise MonitorError("Нет подключения к БД")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK_ID,))
            got = cur.fetchone()[0]
        try:
            yield got
        finally:
            if got:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_ID,))
    finally:
        conn.close()


def _days(d_from: date, d_to: date) -> list[date]:
    return [d_from + timedelta(days=i) for i in range((d_to - d_from).days + 1)]


# ── загрузка данных ──────────────────────────────────────────────────────────

def _load_eod(base: str, token: str, dates: list[date], today: date
              ) -> tuple[dict[date, dict[int, float]], list[dict]]:
    """EOD по датам: из кеша БД; свежие (последние EOD_REFRESH_DAYS) и отсутствующие — из Unity.

    Если Unity не отдаёт EOD за конкретную дату (например, 412 — день ещё не закрыт / нет расчёта),
    проверка не падает: дата остаётся без эталона (сравнение пойдёт с ближайшим предыдущим днём),
    а причина возвращается во втором значении и попадает в результат запуска."""
    closed = [d for d in dates if d < today]
    cached = tm_db.cached_eod_days(closed)
    fresh_border = today - timedelta(days=EOD_REFRESH_DAYS)
    out = tm_db.load_eod([d for d in closed if d in cached and d < fresh_border])
    errors: list[dict] = []
    for d in dates:
        if d in out and out[d]:
            continue
        try:
            rates = unity.get_eod_rates(base, token, d.isoformat())
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else None
            if code in (401, 403):      # нет доступа к API — это общая проблема, а не одной даты
                raise
            body = ((e.response.text if e.response is not None else "") or "").strip().replace("\n", " ")
            log.warning("trade monitor: eodRates %s → HTTP %s %s", d, code, body[:300])
            errors.append({"date": d.isoformat(), "error": f"HTTP {code}" + (f": {body[:200]}" if body else "")})
            out[d] = {}
            continue                    # не кешируем — в следующий раз попробуем снова
        out[d] = rates
        if d < today and (rates or d < fresh_border):
            tm_db.save_eod(d, rates)
    return out, errors


def _find_last_closed(base: str, token: str, before: date, today: date) -> dict[date, dict[int, float]]:
    """Последний закрытый день раньше `before` (идём назад по одному дню, не дальше EOD_SEARCH_DAYS)."""
    for k in range(1, EOD_SEARCH_DAYS + 1):
        d = before - timedelta(days=k)
        found, errors = _load_eod(base, token, [d], today)
        if found.get(d):
            return {d: found[d]}
        if errors and not errors[0]["error"].startswith("HTTP 412"):
            break               # сбой API, а не «день не закрыт» — не долбим дальше
    return {}


def _eod_missing(eod_map: dict[date, dict[int, float]], d_from: date, d_to: date) -> bool:
    """Есть ли в периоде день, для которого нет свежего EOD (за предыдущие EOD_MAX_AGE_DAYS дней)."""
    ok = {d for d, r in eod_map.items() if r}
    return any(not any(d - timedelta(days=k) in ok for k in range(1, checks.EOD_MAX_AGE_DAYS + 1))
               for d in _days(d_from, d_to))


def _load_history(base: str, token: str, d_from: date, excluded: set[int], cfg: dict
                  ) -> tuple[dict[date, dict[int, float]], str | None]:
    """Цены сделок за HISTORY_DAYS дней до периода: из БД, недостающие дни — из Unity.
    Если догрузить не удалось, проверка продолжается с тем, что есть (причина — во втором значении)."""
    dates = _days(d_from - timedelta(days=HISTORY_DAYS), d_from - timedelta(days=1))
    out = tm_db.load_trade_prices(dates)
    for d in reversed(dates):
        if d in out:
            continue
        try:
            raw = unity.get_broker_trades(base, token, d.isoformat(), d.isoformat())
        except (requests.RequestException, unity.UnityRateLimitError) as e:
            log.warning("trade monitor: сделки прошлых дней %s: %s", d, e)
            return out, str(e)[:200]
        day = [t for t in raw if t.get("accountId") is None or int(t["accountId"]) not in excluded]
        out[d] = checks.daily_medians(day, cfg).get(d, {})
        tm_db.save_trade_prices(d, out[d])
    return out, None


def _ranges_txt(days: list[date]) -> str:
    """[23.11, 24.11, 25.11, 28.11] → «23.11–25.11, 28.11»"""
    parts: list[list[date]] = []
    for d in sorted(days):
        if parts and d - parts[-1][1] == timedelta(days=1):
            parts[-1][1] = d
        else:
            parts.append([d, d])
    f = lambda d: d.strftime("%d.%m")  # noqa: E731
    return ", ".join(f(x) if x == y else f"{f(x)}–{f(y)}" for x, y in parts)


def eod_warning(stats: dict) -> str | None:
    """Предупреждение о днях без эталонных цен (для Telegram и интерфейса)."""
    bad = stats.get("eod_unavailable") or []
    if not bad:
        return None
    bad_days = [date.fromisoformat(b["date"]) for b in bad]
    if stats.get("eod_last_closed") and not stats.get("eod_days_ok"):
        # последний закрытый день нашёлся раньше периода — между ними тоже ничего не закрыто
        bad_days = _days(date.fromisoformat(stats["eod_last_closed"]) + timedelta(days=1), max(bad_days))
    days = _ranges_txt(bad_days)
    not_closed = all("not closed" in b["error"] for b in bad)
    txt = (f"Unity ещё не закрыл дни {days}: эталонных цен (EOD) за них нет" if not_closed
           else f"Нет эталонных цен (EOD) за {days}")
    if stats.get("eod_last_closed"):
        txt += f"; последний закрытый день: {_ranges_txt([date.fromisoformat(stats['eod_last_closed'])])}"
    elif stats.get("eod_days_ok") == 0:
        txt += f"; закрытых дней не нашлось и за {EOD_SEARCH_DAYS} дней до этого"
    txt += "."
    if stats.get("history_used"):
        txt += " Грубые ошибки цены (в 3+ раза) проверены по ценам сделок за предыдущие дни."
    if stats.get("history_error"):
        txt += f" Цены предыдущих дней загружены не полностью: {stats['history_error']}."
    return txt


def _account_name(a: dict) -> str | None:
    name = a.get("name") or a.get("clientProfileName")
    if not name:
        fio = " ".join(x for x in (a.get("lastName"), a.get("firstName")) if x)
        name = fio or None
    return name


def _snapshot_balances(base: str, token: str, today: date) -> int:
    accs = unity.get_all_accounts(base, token)
    rows = [{
        "account_id": int(a["accountId"]), "balance": checks._f(a.get("balance")),
        "asset_id": a.get("assetId"), "name": _account_name(a), "relation": a.get("accountRelation"),
    } for a in accs if a.get("accountId") is not None]
    return tm_db.save_balance_snapshot(today, rows)


def _external_transfers(base, token, acc: int, asset_id, d_from: date, d_to: date) -> float | None:
    """Ввод/вывод средств по счёту за закрытые дни [d_from, d_to] (externalTransfers из balanceHistory)."""
    if asset_id is None or d_to < d_from:
        return None
    hist = unity.get_balance_history(base, token, acc, asset_id, d_from.isoformat(), d_to.isoformat())
    total = 0.0
    for day in hist:
        b = day.get("balance") or {}
        ext = checks._f(b.get("externalTransfers"))
        if ext is None:
            ext = (checks._f(b.get("cashIn")) or 0) - (checks._f(b.get("cashOut")) or 0)
        total += ext
    return total


# ── Telegram ─────────────────────────────────────────────────────────────────

_EMOJI = {"critical": "🔴", "warning": "🟡"}


def _alert_html(a: dict, cfg: dict, names: dict[int, dict]) -> str:
    esc = telegram.esc
    text = a.get("message") or ""
    acc = a.get("account_id")
    if acc and cfg.get("show_client_names"):
        name = (names.get(int(acc)) or {}).get("account_name")
        if name:
            text = text.replace(f"Счёт {acc}", f"Счёт {acc} ({name})", 1)
    d = a.get("details") or {}
    if a.get("kind") == "transfer" and cfg.get("show_client_names"):
        for acc_id, nm in ((a.get("account_id"), d.get("debit_name")), (a.get("counter_account_id"), d.get("credit_name"))):
            if acc_id and nm:
                text = text.replace(f"чёт {acc_id}", f"чёт {acc_id} ({nm})", 1)
    lines = [f"{_EMOJI.get(a.get('severity'), '⚪')} <b>{esc(a.get('title'))}</b>", esc(text)]
    if a.get("trade_id"):
        tt = str(d.get("transact_time") or a.get("event_date") or "").replace("T", " ").replace("Z", " UTC")
        lines.append(f"Сделка <code>{esc(a['trade_id'])}</code> · {esc(tt)}")
    elif d.get("transaction_id"):
        tt = str(d.get("time") or a.get("event_date") or "").replace("T", " ").replace("Z", " UTC")
        lines.append(f"Транзакция <code>{esc(d['transaction_id'])}</code> · {esc(tt)}")
    return "\n".join(lines)


def _period_txt(d_from: date, d_to: date) -> str:
    f = lambda d: d.strftime("%d.%m.%Y")  # noqa: E731
    return f(d_from) if d_from == d_to else f"{d_from.strftime('%d.%m')}–{f(d_to)}"


def _notify(cfg: dict, trigger: str, d_from: date, d_to: date, saved: list[dict], stats: dict,
            names: dict[int, dict]) -> tuple[bool, str | None]:
    chat_id = str(cfg.get("chat_id") or "").strip()
    if not chat_id or not telegram.is_configured():
        return False, "Telegram не настроен (Chat ID или TELEGRAM_BOT_TOKEN)"
    to_send = [a for a in saved if not a.get("sent") and a.get("status") == "new"]
    to_send.sort(key=lambda a: (0 if a.get("severity") == "critical" else 1, str(a.get("event_date") or "")))
    if not to_send and (trigger == "intraday" or not cfg.get("send_empty_summary", True)):
        return False, None

    crit = sum(1 for a in to_send if a.get("severity") == "critical")
    head = [f"📊 <b>Мониторинг сделок</b> · {_period_txt(d_from, d_to)} · {TRIGGER_LABEL.get(trigger, trigger)}",
            f"Сделок: {stats.get('trades', 0)} · инструментов: {stats.get('instruments', 0)}"
            + (f" · счетов: {stats['accounts']}" if stats.get("accounts") else "")
            + (f" · переводов: {stats['transfers']}" if stats.get("transfers") is not None else "")]
    if to_send:
        head.append(f"⚠️ Новых аномалий: <b>{len(to_send)}</b>" + (f" (критичных: <b>{crit}</b>)" if crit else ""))
    else:
        head.append("✅ Новых аномалий не найдено")
    warn = eod_warning(stats)
    if warn:
        head.append(f"⚠️ {telegram.esc(warn)}")

    limit = max(1, int(cfg.get("max_alerts_in_telegram") or 40))
    blocks = ["\n".join(head)] + [_alert_html(a, cfg, names) for a in to_send[:limit]]
    if len(to_send) > limit:
        blocks.append(f"…и ещё {len(to_send) - limit} — полный список в разделе «Мониторинг сделок».")
    try:
        telegram.send_message(chat_id, "\n\n".join(blocks))
    except telegram.TelegramError as e:
        log.warning("trade monitor: telegram error: %s", e)
        return False, str(e)
    tm_db.mark_sent([a["id"] for a in to_send[:limit]])
    return True, None


def notify_error(cfg: dict, trigger: str, err: str) -> None:
    chat_id = str(cfg.get("chat_id") or "").strip()
    if not chat_id or not telegram.is_configured():
        return
    try:
        telegram.send_message(chat_id, f"❗️ <b>Мониторинг сделок</b>: {TRIGGER_LABEL.get(trigger, trigger)} "
                                       f"не выполнена\n{telegram.esc(err[:500])}")
    except telegram.TelegramError as e:
        log.warning("trade monitor: telegram error (error notify): %s", e)


# ── основной сценарий ────────────────────────────────────────────────────────

def _execute(run_id: int, trigger: str, d_from: date, d_to: date, notify: bool, creds: tuple[str, str]) -> dict:
    cfg = tm_db.get_settings()
    base, token = creds
    today = local_now(cfg).date()
    on = cfg.get("checks") or {}
    progress = lambda txt: tm_db.update_run(run_id, progress=txt)  # noqa: E731

    excluded = tm_db.excluded_ids()

    # 1. балансы: снимок по всем счетам (только ежедневная проверка — это «утренний» срез)
    accounts_n = 0
    if trigger == "daily" and on.get("balance_jump", True):
        progress("Загрузка балансов счетов…")
        accounts_n = _snapshot_balances(base, token, today)
    balances = tm_db.latest_balances()

    # 2. сделки всех клиентов за период
    progress(f"Загрузка сделок за {_period_txt(d_from, d_to)}…")
    raw = unity.get_broker_trades(base, token, d_from.isoformat(), d_to.isoformat())
    trades = [t for t in raw if t.get("accountId") is None or int(t["accountId"]) not in excluded]
    traded_ids = {int(t["instrumentId"]) for t in trades if t.get("instrumentId") is not None}

    # 2б. переводы между счетами (транзакции TRANSFER) — кто, с какого счёта на какой, свой ли это счёт
    alerts: list[dict] = []
    transfer_rows: list[dict] = []
    transfers_n = None
    if on.get("transfer", True):
        progress(f"Загрузка переводов за {_period_txt(d_from, d_to)}…")
        txs = unity.get_broker_transactions(base, token, d_from.isoformat(), d_to.isoformat(), ("TRANSFER",))
        txs = [t for t in txs if not ({t.get("debitAccountId"), t.get("creditAccountId")} & excluded)]
        transfers_n = len(txs)
        if txs:
            acc_ids = {int(x) for t in txs for x in (t.get("debitAccountId"), t.get("creditAccountId")) if x is not None}
            progress(f"Счета переводов ({len(acc_ids)})…")
            accs = {int(k): v for k, v in unity.get_accounts(base, token, list(acc_ids)).items()}
            try:
                assets = unity.get_assets(base, token)
            except Exception as e:  # noqa: BLE001  — без кодов валют перевод всё равно покажем
                log.warning("trade monitor: assets: %s", e)
                assets = {}
            tr_alerts, transfer_rows = checks.check_transfers(txs, accs, assets, cfg)
            alerts += tr_alerts

    # 3. параметры инструментов (+ сравнение с прошлым снимком)
    progress(f"Параметры инструментов ({len(traded_ids)})…")
    watch_ids = set(traded_ids)
    if trigger != "intraday" and on.get("instrument_changed", True):
        watch_ids |= set(tm_db.get_instrument_snapshots().keys())
    old_instr = tm_db.get_instrument_snapshots(list(watch_ids))
    instruments = unity.get_instrument_details(base, token, list(watch_ids)) if watch_ids else {}
    instruments = {int(k): v for k, v in instruments.items() if k is not None}
    if trigger != "intraday":
        alerts += checks.check_instrument_changes(old_instr, instruments, cfg, today)
    tm_db.save_instrument_snapshots(instruments)

    # 4. эталонные цены (EOD): период + неделя до него, чтобы было с чем сравнить первый день
    #    (сегодняшний день ещё не может быть закрыт — его не запрашиваем)
    eod_dates = _days(d_from - timedelta(days=EOD_BACK_DAYS), min(d_to, today - timedelta(days=1)))
    progress(f"Эталонные цены EOD ({len(eod_dates)} дн.)…")
    eod_map, eod_errors = _load_eod(base, token, eod_dates, today)
    eod_days_ok = sum(1 for d in eod_dates if eod_map.get(d))
    if not eod_days_ok:
        progress("Поиск последнего закрытого дня в Unity…")
        eod_map.update(_find_last_closed(base, token, eod_dates[0], today))
    book = checks.EodBook(eod_map)

    #    нет свежего EOD → цены сделок за предыдущие дни. Цены самого периода сохраняем на будущее.
    history, history_error, history_used = {}, None, _eod_missing(eod_map, d_from, d_to)
    if history_used:
        progress("Цены сделок за предыдущие дни…")
        history, history_error = _load_history(base, token, d_from, excluded, cfg)
    period_prices = checks.daily_medians(trades, cfg)
    for d in _days(d_from, d_to):
        if d < today:
            tm_db.save_trade_prices(d, period_prices.get(d, {}))

    # 5. правила по сделкам
    progress(f"Проверка {len(trades)} сделок…")
    trade_alerts, rows = checks.check_trades(trades, instruments, book, cfg, history)
    alerts += trade_alerts

    # 5б. net commission по FU (и др. категориям): комиссия клиента − комиссия сделки LP
    if on.get("net_commission", True):
        cats = {str(c).upper() for c in (cfg.get("net_comm_categories") or [])}
        in_cats = [t for t in raw if t.get("accountId") is not None and t.get("instrumentId") is not None
                   and (instruments.get(int(t["instrumentId"])) or {}).get("category") in cats]
        if in_cats:
            progress(f"Net commission ({len(in_cats)} сделок)…")
            acc_ids = sorted({int(t["accountId"]) for t in in_cats})
            accs = {int(k): v for k, v in unity.get_accounts(base, token, acc_ids).items()}
            manual = tm_db.income_roles(acc_ids)
            roles = {a: checks.account_role(accs.get(a), manual.get(a)) for a in acc_ids}
            net_alerts, net_info = checks.check_net_commission(
                trades, in_cats, roles, instruments, cfg, {a: checks.account_label(v) for a, v in accs.items()})
            alerts += net_alerts
            for r in rows:
                extra = net_info.get(str(r.get("trade_id")))
                if extra:
                    r.update(extra)
                    if extra.get("net_reason"):
                        r["flags"] = list(r.get("flags") or []) + ["net_commission"]
            stats_net = {"net_checked": len(net_info), "net_providers": sum(1 for v in roles.values() if v == "provider")}
        else:
            stats_net = {"net_checked": 0}
    else:
        stats_net = {}

    eod_rows: list[dict] = []
    if trigger != "intraday":
        scope = None if cfg.get("eod_jump_scope") == "all" else traded_ids
        eod_alerts, eod_rows = checks.check_eod_jumps(
            book, [d for d in _days(d_from, d_to) if d < today], instruments, cfg, scope)
        alerts += eod_alerts

    # 6. балансы: изменение относительно прошлого снимка, за вычетом ввода/вывода
    if trigger != "intraday" and on.get("balance_jump", True):
        progress("Проверка балансов…")
        b_from, b_to = (today, today) if trigger == "daily" else (d_from, d_to + timedelta(days=1))
        detailed = 0
        for p in tm_db.balance_pairs(b_from, b_to):
            acc = int(p["account_id"])
            if acc in excluded or not checks.balance_candidate(p["prev_balance"], p["balance"], cfg):
                continue
            ext = None
            if detailed < MAX_BALANCE_DETAILS:
                detailed += 1
                try:
                    ext = _external_transfers(base, token, acc, p.get("asset_id"),
                                              p["prev_date"], p["snap_date"] - timedelta(days=1))
                except Exception as e:  # noqa: BLE001
                    log.warning("trade monitor: balanceHistory %s: %s", acc, e)
            a = checks.balance_alert(acc, p.get("account_name"), p["prev_date"], p["prev_balance"],
                                     p["snap_date"], p["balance"], ext, cfg)
            if a:
                alerts.append(a)

    # 7. сохранение, Telegram, Excel
    progress("Сохранение результатов…")
    saved = tm_db.upsert_alerts(alerts, run_id)
    new = [a for a in saved if a.get("is_new")]
    stats = {
        "trades": len(trades), "trades_excluded": len(raw) - len(trades),
        "instruments": len(traded_ids), "accounts": accounts_n or len(balances),
        "alerts": len(saved), "alerts_new": len(new),
        "critical": sum(1 for a in saved if a.get("severity") == "critical"),
        "by_kind": dict(Counter(a["kind"] for a in saved)),
    }
    if transfers_n is not None:
        stats["transfers"] = transfers_n
    stats.update(stats_net)
    if eod_errors:
        stats["eod_unavailable"] = eod_errors
        stats["eod_days_ok"] = eod_days_ok
        last = max((d for d, r in eod_map.items() if r), default=None)
        # «последний закрытый» — только если все более поздние дни Unity действительно не отдал
        if last and date.fromisoformat(eod_errors[-1]["date"]) > last:
            stats["eod_last_closed"] = last.isoformat()
        stats["history_used"] = history_used
        if history_error:
            stats["history_error"] = history_error
        stats["eod_warning"] = eod_warning(stats)

    notified, tg_err = False, None
    if notify:
        progress("Отправка в Telegram…")
        notified, tg_err = _notify(cfg, trigger, d_from, d_to, saved, stats, balances)
    if tg_err:
        stats["telegram_error"] = tg_err

    report_file = None
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        meta = {"Запуск": f"#{run_id} · {TRIGGER_LABEL.get(trigger, trigger)}",
                "Период сделок": f"{d_from} — {d_to}", "Сделок проверено": len(trades),
                "Переводов между счетами": "не проверялись" if transfers_n is None else transfers_n,
                "Исключено счетов": len(excluded), "Аномалий": len(saved), "Из них новых": len(new),
                "Сформирован (UTC)": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")}
        if stats.get("eod_last_closed"):
            meta["Последний закрытый день в Unity"] = stats["eod_last_closed"]
        for e in eod_errors:
            meta[f"Нет EOD за {e['date']}"] = e["error"]
        path = DATA_DIR / f"run_{run_id}.xlsx"
        path.write_bytes(build_report(rows, saved, eod_rows, balances, meta, transfer_rows))
        report_file = path.name
    except Exception:  # noqa: BLE001
        log.exception("trade monitor: excel report failed")

    tm_db.update_run(run_id, status="ok", progress=None, stats=stats, report_file=report_file, notified=notified)
    log.info("trade monitor run #%s (%s %s..%s): trades=%d alerts=%d new=%d",
             run_id, trigger, d_from, d_to, len(trades), len(saved), len(new))
    return stats


def execute(run_id: int, trigger: str, d_from: date, d_to: date, notify: bool, creds: tuple[str, str],
            lock_held: bool = False) -> None:
    """Выполнить созданный запуск, ошибки — в статус запуска (и в Telegram для фоновых)."""
    try:
        if lock_held:
            _execute(run_id, trigger, d_from, d_to, notify, creds)
            return
        with _run_lock() as got:
            if not got:
                raise MonitorError("Сейчас уже выполняется другая проверка — повторите через пару минут")
            _execute(run_id, trigger, d_from, d_to, notify, creds)
    except Exception as e:  # noqa: BLE001
        msg = str(e) if isinstance(e, (MonitorError, unity.UnityRateLimitError)) else f"{type(e).__name__}: {e}"
        log.exception("trade monitor run #%s failed", run_id)
        try:
            tm_db.update_run(run_id, status="error", progress=None, error=msg[:1000])
        except Exception:  # noqa: BLE001
            log.exception("trade monitor: cannot save run error")
        if trigger != "manual":
            notify_error(tm_db.get_settings(), trigger, msg)


def start_manual(d_from: date, d_to: date, notify: bool, username: str, user_id: int | None) -> int:
    if d_to < d_from:
        raise MonitorError("Дата «с» больше даты «по»")
    if (d_to - d_from).days + 1 > MAX_MANUAL_DAYS:
        raise MonitorError(f"Период проверки — не больше {MAX_MANUAL_DAYS} дней")
    cfg = tm_db.get_settings()
    if d_to > local_now(cfg).date():
        raise MonitorError("Дата «по» в будущем")
    creds = unity_creds(cfg, user_id)
    tm_db.fail_stale_runs()
    running = tm_db.last_run()
    if running and running.get("status") == "running":
        raise MonitorError("Сейчас уже выполняется проверка — дождитесь окончания")
    run_id = tm_db.create_run("manual", d_from, d_to, username)
    threading.Thread(target=execute, args=(run_id, "manual", d_from, d_to, notify, creds),
                     name=f"tm-run-{run_id}", daemon=True).start()
    return run_id


# ── планировщик ──────────────────────────────────────────────────────────────

def _cleanup_reports() -> None:
    for run_id, name in tm_db.report_files_older_than(REPORT_KEEP_DAYS):
        try:
            (DATA_DIR / name).unlink(missing_ok=True)
        except OSError:
            pass
        tm_db.clear_report_file(run_id)


def tick() -> None:
    """Вызывается раз в минуту из scheduler_worker."""
    try:
        tm_db.fail_stale_runs()
        cfg = tm_db.get_settings()
        if not cfg.get("enabled"):
            return
        now = local_now(cfg)
        today = now.date()
        run_at = _parse_hhmm(cfg.get("run_time"))
        if now.time() < run_at:
            return
        state = tm_db.get_state()

        if state.get("last_daily_date") != today.isoformat():
            if cfg.get("skip_weekends") and today.weekday() >= 5:
                tm_db.update_state({"last_daily_date": today.isoformat()})
                return
            lookback = min(max(int(cfg.get("lookback_days") or 2), 1), 7)
            d_to = today - timedelta(days=1)
            d_from = today - timedelta(days=lookback)
            last_to = state.get("last_daily_to")
            if last_to:   # после пропусков (выходные, простой) — догоняем, но не больше недели
                d_from = max(min(d_from, date.fromisoformat(last_to) + timedelta(days=1)), today - timedelta(days=7))
            run_id = _run_scheduled("daily", d_from, d_to, cfg, {"last_daily_date": today.isoformat()})
            run = tm_db.get_run(run_id) if run_id else None
            if run and run.get("status") == "ok":   # период закрыт — следующий запуск продолжит отсюда
                tm_db.update_state({"last_daily_to": d_to.isoformat()})
            _cleanup_reports()
            return

        interval = int(cfg.get("intraday_interval_min") or 0)
        if interval > 0:
            last = state.get("last_intraday_at")
            utc_now = datetime.now(timezone.utc)
            if not last or utc_now - datetime.fromisoformat(last) >= timedelta(minutes=interval):
                _run_scheduled("intraday", today, today, cfg, {"last_intraday_at": utc_now.isoformat()})
    except Exception:  # noqa: BLE001
        log.exception("trade monitor tick failed")


def _run_scheduled(trigger: str, d_from: date, d_to: date, cfg: dict, state_on_start: dict) -> int | None:
    with _run_lock() as got:
        if not got:
            log.info("trade monitor: %s skipped — другая проверка ещё идёт, повторю через минуту", trigger)
            return None
        tm_db.update_state(state_on_start)     # до запуска: при падении не крутимся в цикле повторов
        run_id = tm_db.create_run(trigger, d_from, d_to, "scheduler")
        try:
            creds = unity_creds(cfg)
        except MonitorError as e:
            tm_db.update_run(run_id, status="error", progress=None, error=str(e))
            notify_error(cfg, trigger, str(e))
            return run_id
        execute(run_id, trigger, d_from, d_to, True, creds, lock_held=True)
        return run_id
