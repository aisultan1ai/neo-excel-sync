"""Раздел «Мониторинг сделок»: управление фоновой проверкой (neo_scheduler), исключения счетов,
настройки порогов и Telegram, ручная проверка за период с выгрузкой Excel, список аномалий."""
import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from core.deps import get_current_user
from db import cashout as cashout_db
from db import trade_monitor as tm_db
from db import users as users_db
from services import telegram
from services.trade_monitor import runner
from services.trade_monitor.checks import KINDS

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/tm")

ALERT_STATUSES = ("new", "error", "ok")
CATEGORIES = ("default", "FX", "EQ", "BO", "FU", "CFD", "OP", "CASH")


def require_access(current_user: str = Depends(get_current_user)):
    """Back Office и администраторы — как в разделе «Остатки»."""
    user = users_db.get_user_by_username(current_user)
    if not user:
        raise HTTPException(401, "Пользователь не найден")
    if not user.is_admin and user.department != "Back Office":
        raise HTTPException(403, "Раздел доступен департаменту Back Office и администраторам")
    return user


def _public_settings(s: dict) -> dict:
    uid = s.get("unity_user_id")
    unity_owner = None
    if uid:
        u = users_db.get_user_by_id(int(uid))
        unity_owner = (u or {}).get("username") or f"id {uid}"
    try:
        runner.unity_creds(s)
        unity_ok = True
    except runner.MonitorError:
        unity_ok = False
    return {
        **{k: v for k, v in s.items() if not k.startswith("_")},
        "updated_by": s.get("_updated_by"), "updated_at": s.get("_updated_at"),
        "bot_token_configured": telegram.is_configured(),
        "unity_configured": unity_ok, "unity_owner": unity_owner,
    }


# ── Обзор / настройки ────────────────────────────────────────────────────────

@router.get("/overview")
def overview(user=Depends(require_access)):
    s = tm_db.get_settings()
    st = tm_db.get_state()
    return {
        "settings": _public_settings(s),
        "state": st,
        "last_daily": tm_db.last_run("daily"),
        "last_run": tm_db.last_run(),
        "kinds": KINDS,
        "categories": CATEGORIES,
        "local_now": runner.local_now(s).isoformat(timespec="minutes"),
    }


class SettingsPatch(BaseModel):
    chat_id: str | None = Field(None, max_length=64)
    run_time: str | None = None
    tz_offset_hours: float | None = Field(None, ge=-12, le=14)
    skip_weekends: bool | None = None
    lookback_days: int | None = Field(None, ge=1, le=7)
    intraday_interval_min: int | None = Field(None, ge=0, le=720)
    show_client_names: bool | None = None
    send_empty_summary: bool | None = None
    max_alerts_in_telegram: int | None = Field(None, ge=1, le=200)
    checks: dict[str, bool] | None = None
    price_dev_pct: dict[str, float] | None = None
    peer_min_trades: int | None = Field(None, ge=2, le=100)
    min_trade_amount: float | None = Field(None, ge=0)
    eod_jump_pct: float | None = Field(None, gt=0, le=10000)
    eod_jump_scope: str | None = None
    amount_tolerance_pct: float | None = Field(None, ge=0, le=100)
    balance_jump_ratio: float | None = Field(None, ge=0)
    balance_jump_abs: float | None = Field(None, ge=0)
    balance_min: float | None = Field(None, ge=0)
    transfer_scope: str | None = None
    transfer_min_amount: float | None = Field(None, ge=0)
    net_comm_categories: list[str] | None = None
    net_comm_window_sec: float | None = Field(None, ge=0, le=3600)
    net_comm_no_lp: bool | None = None
    use_my_unity: bool | None = None

    @field_validator("run_time")
    @classmethod
    def _time(cls, v):
        if v is None:
            return v
        try:
            h, m = v.strip().split(":")[:2]
            h, m = int(h), int(m)
            assert 0 <= h < 24 and 0 <= m < 60
        except (ValueError, AssertionError):
            raise ValueError("Время в формате ЧЧ:ММ")
        return f"{h:02d}:{m:02d}"

    @field_validator("chat_id")
    @classmethod
    def _chat(cls, v):
        if v is None:
            return v
        v = v.strip()
        if v and not (v.lstrip("-").isdigit() or v.startswith("@")):
            raise ValueError("Chat ID — число (для групп обычно начинается с -100) или @username канала")
        return v

    @field_validator("eod_jump_scope")
    @classmethod
    def _scope(cls, v):
        if v is not None and v not in ("traded", "all"):
            raise ValueError("eod_jump_scope: traded или all")
        return v

    @field_validator("net_comm_categories")
    @classmethod
    def _ncats(cls, v):
        if v is None:
            return v
        v = sorted({str(c).strip().upper() for c in v if str(c).strip()})
        if len(v) > 20 or any(len(c) > 10 for c in v):
            raise ValueError("net_comm_categories: список категорий инструментов (FU, EQ, …)")
        return v

    @field_validator("transfer_scope")
    @classmethod
    def _tscope(cls, v):
        if v is not None and v not in ("own", "all"):
            raise ValueError("transfer_scope: own или all")
        return v

    @field_validator("checks")
    @classmethod
    def _checks(cls, v):
        if v is None:
            return v
        allowed = set(tm_db.DEFAULT_SETTINGS["checks"])
        bad = set(v) - allowed
        if bad:
            raise ValueError(f"Неизвестные проверки: {', '.join(sorted(bad))}")
        return v

    @field_validator("price_dev_pct")
    @classmethod
    def _pdp(cls, v):
        if v is None:
            return v
        for k, x in v.items():
            if k not in CATEGORIES:
                raise ValueError(f"Неизвестная категория: {k}")
            if not (0 < x <= 10000):
                raise ValueError(f"Порог для {k}: от 0 до 10000 %")
        return v


