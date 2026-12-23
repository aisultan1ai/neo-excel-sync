"""Клиент Hidden Road (HRP) API: маржа счёта и разрешённые активы. Только чтение.

Доступ — OAuth 2.0 client_credentials: client_id / client_secret берутся только из переменных
окружения HRP_CLIENT_ID и HRP_CLIENT_SECRET, access_token живёт около двух часов и хранится в памяти.
Ни ключи, ни токен не попадают в логи и тексты ошибок."""
from __future__ import annotations

import logging
import math
import os
import threading
import time

import requests

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.hiddenroad.com"
DEFAULT_AUTH_URL = "https://auth.hiddenroad.com/oauth/token"
_TIMEOUT = 30
_REFRESH_BEFORE_S = 300      # токен обновляем за 5 минут до истечения
_MAX_RETRY_WAIT_S = 20

_lock = threading.Lock()
_token: dict = {"value": None, "until": 0.0}


class HrpError(Exception):
    pass


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def base_url() -> str:
    return _env("HRP_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def is_configured() -> bool:
    return bool(_env("HRP_CLIENT_ID") and _env("HRP_CLIENT_SECRET"))


def _request(method: str, url: str, what: str, **kw) -> requests.Response:
    """Запрос с ожиданием при 429. Текст исключений requests наружу не отдаём — только его тип."""
    for attempt in range(3):
        try:
            resp = requests.request(method, url, timeout=_TIMEOUT, **kw)
        except requests.RequestException as e:
            raise HrpError(f"Hidden Road: нет связи ({what}, {type(e).__name__})") from None
        if resp.status_code != 429 or attempt == 2:
            return resp
        try:
            wait = float(resp.headers.get("Retry-After") or 3)
        except ValueError:
            wait = 3.0
        time.sleep(min(max(wait, 1.0), _MAX_RETRY_WAIT_S))
    raise HrpError("Hidden Road: превышен лимит запросов")   # недостижимо, для полноты


def _json(resp: requests.Response, what: str):
    try:
        return resp.json()
    except ValueError:
        raise HrpError(f"Hidden Road: непонятный ответ ({what}, HTTP {resp.status_code})") from None


def _access_token(force: bool = False) -> str:
    if not is_configured():
        raise HrpError("Не заданы HRP_CLIENT_ID и HRP_CLIENT_SECRET в .env на сервере")
    with _lock:
        if not force and _token["value"] and time.monotonic() < _token["until"]:
            return _token["value"]
        resp = _request("POST", _env("HRP_AUTH_URL", DEFAULT_AUTH_URL), "получение токена", json={
            "client_id": _env("HRP_CLIENT_ID"), "client_secret": _env("HRP_CLIENT_SECRET"),
            "audience": f"{base_url()}/v0/", "grant_type": "client_credentials",
        })
        if resp.status_code in (400, 401, 403):
            raise HrpError(f"Hidden Road не принял ключи (HTTP {resp.status_code}): "
                           "проверьте HRP_CLIENT_ID и HRP_CLIENT_SECRET")
        if resp.status_code != 200:
            raise HrpError(f"Hidden Road: токен не выдан (HTTP {resp.status_code})")
        data = _json(resp, "получение токена")
        value = data.get("access_token") if isinstance(data, dict) else None
        if not value:
            raise HrpError("Hidden Road: в ответе нет access_token")
        try:
            ttl = float(data.get("expires_in") or 7200)
        except (TypeError, ValueError):
            ttl = 7200.0
        _token["value"] = value
        _token["until"] = time.monotonic() + max(ttl - _REFRESH_BEFORE_S, ttl / 2)
        return value


def _get(path: str):
    for attempt in range(2):
        token = _access_token(force=attempt > 0)
        resp = _request("GET", f"{base_url()}{path}", path, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code == 401 and attempt == 0:
            continue            # токен отозван раньше срока — берём новый и повторяем один раз
        break
    if resp.status_code in (401, 403):
        raise HrpError(f"Hidden Road: нет доступа к {path} (HTTP {resp.status_code}) — "
                       "проверьте права ключа (нужен riskmetrics)")
    if resp.status_code == 429:
        raise HrpError("Hidden Road: превышен лимит запросов, попробуйте позже")
    if resp.status_code != 200:
        raise HrpError(f"Hidden Road: {path} вернул HTTP {resp.status_code}")
    return _json(resp, path)


def num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def get_risk() -> dict:
    """{equity, margin_req, excess, nop, source_time} — суммы в USD.

    Суммы берём только из /metrics/risk: в примерах документации /metrics/risk/details отдаёт те же
    показатели в 1000 раз меньше (похоже, в тысячах USD). Из details нужна лишь nop_utilization."""
    data = _get("/v0/metrics/risk")
    data = data if isinstance(data, dict) else {}
    equity, req = num(data.get("equity_usd")), num(data.get("margin_requirement_usd"))
    if equity is None or req is None:
        raise HrpError("Hidden Road: в ответе нет equity_usd или margin_requirement_usd")
    excess = num(data.get("excess_margin_usd"))
    nop = None
    try:
        details = _get("/v0/metrics/risk/details")
        nop = num(details.get("nop_utilization")) if isinstance(details, dict) else None
    except HrpError as e:       # без NOP маржа всё равно полезна
        log.warning("hrp: details: %s", e)
    return {"equity": equity, "margin_req": req, "excess": equity - req if excess is None else excess,
            "nop": nop, "source_time": data.get("update_time_utc")}


def get_permitted_assets() -> list[dict]:
    data = _get("/v0/metrics/permitted-assets")
    if not isinstance(data, list):
        raise HrpError("Hidden Road: непонятный список разрешённых активов")
    return [{"symbol": str(a["asset_symbol"]), "tier": a.get("risk_tier"), "class": a.get("asset_class"),
             "products": [str(p).upper() for p in (a.get("permitted_products") or [])]}
            for a in data if isinstance(a, dict) and a.get("asset_symbol")]
