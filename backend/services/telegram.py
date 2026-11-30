"""Отправка сообщений в Telegram через Bot API (sendMessage).

Токен бота берётся только из переменной окружения TELEGRAM_BOT_TOKEN и никогда
не попадает в логи и тексты ошибок (URL запроса содержит токен)."""
from __future__ import annotations

import html
import logging
import os
import time

import requests

log = logging.getLogger(__name__)

MSG_LIMIT = 4000   # у Telegram 4096, оставляем запас на HTML-теги


class TelegramError(Exception):
    pass


def bot_token() -> str:
    return (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()


def is_configured() -> bool:
    return bool(bot_token())


def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=False)


def _post(method: str, payload: dict, token: str) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    for attempt in range(4):
        try:
            resp = requests.post(url, json=payload, timeout=20)
        except requests.RequestException as e:
            # в тексте исключения requests есть URL с токеном — наружу его не отдаём
            raise TelegramError(f"Нет связи с Telegram ({type(e).__name__})") from None
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code == 429:
            wait = float(((data.get("parameters") or {}).get("retry_after")) or 3)
            log.info("Telegram 429, жду %.0f с", wait)
            time.sleep(min(wait, 60))
            continue
        if not data.get("ok"):
            desc = data.get("description") or f"HTTP {resp.status_code}"
            raise TelegramError(f"Telegram: {desc}")
        return data.get("result") or {}
    raise TelegramError("Telegram: превышен лимит отправки, попробуйте позже")


def send_message(chat_id: str | int, text: str, token: str | None = None) -> None:
    token = token or bot_token()
    if not token:
        raise TelegramError("Не задан TELEGRAM_BOT_TOKEN в переменных окружения")
    if not str(chat_id or "").strip():
        raise TelegramError("Не указан Chat ID")
    for part in split_text(text):
        _post("sendMessage", {
            "chat_id": str(chat_id).strip(), "text": part,
            "parse_mode": "HTML", "disable_web_page_preview": True,
        }, token)


def split_text(text: str, limit: int = MSG_LIMIT) -> list[str]:
    """Режем по пустым строкам (границам блоков), чтобы не рвать HTML-теги."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        cand = f"{cur}\n\n{block}" if cur else block
        if len(cand) <= limit:
            cur = cand
            continue
        if cur:
            parts.append(cur)
        while len(block) > limit:            # одиночный огромный блок — режем по строкам
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            parts.append(block[:cut])
            block = block[cut:].lstrip("\n")
        cur = block
    if cur:
        parts.append(cur)
    return parts