def _my_unity_ok(user) -> bool:
    c = cashout_db.get_unity_config(user.id)
    return bool(c.get("base_url") and c.get("auth_token_enc"))


@router.put("/settings")
def save_settings(req: SettingsPatch, user=Depends(require_access)):
    patch = req.model_dump(exclude_none=True)
    use_my = patch.pop("use_my_unity", None)
    cur = tm_db.get_settings()
    if use_my or (not cur.get("unity_user_id") and _my_unity_ok(user)):
        if not _my_unity_ok(user):
            raise HTTPException(400, "У вас не заполнены настройки Unity API (раздел «Остатки» → Настройки)")
        patch["unity_user_id"] = user.id
    s = tm_db.save_settings(patch, user.username)
    return _public_settings(s)


class EnabledIn(BaseModel):
    enabled: bool


@router.post("/enabled")
def set_enabled(req: EnabledIn, user=Depends(require_access)):
    if req.enabled:
        s = tm_db.get_settings()
        patch = {"enabled": True}
        if not s.get("unity_user_id") and _my_unity_ok(user):
            patch["unity_user_id"] = user.id
            s["unity_user_id"] = user.id
        try:
            runner.unity_creds(s)
        except runner.MonitorError as e:
            raise HTTPException(400, str(e))
        if not str(s.get("chat_id") or "").strip():
            raise HTTPException(400, "Сначала укажите Chat ID группы Telegram в настройках")
        s = tm_db.save_settings(patch, user.username)
    else:
        s = tm_db.save_settings({"enabled": False}, user.username)
    log.info("trade monitor %s by %s", "ENABLED" if req.enabled else "STOPPED", user.username)
    return _public_settings(s)


class TestIn(BaseModel):
    chat_id: str | None = None


@router.post("/test-telegram")
def test_telegram(req: TestIn, user=Depends(require_access)):
    chat_id = (req.chat_id or tm_db.get_settings().get("chat_id") or "").strip()
    try:
        telegram.send_message(chat_id, f"✅ <b>Мониторинг сделок</b>: тестовое сообщение\n"
                                       f"Отправил: {telegram.esc(user.username)}")
    except telegram.TelegramError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ── Исключённые счета ────────────────────────────────────────────────────────

class ExcludeIn(BaseModel):
    account_ids: list[int] = Field(..., min_length=1, max_length=500)
    comment: str | None = Field(None, max_length=300)


@router.get("/excluded")
def get_excluded(user=Depends(require_access)):
    return tm_db.list_excluded()


