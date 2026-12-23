"""Раздел «Выгрузка сделок»: все DIRECT-сделки счёта за любой период (в Unity — не больше года)."""
import logging
from datetime import date

import requests
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from core.deps import get_current_user
from db import trade_export as db
from routers.balance_history import _unity_cfg
from routers.positions import _clean_ids, _error_text, _unity_name
from services import trade_export, unity

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/trade-exports")

MAX_ACTIVE = 5


class ExportIn(BaseModel):
    account_ids: list[str] = Field(..., min_length=1, max_length=20)
    from_date: date | None = None   # None → с даты открытия счёта
    to_date: date | None = None     # None → по сегодня
    with_finance: bool = True       # история баланса, cash in / cash out и финансовый результат


def _out(r: dict) -> dict:
    total = (r["date_to"] - r["date_from"]).days + 1
    done = (r["done_to"] - r["date_from"]).days + 1 if r["done_to"] else 0
    return {**{k: v for k, v in r.items() if k not in ("username", "file_name")},
            "has_file": bool(r["file_name"]), "percent": round(100 * done / total)}


def _own(export_id: int, user: str) -> dict:
    row = db.get(export_id, user)
    if not row:
        raise HTTPException(404, "Выгрузка не найдена")
    return row


@router.get("")
def list_exports(current_user: str = Depends(get_current_user)):
    return [_out(r) for r in db.list_for(current_user)]


@router.post("", status_code=201)
def create_export(req: ExportIn, current_user: str = Depends(get_current_user)):
    ids = _clean_ids(req.account_ids)
    base_url, token = _unity_cfg(current_user)
    today = date.today()
    date_to = min(req.to_date or today, today)
    if db.count_active(current_user) >= MAX_ACTIVE:
        raise HTTPException(409, f"В очереди уже {MAX_ACTIVE} выгрузок — дождитесь окончания")
    try:
        accounts = unity.get_accounts(base_url, token, ids)
    except (requests.RequestException, unity.UnityRateLimitError) as e:
        raise HTTPException(502, _error_text(e))
    missing = [i for i in ids if i not in accounts]
    if missing:
        raise HTTPException(404, f"В Unity нет счёта: {', '.join(missing)}")

    date_from = req.from_date
    if not date_from:
        opened = []
        for a in accounts.values():
            try:
                opened.append(date.fromisoformat(str(a.get("openDate"))[:10]))
            except ValueError:
                opened.append(trade_export.FIRST_DATE)
        date_from = min(opened)
    if date_from > date_to:
        raise HTTPException(400, "Дата «с» больше даты «по»")

    names = {i: _unity_name(accounts[i]) or "" for i in ids}
    export_id = db.create(current_user, ids, ", ".join(n for n in names.values() if n) or None, date_from, date_to)
    trade_export.start(export_id, base_url, token, ids, names, date_from, date_to, req.with_finance)
    return _out(_own(export_id, current_user))


@router.post("/{export_id}/cancel")
def cancel_export(export_id: int, current_user: str = Depends(get_current_user)):
    _own(export_id, current_user)
    db.update_active(export_id, status="cancelled")
    return _out(_own(export_id, current_user))


@router.delete("/{export_id}")
def delete_export(export_id: int, current_user: str = Depends(get_current_user)):
    row = _own(export_id, current_user)
    if not db.delete(export_id, current_user):
        raise HTTPException(409, "Выгрузка ещё идёт — сначала отмените её")
    if row["file_name"]:
        (trade_export.DATA_DIR / row["file_name"]).unlink(missing_ok=True)
    return {"ok": True}


@router.get("/{export_id}/file")
def download(export_id: int, current_user: str = Depends(get_current_user)):
    name = _own(export_id, current_user)["file_name"]
    path = trade_export.DATA_DIR / name if name else None
    if not path or not path.is_file():
        raise HTTPException(404, f"Файла уже нет: он хранится {trade_export.KEEP_DAYS} дней")
    return FileResponse(path, filename=name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
