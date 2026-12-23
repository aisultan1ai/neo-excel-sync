import logging
import re
import threading
import time
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)


def _call(
    endpoint: str,
    base_url: str,
    auth_token: str,
    account_id: int,
    asset_id: int,
    amount: float,
    netting_date: str,
    real_account_id: int,
    comment: str = "",
    internal_comment: str = "",
) -> dict:
    url = f"{base_url.rstrip('/')}{endpoint}"
    payload = {
        "accountId": account_id,
        "assetId": asset_id,
        "amount": amount,
        "nettingDate": netting_date,
        "comment": comment,
        "internalComment": internal_comment,
        "realAccountId": real_account_id,
    }
    resp = requests.post(
        url,
        json=payload,
        headers={"auth-token": auth_token, "Content-Type": "application/json"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def send_cashin(
    base_url: str, auth_token: str, account_id: int, asset_id: int,
    amount: float, netting_date: str, real_account_id: int,
    comment: str = "", internal_comment: str = "",
) -> dict:
    return _call("/api/v1/cashIn", base_url, auth_token, account_id, asset_id,
                 amount, netting_date, real_account_id, comment, internal_comment)


def send_cashout(
    base_url: str, auth_token: str, account_id: int, asset_id: int,
    amount: float, netting_date: str, real_account_id: int,
    comment: str = "", internal_comment: str = "",
) -> dict:
    return _call("/api/v1/cashOut", base_url, auth_token, account_id, asset_id,
                 amount, netting_date, real_account_id, comment, internal_comment)


# ── Чтение данных (позиции, сделки, инструменты) ──────────────────────────────

# Unity лимитирует запросы в «units» (x-limit-* заголовки). Стоимость запросов
# по диапазону дат (trades и т.п.) растёт с шириной диапазона, поэтому:
#  - запросы идут строго последовательно (общий лимит на токен),
#  - на 429 ждём x-limit-retry-after-ms и повторяем,
#  - сделки запрашиваем узкими окнами (TRADES_WINDOW_DAYS).

TRADES_WINDOW_DAYS = 90
_MAX_RETRIES = 6
_MAX_WAIT_S = 90          # дольше ждать не имеет смысла — исчерпан минутный/дневной лимит
_lock = threading.Lock()


class UnityRateLimitError(Exception):
    pass


def _retry_after_s(resp: requests.Response) -> float:
    raw = resp.headers.get("x-limit-retry-after-ms")
    if raw is None:
        m = re.search(r"retry after (\d+)\s*(?:ms|milliseconds)", resp.text or "", re.I)
        raw = m.group(1) if m else None
    try:
        return max(float(raw) / 1000, 0.2) if raw is not None else 1.0
    except ValueError:
        return 1.0


_day_usage: dict = {}       # токен → (израсходовано, лимит) за сутки, по заголовкам последнего ответа


def _note_limits(auth_token: str, resp: requests.Response) -> None:
    try:
        _day_usage[auth_token] = (int(resp.headers["x-limit-day-used"]), int(resp.headers["x-limit-day"]))
    except (KeyError, ValueError):
        pass


def day_usage(auth_token: str) -> tuple[int, int] | None:
    return _day_usage.get(auth_token)


def _raise_with_body(resp: requests.Response, endpoint: str) -> None:
    """Как raise_for_status, но с текстом ответа Unity (там объяснение причины, например для 412).
    URL с параметрами в сообщение не включаем — только эндпоинт."""
    if resp.status_code < 400:
        return
    body = (resp.text or "").strip().replace("\n", " ")[:300]
    raise requests.HTTPError(
        f"Unity {endpoint}: HTTP {resp.status_code} {resp.reason}" + (f" — {body}" if body else ""),
        response=resp,
    )


def _csv(values) -> str:
    """Массивы с explode:false передаются через запятую."""
    return ",".join(str(v) for v in values)


def _get(base_url: str, auth_token: str, endpoint: str, params) -> dict:
    url = f"{base_url.rstrip('/')}{endpoint}"
    headers = {"auth-token": auth_token} if auth_token else {}
    with _lock:
        for attempt in range(_MAX_RETRIES + 1):
            resp = requests.get(url, headers=headers, params=params, timeout=60)
            _note_limits(auth_token, resp)
            if resp.status_code != 429:
                _raise_with_body(resp, endpoint)
                return resp.json()
            wait = _retry_after_s(resp)
            if wait > _MAX_WAIT_S or attempt == _MAX_RETRIES:
                raise UnityRateLimitError(
                    f"Превышен лимит запросов Unity API, повторите через {int(wait) + 1} с "
                    f"({resp.text[:200]})"
                )
            log.info("Unity 429 на %s, жду %.1f с (попытка %d)", endpoint, wait, attempt + 1)
            time.sleep(wait)
    raise UnityRateLimitError("Превышен лимит запросов Unity API")


def get_accounts(base_url: str, auth_token: str, account_ids: list) -> dict:
    """{accountId(str): account} — нужен openDate счёта."""
    result: dict = {}
    ids = [int(a) for a in account_ids]
    for i in range(0, len(ids), 100):
        part = ids[i:i + 100]
        data = _get(base_url, auth_token, "/api/v1/accounts",
                    {"accountId": _csv(part), "offset": 0, "limit": len(part)}) or {}
        items = data.get("items") if isinstance(data, dict) else data
        for acc in items or []:
            result[str(acc.get("accountId"))] = acc
    return result


def get_account_positions(base_url: str, auth_token: str, account_id: str, currency: int) -> list:
    data = _get(base_url, auth_token, "/api/v1/accountPositions",
                {"accountId": account_id, "currency": currency})
    return (data or {}).get("positions") or []


def _date_windows(from_date: str, to_date: str, days: int):
    start, end = date.fromisoformat(from_date), date.fromisoformat(to_date)
    while start <= end:
        stop = min(start + timedelta(days=days - 1), end)
        yield start.isoformat(), stop.isoformat()
        start = stop + timedelta(days=1)


def get_trades(
    base_url: str, auth_token: str, account_id: str,
    from_date: str, to_date: str, trade_type: str = "DIRECT", page_size: int = 500,
) -> list:
    """Все сделки счёта за период: окнами по TRADES_WINDOW_DAYS, внутри — пагинация.

    Unity ограничивает limit значением 500 (больше — всё равно вернёт 500),
    поэтому offset двигаем на фактическое число полученных записей."""
    items: list = []
    for w_from, w_to in _date_windows(from_date, to_date, TRADES_WINDOW_DAYS):
        offset = 0
        while True:
            data = _get(base_url, auth_token, "/api/v1/trades", {
                "accountId": account_id,
                "tradeType": trade_type,
                "fromTradeDate": w_from,
                "toTradeDate": w_to,
                "dir": "ASC",
                "offset": offset,
                "limit": page_size,
            }) or {}
            page = data.get("items") or []
            items.extend(page)
            offset += len(page)
            total = data.get("total")
            if not page or (total is not None and offset >= total):
                break
    return items


def get_trades_page(
    base_url: str, auth_token: str, account_ids: list, from_date: str, to_date: str,
    offset: int, trade_type: str = "DIRECT", page_size: int = 500,
) -> tuple[list, int]:
    """Одна страница сделок по счетам: (сделки, всего за период)."""
    data = _get(base_url, auth_token, "/api/v1/trades", {
        "accountId": _csv(account_ids), "tradeType": trade_type,
        "fromTradeDate": from_date, "toTradeDate": to_date,
        "dir": "ASC", "offset": offset, "limit": page_size,
    }) or {}
    page = data.get("items") or []
    return page, int(data.get("total") or len(page))


def get_transactions_page(
    base_url: str, auth_token: str, account_ids: list, from_date: str, to_date: str,
    offset: int, transaction_types: tuple[str, ...], page_size: int = 500,
) -> tuple[list, int]:
    """Одна страница транзакций по счетам: (транзакции, всего за период)."""
    data = _get(base_url, auth_token, "/api/v1/transactions", {
        "accountId": _csv(account_ids), "transactionType": _csv(transaction_types),
        "from": from_date, "to": to_date, "dir": "ASC", "offset": offset, "limit": page_size,
    }) or {}
    page = data.get("items") or []
    return page, int(data.get("total") or len(page))


def get_instrument_details(base_url: str, auth_token: str, instrument_ids: list, chunk: int = 100) -> dict:
    """{instrumentId: details} для переданных ID."""
    result: dict = {}
    ids = sorted({int(i) for i in instrument_ids if i is not None})
    for i in range(0, len(ids), chunk):
        part = ids[i:i + chunk]
        data = _get(base_url, auth_token, "/api/v1/instrumentDetails",
                    {"instrumentId": _csv(part), "offset": 0, "limit": len(part)}) or {}
        for item in data.get("items") or []:
            result[item.get("id")] = item
    return result


# ── Мониторинг сделок: данные по всему брокеру ────────────────────────────────

def get_broker_trades(
    base_url: str, auth_token: str, from_date: str, to_date: str,
    trade_type: str = "DIRECT", page_size: int = 500,
) -> list:
    """Сделки ВСЕХ счетов брокера за период (без фильтра accountId).

    Стоимость запроса в Unity растёт с шириной диапазона дат, поэтому идём по одному дню."""
    items: list = []
    for day, _ in _date_windows(from_date, to_date, 1):
        offset = 0
        while True:
            data = _get(base_url, auth_token, "/api/v1/trades", {
                "tradeType": trade_type,
                "fromTradeDate": day,
                "toTradeDate": day,
                "dir": "ASC",
                "offset": offset,
                "limit": page_size,
            }) or {}
            page = data.get("items") or []
            items.extend(page)
            offset += len(page)
            total = data.get("total")
            if not page or (total is not None and offset >= total):
                break
    return items


def get_eod_rates(base_url: str, auth_token: str, on_date: str) -> dict:
    """{instrumentId: rate} — эталонные цены закрытия дня (End of day) из Unity."""
    data = _get(base_url, auth_token, "/api/v1/eodRates", {"date": on_date}) or {}
    items = data.get("items") if isinstance(data, dict) else data
    result: dict = {}
    for it in items or []:
        iid, rate = it.get("instrumentId"), it.get("rate")
        if iid is not None and rate is not None:
            result[int(iid)] = float(rate)
    return result


def get_all_accounts(base_url: str, auth_token: str, page_size: int = 500) -> list:
    """Все счета брокера (с полем balance) — постранично по 500."""
    items: list = []
    offset = 0
    while True:
        data = _get(base_url, auth_token, "/api/v1/accounts",
                    {"offset": offset, "limit": page_size, "dir": "ASC"}) or {}
        page = data.get("items") if isinstance(data, dict) else data
        page = page or []
        items.extend(page)
        offset += len(page)
        total = data.get("total") if isinstance(data, dict) else None
        if not page or len(page) < page_size or (total is not None and offset >= total):
            break
    return items


def get_balance_history(
    base_url: str, auth_token: str, account_id, asset_id, from_date: str, to_date: str,
) -> list:
    data = _get(base_url, auth_token, "/api/v1/balanceHistory", {
        "accountId": account_id, "assetId": asset_id, "from": from_date, "to": to_date,
    })
    return data if isinstance(data, list) else []


def get_broker_transactions(
    base_url: str, auth_token: str, from_date: str, to_date: str,
    transaction_types: tuple[str, ...] = ("TRANSFER",), page_size: int = 500,
) -> list:
    """Транзакции ВСЕХ счетов брокера за период по типам (например, переводы между счетами).

    Как и сделки, идём по одному дню: стоимость запроса в Unity растёт с шириной диапазона дат."""
    items: list = []
    for day, _ in _date_windows(from_date, to_date, 1):
        offset = 0
        while True:
            data = _get(base_url, auth_token, "/api/v1/transactions", {
                "transactionType": _csv(transaction_types),
                "from": day,
                "to": day,
                "dir": "ASC",
                "offset": offset,
                "limit": page_size,
            }) or {}
            page = data.get("items") or []
            items.extend(page)
            offset += len(page)
            total = data.get("total")
            if not page or (total is not None and offset >= total):
                break
    return items


def get_assets(base_url: str, auth_token: str, page_size: int = 500) -> dict:
    """{assetId: code} — коды активов (валют), в которых считаются суммы транзакций."""
    result: dict = {}
    offset = 0
    while True:
        data = _get(base_url, auth_token, "/api/v1/assets", {"offset": offset, "limit": page_size}) or {}
        page = data.get("assets") or data.get("items") or []
        for a in page:
            if a.get("id") is not None:
                result[int(a["id"])] = a.get("code") or str(a["id"])
        offset += len(page)
        total = data.get("total")
        if not page or len(page) < page_size or (total is not None and offset >= total):
            break
    return result
