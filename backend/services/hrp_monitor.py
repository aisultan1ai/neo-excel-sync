"""Контроль маржи Hidden Road: опрос Risk Metrics по расписанию и алерты в Telegram.

tick() раз в минуту вызывает планировщик (scheduler_worker.py); сам опрос идёт раз в interval_min.
Уровни: ok → warn (использование ≥ warn_pct) → crit (≥ crit_pct) → deficit (маржи не хватает)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from db import hrp as hrp_db
from db import trade_monitor as tm_db
from services import hiddenroad, telegram

log = logging.getLogger(__name__)

RANK = {"ok": 0, "warn": 1, "crit": 2, "deficit": 3}
HYSTERESIS_PP = 2.0          # уровень снижаем, только когда использование ушло на 2 п.п. ниже порога
FAILS_TO_ALERT = 3           # столько неудачных опросов подряд — и сообщаем, что контроля маржи нет
PERMITTED_TTL_H = 24

TITLES = {
    "ok": "🟢 <b>Hidden Road: маржа в норме</b>",
    "warn": "🟡 <b>Hidden Road: маржа под нагрузкой</b>",
    "crit": "🔴 <b>Hidden Road: запас маржи почти исчерпан</b>",
    "deficit": "🚨 <b>Hidden Road: ДЕФИЦИТ МАРЖИ</b>",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse_ts(v) -> datetime | None:
    """ISO-8601; Hidden Road отдаёт update_time_utc без часового пояса — это UTC."""
    if not v:
        return None
    try:
        d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def utilization(m: dict) -> float | None:
    """Использование маржи, %. При equity ≤ 0 доля не имеет смысла."""
    return m["margin_req"] / m["equity"] * 100 if m["equity"] > 0 else None


def _raw_level(m: dict, cfg: dict, shift: float = 0.0) -> str:
    if m["excess"] < 0 or m["equity"] < 0:
        return "deficit"
    util = utilization(m)
    if util is None:                                   # equity = 0
        return "deficit" if m["margin_req"] > 0 else "ok"
    util += shift
    return "crit" if util >= float(cfg["crit_pct"]) else "warn" if util >= float(cfg["warn_pct"]) else "ok"


def level_of(m: dict, cfg: dict, prev: str = "ok") -> str:
    raw = _raw_level(m, cfg)
    if RANK[raw] >= RANK.get(prev, 0):
        return raw
    # маржа стала лучше: у самой границы порога уровень держим, чтобы не слать алерты туда-сюда
    return min(_raw_level(m, cfg, HYSTERESIS_PP), prev, key=RANK.get)


def decide(level: str, prev: str, last_sent: datetime | None, repeat_min: float, now: datetime) -> str | None:
    """worse | better | repeat | None — нужно ли сообщение."""
    if RANK[level] != RANK.get(prev, 0):
        return "worse" if RANK[level] > RANK.get(prev, 0) else "better"
    if RANK[level] >= RANK["crit"] and repeat_min > 0 and (
            last_sent is None or now - last_sent >= timedelta(minutes=repeat_min)):
        return "repeat"
    return None


def _usd(v: float) -> str:
    return ("−" if v < 0 else "") + "$" + f"{abs(v):,.0f}".replace(",", " ")


def message(m: dict, level: str, kind: str, tz_hours: float) -> str:
    util = utilization(m)
    lines = [TITLES[level] + (" · напоминание" if kind == "repeat" else ""),
             f"Использование: <b>{util:.1f}%</b>" if util is not None else "Использование: equity ≤ 0",
             f"Equity: {_usd(m['equity'])}", f"Требуемая маржа: {_usd(m['margin_req'])}",
             f"{'Не хватает' if m['excess'] < 0 else 'Запас'}: <b>{_usd(abs(m['excess']))}</b>"]
    src = parse_ts(m.get("source_time"))
    if src:
        lines.append(f"Расчёт Hidden Road: {(src + timedelta(hours=tz_hours)).strftime('%d.%m.%Y %H:%M')} "
                     f"(UTC{tz_hours:+g})")
    return "\n".join(lines)


def chat_id(cfg: dict) -> str:
    return str(cfg.get("chat_id") or "").strip() or str(tm_db.get_settings().get("chat_id") or "").strip()


def poll() -> dict:
    """Запросить маржу и сохранить замер."""
    m = hiddenroad.get_risk()
    m["source_time"] = parse_ts(m.get("source_time"))
    return hrp_db.add_margin(m)


def refresh_permitted(force: bool = False) -> None:
    cur = hrp_db.get_permitted()
    if force or not cur or _now() - cur["fetched_at"] > timedelta(hours=PERMITTED_TTL_H):
        hrp_db.save_permitted(hiddenroad.get_permitted_assets())


def _send(cfg: dict, text: str) -> bool:
    try:
        telegram.send_message(chat_id(cfg), text)
        return True
    except telegram.TelegramError as e:
        log.warning("hrp monitor: telegram: %s", e)
        return False


def _on_failure(cfg: dict, st: dict, err: str) -> None:
    fails = int(st.get("fails") or 0) + 1
    patch = {"fails": fails, "last_error": err}
    if fails >= FAILS_TO_ALERT and not st.get("fail_notified"):
        if _send(cfg, "❗️ <b>Hidden Road: маржа не контролируется</b>\n"
                      f"Не удалось получить данные {fails} раза подряд.\n{telegram.esc(err)}"):
            patch["fail_notified"] = True
    hrp_db.update_state(patch)


def _on_success(cfg: dict, st: dict, m: dict) -> None:
    now = _now()
    tz = float(tm_db.get_settings().get("tz_offset_hours") or 0)
    patch: dict = {"fails": 0, "last_error": None}
    if st.get("fail_notified") and _send(cfg, "✅ <b>Hidden Road</b>: связь восстановлена, маржа снова контролируется"):
        patch["fail_notified"] = False

    prev = st.get("level") or "ok"
    level = level_of(m, cfg, prev)
    kind = decide(level, prev, parse_ts(st.get("last_sent")), float(cfg["repeat_min"]), now)
    # уровень запоминаем только после отправки: если Telegram недоступен, повторим при следующем опросе
    if kind and _send(cfg, message(m, level, kind, tz)):
        patch.update(level=level, last_sent=now.isoformat())

    src, limit = parse_ts(m.get("source_time")), float(cfg["stale_min"])
    stale = bool(limit and src and now - src > timedelta(minutes=limit))
    if stale and not st.get("stale_notified"):
        if _send(cfg, "⏳ <b>Hidden Road: данные о марже устарели</b>\n"
                      f"Последний расчёт: {(src + timedelta(hours=tz)).strftime('%d.%m.%Y %H:%M')} (UTC{tz:+g})"):
            patch["stale_notified"] = True
    elif not stale and st.get("stale_notified"):
        patch["stale_notified"] = False
    hrp_db.update_state(patch)


def tick() -> None:
    try:
        cfg = hrp_db.get_settings()
        if not cfg["enabled"]:
            return
        st, now = hrp_db.get_state(), _now()
        last = parse_ts(st.get("last_poll"))
        # 10 секунд запаса: тик планировщика может прийти чуть раньше полной минуты
        if last and now - last < timedelta(minutes=float(cfg["interval_min"]), seconds=-10):
            return
        hrp_db.update_state({"last_poll": now.isoformat()})
        try:
            m = poll()
        except hiddenroad.HrpError as e:
            log.warning("hrp monitor: %s", e)
            _on_failure(cfg, st, str(e))
            return
        _on_success(cfg, st, m)
        try:
            refresh_permitted()
        except hiddenroad.HrpError as e:
            log.warning("hrp monitor: permitted assets: %s", e)
    except Exception:  # noqa: BLE001 — сбой не должен останавливать планировщик
        log.exception("hrp monitor: tick failed")
