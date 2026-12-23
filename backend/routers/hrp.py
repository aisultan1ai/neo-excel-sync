"""Раздел «Риск и маржа»: Risk Metrics API Hidden Road — маржа счёта, алерты, разрешённые активы."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from core.deps import get_current_user
from db import hrp as hrp_db, users as users_db
from services import hiddenroad, hrp_monitor, telegram

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/hrp")


def require_user(current_user: str = Depends(get_current_user)):
    """Раздел, включая настройки, открыт всем департаментам."""
    user = users_db.get_user_by_username(current_user)
    if not user:
        raise HTTPException(401, "Пользователь не найден")
    return user


def _with_level(m: dict | None, cfg: dict) -> dict | None:
    if not m:
        return None
    return {**m, "utilization": hrp_monitor.utilization(m), "level": hrp_monitor.level_of(m, cfg)}


def _public(s: dict) -> dict:
    return {
        **{k: v for k, v in s.items() if not k.startswith("_")},
        "updated_by": s.get("_updated_by"), "updated_at": s.get("_updated_at"),
        "configured": hiddenroad.is_configured(), "bot_token_configured": telegram.is_configured(),
        "effective_chat_id": hrp_monitor.chat_id(s),
    }


@router.get("/overview")
def overview(user=Depends(require_user)):
    s, st = hrp_db.get_settings(), hrp_db.get_state()
    m = _with_level(hrp_db.latest_margin(), s)
    if m:
        src = m.get("source_time")
        limit = float(s["stale_min"])
        m["stale"] = bool(limit and src and datetime.now(timezone.utc) - src > timedelta(minutes=limit))
    return {"settings": _public(s), "margin": m,
            "fails": st.get("fails") or 0, "last_error": st.get("last_error")}


@router.get("/history")
def history(hours: int = Query(24, ge=1, le=24 * 365), user=Depends(require_user)):
    s = hrp_db.get_settings()
    return [_with_level(m, s) for m in hrp_db.margin_history(hours)]


@router.get("/permitted")
def permitted(user=Depends(require_user)):
    return hrp_db.get_permitted() or {"assets": [], "fetched_at": None}


@router.post("/refresh")
def refresh(user=Depends(require_user)):
    """Запросить маржу и список активов сейчас. Алерты отправляет только плановый опрос."""
    try:
        hrp_monitor.poll()
        hrp_monitor.refresh_permitted()
    except hiddenroad.HrpError as e:
        raise HTTPException(502, str(e))
    return overview(user)


class SettingsPatch(BaseModel):
    chat_id: str | None = Field(None, max_length=64)
    interval_min: int | None = Field(None, ge=1, le=1440)
    warn_pct: float | None = Field(None, gt=0, le=100)
    crit_pct: float | None = Field(None, gt=0, le=100)
    repeat_min: int | None = Field(None, ge=0, le=10080)
    stale_min: int | None = Field(None, ge=0, le=10080)

    @field_validator("chat_id")
    @classmethod
    def _chat(cls, v):
        v = (v or "").strip()
        if v and not (v.lstrip("-").isdigit() or v.startswith("@")):
            raise ValueError("Chat ID — число (для групп обычно начинается с -100) или @username канала")
        return v


@router.put("/settings")
def save_settings(req: SettingsPatch, user=Depends(require_user)):
    patch = req.model_dump(exclude_none=True)
    merged = {**hrp_db.get_settings(), **patch}
    if merged["warn_pct"] >= merged["crit_pct"]:
        raise HTTPException(400, "Порог предупреждения должен быть меньше критичного")
    return _public(hrp_db.save_settings(patch, user.username))


class EnabledIn(BaseModel):
    enabled: bool


@router.post("/enabled")
def set_enabled(req: EnabledIn, user=Depends(require_user)):
    if req.enabled:
        s = hrp_db.get_settings()
        if not telegram.is_configured():
            raise HTTPException(400, "Не задан TELEGRAM_BOT_TOKEN в .env на сервере")
        if not hrp_monitor.chat_id(s):
            raise HTTPException(400, "Сначала укажите Chat ID группы Telegram в настройках")
        try:
            hrp_monitor.poll()          # сразу проверяем ключи
        except hiddenroad.HrpError as e:
            raise HTTPException(400, str(e))
        # начинаем с чистого состояния: если маржа уже плохая, алерт придёт сразу
        hrp_db.update_state({"level": "ok", "last_sent": None, "last_poll": None, "fails": 0,
                             "last_error": None, "fail_notified": False, "stale_notified": False})
    s = hrp_db.save_settings({"enabled": req.enabled}, user.username)
    log.info("hrp monitor %s by %s", "ENABLED" if req.enabled else "STOPPED", user.username)
    return _public(s)


class TestIn(BaseModel):
    chat_id: str | None = Field(None, max_length=64)


@router.post("/test-telegram")
def test_telegram(req: TestIn, user=Depends(require_user)):
    chat = (req.chat_id or "").strip() or hrp_monitor.chat_id(hrp_db.get_settings())
    try:
        telegram.send_message(chat, "✅ <b>Риск и маржа (Hidden Road)</b>: тестовое сообщение\n"
                                    f"Отправил: {telegram.esc(user.username)}")
    except telegram.TelegramError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}