@router.post("/excluded")
def add_excluded(req: ExcludeIn, user=Depends(require_access)):
    ids = sorted({a for a in req.account_ids if a > 0})
    if not ids:
        raise HTTPException(400, "Укажите номера счетов")
    tm_db.add_excluded(ids, (req.comment or "").strip() or None, user.username)
    return {"ok": True, "count": len(ids)}


@router.delete("/excluded/{account_id}")
def del_excluded(account_id: int, user=Depends(require_access)):
    if not tm_db.remove_excluded(account_id):
        raise HTTPException(404, "Счёт не найден в исключениях")
    return {"ok": True}


@router.get("/accounts")
def search_accounts(q: str | None = None, user=Depends(require_access)):
    """Счета из последнего снимка балансов — для выбора в исключения."""
    return tm_db.search_accounts(q)


# ── Аномалии ─────────────────────────────────────────────────────────────────

@router.get("/alerts")
def get_alerts(
    status: str | None = None, kind: str | None = None, severity: str | None = None,
    date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
    account_id: int | None = None, run_id: int | None = None, q: str | None = None,
    limit: int = Query(500, ge=1, le=5000), include_excluded: bool = False,
    user=Depends(require_access),
):
    data = tm_db.list_alerts(status, kind, severity, date_from, date_to, account_id, run_id, q, limit,
                             include_excluded)
    names = tm_db.latest_balances()
    for a in data["items"]:
        if a.get("account_id"):
            a["account_name"] = (names.get(int(a["account_id"])) or {}).get("account_name")
    return data


class AlertStatusIn(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def _st(cls, v):
        if v not in ALERT_STATUSES:
            raise ValueError("Статус: new, error или ok")
        return v


@router.patch("/alerts/{alert_id}")
def set_alert_status(alert_id: int, req: AlertStatusIn, user=Depends(require_access)):
    row = tm_db.set_alert_status(alert_id, req.status, user.username)
    if not row:
        raise HTTPException(404, "Алерт не найден")
    return row


# ── Запуски ──────────────────────────────────────────────────────────────────

class RunIn(BaseModel):
    date_from: date = Field(..., alias="from")
    date_to: date = Field(..., alias="to")
    notify: bool = False


@router.post("/runs")
def start_run(req: RunIn, user=Depends(require_access)):
    try:
        run_id = runner.start_manual(req.date_from, req.date_to, req.notify, user.username, user.id)
    except runner.MonitorError as e:
        raise HTTPException(400, str(e))
    return {"run_id": run_id}


@router.get("/runs")
def list_runs(limit: int = Query(30, ge=1, le=200), user=Depends(require_access)):
    return tm_db.list_runs(limit)


@router.get("/runs/{run_id}")
def get_run(run_id: int, user=Depends(require_access)):
    run = tm_db.get_run(run_id)
    if not run:
        raise HTTPException(404, "Запуск не найден")
    return run


class DeleteRunsIn(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=1000)


@router.post("/runs/delete")
def delete_runs(req: DeleteRunsIn, user=Depends(require_access)):
    ids, files, busy, alerts_deleted = tm_db.delete_runs(sorted(set(req.ids)))
    data_dir = runner.DATA_DIR.resolve()
    for name in files:
        try:
            path = (runner.DATA_DIR / name).resolve()
            if path.parent == data_dir:
                path.unlink(missing_ok=True)
        except OSError:
            log.warning("trade monitor: не удалось удалить файл отчёта %s", name)
    log.info("trade monitor: %s удалил запуски %s и аномалий: %d", user.username, ids, alerts_deleted)
    return {"deleted": ids, "skipped_running": busy, "alerts_deleted": alerts_deleted}


@router.get("/runs/{run_id}/report")
def run_report(run_id: int, user=Depends(require_access)):
    name = tm_db.get_run_report_file(run_id)
    if not name:
        raise HTTPException(404, "Отчёт для этого запуска не сформирован или уже удалён")
    path = (runner.DATA_DIR / name).resolve()
    if path.parent != runner.DATA_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Файл отчёта не найден")
    run = tm_db.get_run(run_id) or {}
    fname = f"trade_monitor_{run.get('date_from')}_{run.get('date_to')}_#{run_id}.xlsx"
    return FileResponse(path, filename=fname,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
