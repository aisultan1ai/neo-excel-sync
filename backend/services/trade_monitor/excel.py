"""Excel-отчёт запуска проверки: все сделки периода с эталонами и флагами, аномалии, скачки EOD.

Пишется в write-only режиме openpyxl: строки не держатся в памяти, поэтому отчёт на десятки
тысяч сделок помещается в лимит памяти контейнера планировщика."""
from __future__ import annotations

import io

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .checks import KINDS, TRANSFER_REL

_HEAD_FILL = PatternFill("solid", fgColor="065A50")
_HEAD_FONT = Font(bold=True, color="FFFFFF", size=10)
_HEAD_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
_RED = PatternFill("solid", fgColor="FEE2E2")
_YELLOW = PatternFill("solid", fgColor="FEF3C7")


class _Sheet:
    def __init__(self, wb, title: str, headers: list[str], widths: list[int]):
        self.ws = wb.create_sheet(title)
        self.ncols = len(headers)
        self.nrows = 1
        for i, w in enumerate(widths, 1):
            self.ws.column_dimensions[get_column_letter(i)].width = w
        self.ws.freeze_panes = "A2"
        head = []
        for h in headers:
            c = WriteOnlyCell(self.ws, value=h)
            c.fill, c.font, c.alignment = _HEAD_FILL, _HEAD_FONT, _HEAD_ALIGN
            head.append(c)
        self.ws.append(head)

    def row(self, values: list, fill: PatternFill | None = None):
        if fill is None:
            self.ws.append(values)
        else:
            cells = []
            for v in values:
                c = WriteOnlyCell(self.ws, value=v)
                c.fill = fill
                cells.append(c)
            self.ws.append(cells)
        self.nrows += 1

    def autofilter(self):
        if self.nrows > 1:
            self.ws.auto_filter.ref = f"A1:{get_column_letter(self.ncols)}{self.nrows}"


def _pct(v):
    return None if v is None else round(v * 100, 2)


def build_report(trade_rows: list[dict], alerts: list[dict], eod_rows: list[dict],
                 accounts: dict[int, dict], meta: dict, transfer_rows: list[dict] | None = None) -> bytes:
    wb = openpyxl.Workbook(write_only=True)
    name_of = lambda acc: (accounts.get(int(acc)) or {}).get("account_name") if acc else None  # noqa: E731

    # ── Аномалии
    sh = _Sheet(wb, "Аномалии",
                ["Важность", "Тип", "Дата", "Счёт", "Клиент", "Инструмент", "Сделка", "Описание", "Статус", "Новая"],
                [11, 34, 11, 12, 24, 16, 16, 90, 12, 8])
    sev_rank = {"critical": 0, "warning": 1}
    for a in sorted(alerts, key=lambda x: (sev_rank.get(x.get("severity"), 2), str(x.get("event_date") or ""))):
        acc = a.get("account_id")
        sh.row([
            "Критично" if a.get("severity") == "critical" else "Внимание",
            KINDS.get(a.get("kind"), a.get("kind")), str(a.get("event_date") or ""), acc, name_of(acc),
            a.get("ticker"), a.get("trade_id"), (a.get("message") or a.get("text") or "").replace("\n", " | "),
            {"new": "Новая", "error": "Ошибка", "ok": "Норма"}.get(a.get("status"), a.get("status") or ""),
            "да" if a.get("is_new") else "",
        ], _RED if a.get("severity") == "critical" else _YELLOW)
    sh.autofilter()

    # ── Сделки
    sh = _Sheet(wb, "Сделки", [
        "Дата", "Время (UTC)", "ID сделки", "Счёт", "Клиент", "Инструмент", "Категория", "Сторона",
        "Количество", "Цена", "Сумма (quoteAmount)", "Комиссия", "Closed PnL",
        "EOD пред. дня", "Дата EOD", "Откл. от EOD пред., %", "EOD дня сделки", "Откл. от EOD дня, %",
        "Цена сделок прошлых дней", "Прошлые дни: по дату", "Откл. от прошлых дней, %",
        "Медиана цен других сделок", "Медиана за", "Откл. от медианы, %", "lotSize", "priceUnit",
        "Не проверялась (мелкая)", "Комиссия LP", "Net commission", "Сделка LP", "Флаги",
    ], [11, 20, 16, 11, 22, 14, 9, 8, 13, 13, 15, 11, 13, 13, 11, 12, 13, 12, 13, 12, 12, 13, 10, 12, 9, 16, 12,
        12, 13, 14, 40])
    for r in sorted(trade_rows, key=lambda x: (x.get("trade_date") or "", str(x.get("transact_time") or ""))):
        acc = r.get("account_id")
        flags = r.get("flags") or []
        sh.row([
            r.get("trade_date"), str(r.get("transact_time") or "").replace("T", " ").replace("Z", ""),
            r.get("trade_id"), acc, name_of(acc),
            r.get("ticker"), r.get("category"), r.get("side"),
            r.get("amount"), r.get("price"), r.get("quote_amount"), r.get("commission"), r.get("closed_pnl"),
            r.get("ref_prev"), r.get("ref_prev_date"), _pct(r.get("dev_prev")),
            r.get("ref_day"), _pct(r.get("dev_day")),
            r.get("hist_ref"), r.get("hist_date"), _pct(r.get("dev_hist")),
            r.get("peer_median"), r.get("peer_scope"), _pct(r.get("dev_peer")),
            r.get("lot_size"), r.get("price_unit"),
            "да" if r.get("small") else "",
            r.get("lp_commission"), r.get("net_commission"),
            r.get("lp_trade_id") or ("не найдена" if "net_commission" in r else None),
            ", ".join(KINDS.get(f, f) for f in flags),
        ], _YELLOW if flags else None)
    sh.autofilter()

    # ── Скачки EOD
    if eod_rows:
        sh = _Sheet(wb, "Скачки EOD", ["Инструмент", "ID", "Пред. дата", "Пред. EOD", "Дата", "EOD", "Изм., %", "Подсказка"],
                    [16, 10, 11, 14, 11, 14, 10, 24])
        for r in eod_rows:
            sh.row([r["ticker"], r["instrument_id"], r["prev_date"], r["prev_rate"], r["date"], r["rate"],
                    _pct(r["dev"]), r.get("hint")])

    # ── Переводы между счетами
    if transfer_rows:
        sh = _Sheet(wb, "Переводы", [
            "Дата", "Время (UTC)", "ID транзакции", "Подтип", "Сумма", "Валюта",
            "Со счёта", "Клиент (списание)", "Профиль", "На счёт", "Клиент (зачисление)", "Профиль",
            "Тип перевода", "Комментарий", "В алертах",
        ], [11, 20, 16, 12, 15, 8, 11, 24, 10, 11, 24, 10, 26, 40, 9])
        for r in sorted(transfer_rows, key=lambda x: (x.get("date") or "", str(x.get("time") or ""))):
            sh.row([
                r.get("date"), str(r.get("time") or "").replace("T", " ").replace("Z", ""),
                r.get("transaction_id"), r.get("sub_type"), r.get("amount"), r.get("currency"),
                r.get("debit_account"), r.get("debit_name"), r.get("debit_profile"),
                r.get("credit_account"), r.get("credit_name"), r.get("credit_profile"),
                TRANSFER_REL.get(r.get("relation"), r.get("relation")), r.get("comment"),
                "да" if r.get("alerted") else "",
            ], _YELLOW if r.get("relation") == "own" else None)
        sh.autofilter()

    # ── Параметры запуска
    sh = _Sheet(wb, "Параметры", ["Параметр", "Значение"], [34, 60])
    for k, v in meta.items():
        sh.row([k, str(v)])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
