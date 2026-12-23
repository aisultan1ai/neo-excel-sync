"""Выгрузка всех DIRECT-сделок счёта за любой период в Excel.

В интерфейсе Unity период ограничен годом, поэтому здесь он делится на окна, которые запрашиваются
по очереди. Окно подстраивается под число сделок: чем шире диапазон дат, тем дороже для лимита
Unity каждая страница. Строки сразу пишутся в файл, а не копятся в памяти.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import openpyxl
import requests
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from core.database import to_jsonb
from db import trade_export as db
from services import unity

log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "trade_exports"
KEEP_DAYS = 30
FIRST_DATE = date(2015, 1, 1)      # если Unity не отдал дату открытия счёта
MAX_WINDOW_DAYS = 90
MAX_PER_WINDOW = 2500              # больше сделок в окне — сужаем его
SHEET_ROWS = 1_000_000             # предел Excel — 1 048 576 строк на листе
DAY_LIMIT_SHARE = 0.9              # остаток дневного лимита Unity оставляем боту и другим разделам
TZ = timezone(timedelta(hours=5))  # как в выгрузках Unity
USD_ASSET_ID = 1
CASH_TYPES = ("CASH_IN", "CASH_OUT", "TRANSFER", "ASSET_TRANSFER")
TYPE_LABEL = {"CASH_IN": "Cash in", "CASH_OUT": "Cash out", "TRANSFER": "Перевод между счетами",
              "ASSET_TRANSFER": "Перевод бумаг"}

# Названия и порядок — как в выгрузке сделок из Unity; дальше то, что есть только в API
COLUMNS = [
    ("ID", 13), ("Account", 11), ("Client", 26), ("Instrument", 24), ("Category", 10),
    ("Amount", 14), ("Absolute amount", 14), ("Quote amount", 16), ("Side", 7), ("Price", 13),
    ("Commission", 12), ("Trade date", 12), ("Value date", 12), ("Transact time (UTC+5)", 24),
    ("Closed P/L", 13), ("P/L currency", 11), ("Markup", 11), ("Position ID", 14), ("Order ID", 14), ("Comment", 40),
]

_one_at_a_time = threading.Lock()


class Cancelled(Exception):
    pass


class StopExport(Exception):
    """Дальше выгружать нельзя, но уже полученное нужно отдать."""


# ── Unity ────────────────────────────────────────────────────────────────────

def _retry(fn, *args):
    """Выгрузка идёт минутами: разовый обрыв связи или 5xx не должен её ронять."""
    for attempt in range(4):
        try:
            return fn(*args)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 3:
                raise
        except requests.HTTPError as e:
            if attempt == 3 or e.response is None or e.response.status_code < 500:
                raise
        time.sleep(2 ** attempt)


def _check_day_limit(token: str) -> None:
    usage = unity.day_usage(token)
    if usage and usage[0] >= usage[1] * DAY_LIMIT_SHARE:
        raise StopExport(f"Дневной лимит запросов Unity почти исчерпан ({usage[0]} из {usage[1]}). "
                         "Остаток оставлен боту и другим разделам — продолжите завтра")


def _window(fetch, token: str, start: date, end: date, on_page) -> tuple[list, int, date]:
    """(записи, сколько их по данным Unity, фактический конец окна). fetch(с, по, offset) → (страница, всего)."""
    rows: dict = {}
    offset = 0
    while True:
        _check_day_limit(token)
        page, total = _retry(fetch, start.isoformat(), end.isoformat(), offset)
        days = (end - start).days + 1
        if offset == 0 and total > MAX_PER_WINDOW and days > 1:
            end = start + timedelta(days=max(1, min(days - 1, days * MAX_PER_WINDOW // total)) - 1)
            on_page(0)
            continue
        for r in page:
            rows[r["id"]] = r
        offset += len(page)
        on_page(len(rows))
        if not page or offset >= total:
            return list(rows.values()), total, end


def _walk(fetch, token: str, start: date, stop: date, on_page=lambda n: None):
    """Идёт по периоду окнами и отдаёт (записи, последний день окна, сколько записей Unity недодал)."""
    width = MAX_WINDOW_DAYS
    while start <= stop:
        end = min(start + timedelta(days=width - 1), stop)
        rows, total, end = _window(fetch, token, start, end, on_page)
        if len(rows) < total:            # во время постраничного чтения появились новые записи
            rows, total, end = _window(fetch, token, start, end, on_page)
        yield rows, end, max(total - len(rows), 0)
        days = (end - start).days + 1
        width = min(MAX_WINDOW_DAYS, max(1, days * MAX_PER_WINDOW // (2 * max(total, 1))))
        start = end + timedelta(days=1)


# ── финансовый результат ─────────────────────────────────────────────────────

def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _flows(txs: list[dict], ids: list[str], assets: dict[int, str]) -> list[dict]:
    """Движения по выбранным счетам: зачисление со знаком плюс, списание — минус."""
    out = []
    for t in txs:
        debit, credit = str(t.get("debitAccountId")), str(t.get("creditAccountId"))
        for acc in ids:
            if (acc == debit) == (acc == credit):
                continue
            asset = t.get("assetId")
            out.append({
                "account": acc, "id": t.get("id"), "type": t.get("transactionType"),
                "sub_type": t.get("transactionSubType"),
                "amount": abs(_num(t.get("amount"))) * (1 if acc == credit else -1),
                "asset_id": asset, "currency": assets.get(asset) or f"#{asset}",
                "date": str(t.get("transactDate") or "")[:10], "time": t.get("transactTime"),
                "counterparty": debit if acc == credit else credit, "comment": t.get("comment"),
            })
    return out


def _balance_result(days: list[dict], flows: list[dict]) -> dict:
    """Финансовый результат счёта в USD: изменение активов без вводов, выводов и переводов."""
    days = sorted((d for d in days if d.get("balance")), key=lambda d: str(d.get("date")))
    if not days:
        return {"note": "Unity не отдал историю баланса за период"}
    first, last = str(days[0]["date"])[:10], str(days[-1]["date"])[:10]
    start, end = _num(days[0]["balance"].get("prevDayTotalAssets")), _num(days[-1]["balance"].get("totalAssets"))
    cash_in = sum(abs(_num(d["balance"].get("cashIn"))) for d in days)
    cash_out = sum(abs(_num(d["balance"].get("cashOut"))) for d in days)
    net = cash_in - cash_out
    res = {"from": first, "to": last, "start": start, "end": end, "cash_in": cash_in, "cash_out": cash_out,
           "transfers": 0.0, "note": None}

    # Документация Unity не говорит, входят ли переводы между счетами в cashIn/cashOut, — сверяем с транзакциями
    flows = [f for f in flows if first <= f["date"] <= last]
    cash = [f for f in flows if f["type"] in ("CASH_IN", "CASH_OUT")]
    moves = [f for f in flows if f["type"] == "TRANSFER"]
    if any(f["type"] == "ASSET_TRANSFER" for f in flows):
        res["note"] = "Были переводы ценных бумаг (ASSET_TRANSFER): их стоимость попала в результат"
    if moves:
        moved = sum(f["amount"] for f in moves)
        paid = sum(f["amount"] for f in cash)
        only_usd = all(f["asset_id"] == USD_ASSET_ID for f in cash + moves)
        tol = max(1.0, abs(net) * 1e-4)
        if only_usd and abs(net - paid) <= tol:
            res["transfers"] = moved
        elif not (only_usd and abs(net - paid - moved) <= tol):
            res["note"] = " ".join(filter(None, [res["note"], "Были переводы между счетами, и по данным Unity не видно, "
                                                 "учтены ли они в cash in / cash out, — проверьте результат"]))
    res["result"] = end - start - net - res["transfers"]
    return res


def _load_finance(base_url: str, token: str, ids: list[str], start: date, stop: date, assets: dict) -> tuple[list, list]:
    """(движения денег, итоги по счетам)."""
    txs: list = []
    fetch = lambda f, t, o: unity.get_transactions_page(base_url, token, ids, f, t, o, CASH_TYPES)  # noqa: E731
    for rows, _, _ in _walk(fetch, token, start, stop):
        txs.extend(rows)
    flows = sorted(_flows(txs, ids, assets), key=lambda f: (f["date"], str(f["time"])))
    results = []
    for acc in ids:
        days, at = [], start
        while at <= stop:
            _check_day_limit(token)
            end = min(at + timedelta(days=MAX_WINDOW_DAYS - 1), stop)
            days += _retry(unity.get_balance_history, base_url, token, acc, USD_ASSET_ID, at.isoformat(), end.isoformat())
            at = end + timedelta(days=1)
        results.append({"account": acc, **_balance_result(days, [f for f in flows if f["account"] == acc])})
    return flows, results


# ── Excel ────────────────────────────────────────────────────────────────────

MONEY = "#,##0.00"


def _day(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return v


def _moment(v):
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return v
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(TZ).replace(tzinfo=None)


def _signed(t: dict) -> tuple:
    """Знаки как в Unity: покупка — количество со знаком плюс, сумма со знаком минус; продажа — наоборот."""
    amount, quote = t.get("amount"), t.get("quoteAmount")
    sign = {"BUY": 1, "SELL": -1}.get(str(t.get("side") or "").upper())
    if sign is None or amount is None:
        return amount, quote
    if quote is not None:
        quote = -sign * abs(quote) * (-1 if (t.get("price") or 0) < 0 else 1)
    return sign * abs(amount), quote


class _Book:
    def __init__(self, names: dict[str, str]):
        self.wb = openpyxl.Workbook(write_only=True)
        self.names = names
        self.rows = 0
        self._styles = {}
        self.summary = self.wb.create_sheet("Сводка")     # первый лист; заполняется в самом конце
        for i, w in enumerate((30, 26, 16, 16, 16, 16, 18, 18, 18, 60), 1):
            self.summary.column_dimensions[get_column_letter(i)].width = w
        self.ws = self._sheet("Сделки", COLUMNS)

    def _cell(self, value, fmt: str | None = None, head: bool = False, bold: bool = False):
        cell = WriteOnlyCell(self.summary, value=value)
        key = (fmt, head, bold)
        if key not in self._styles:
            if fmt:
                cell.number_format = fmt
            if head:
                cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="065A50")
            elif bold:
                cell.font = Font(bold=True)
            self._styles[key] = cell._style
        cell._style = self._styles[key]
        return cell

    def _text(self, value):
        if value is None:
            return None
        value = ILLEGAL_CHARACTERS_RE.sub("", str(value))
        if not value.startswith("="):
            return value
        cell = WriteOnlyCell(self.summary, value=value)
        cell.data_type = "s"               # комментарий «=…» — текст, а не формула
        return cell

    def _sheet(self, title: str, columns: list[tuple[str, int]]):
        ws = self.wb.create_sheet(title)
        ws.freeze_panes = "A2"
        for i, (_, width) in enumerate(columns, 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.append([self._cell(name, head=True) for name, _ in columns])
        return ws

    @staticmethod
    def _filter(ws, columns: list, rows: int):
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{rows + 1}"

    def add(self, t: dict, instrument: dict, currency: str | None):
        if self.rows and self.rows % SHEET_ROWS == 0:
            self._filter(self.ws, COLUMNS, SHEET_ROWS)
            self.ws = self._sheet(f"Сделки {self.rows // SHEET_ROWS + 1}", COLUMNS)
        amount, quote = _signed(t)
        pnl = t.get("closedPnl")
        self.ws.append([
            self._text(t.get("id")), t.get("accountId"), self._text(self.names.get(str(t.get("accountId")))),
            self._text(instrument.get("code") or instrument.get("ticker") or f"#{t.get('instrumentId')}"),
            instrument.get("category"),
            amount, abs(amount) if amount is not None else None, quote,
            str(t.get("side") or "").capitalize(), t.get("price"), t.get("commission"),
            self._cell(_day(t.get("tradeDate")), "dd.mm.yyyy"), self._cell(_day(t.get("valueDate")), "dd.mm.yyyy"),
            self._cell(_moment(t.get("transactTime")), "dd.mm.yyyy hh:mm:ss.000"),
            pnl, currency if pnl is not None else None, t.get("markupAmount"),
            self._text(t.get("positionId")), self._text(t.get("orderId")), self._text(t.get("comment")),
        ])
        self.rows += 1

    def add_flows(self, flows: list[dict]):
        columns = [("Дата", 12), ("Время (UTC+5)", 20), ("Счёт", 11), ("Клиент", 26), ("Тип", 24), ("Подтип", 16),
                   ("Сумма", 16), ("Валюта", 9), ("Второй счёт", 13), ("ID транзакции", 15), ("Комментарий", 60)]
        ws = self._sheet("Cash in-out", columns)
        for f in flows:
            ws.append([
                self._cell(_day(f["date"]), "dd.mm.yyyy"), self._cell(_moment(f["time"]), "dd.mm.yyyy hh:mm:ss"),
                int(f["account"]), self._text(self.names.get(f["account"])), TYPE_LABEL.get(f["type"], f["type"]),
                None if f["sub_type"] == "EMPTY" else f["sub_type"], self._cell(f["amount"], MONEY), f["currency"],
                self._text(f["counterparty"]) if f["counterparty"] != "None" else None,
                self._text(f["id"]), self._text(f["comment"]),
            ])
        self._filter(ws, columns, len(flows))

    def write_summary(self, params: list[tuple], pnl: list[dict], results: list[dict] | None, flows: list[dict]):
        ws = self.summary
        head = lambda *names: ws.append([self._cell(n, head=True) for n in names])        # noqa: E731
        title = lambda text: (ws.append([]), ws.append([self._cell(text, bold=True)]))    # noqa: E731
        money = lambda v, bold=False: None if v is None else self._cell(v, MONEY, bold=bold)  # noqa: E731
        who = lambda acc: (int(acc), self._text(self.names.get(acc)))                     # noqa: E731

        for k, v in params:
            ws.append([self._cell(k, bold=True), v if isinstance(v, int) else self._text(v)])

        title("Closed Trade P/L за период — в валюте инструмента")
        head("Счёт", "Клиент", "Валюта", "Closed P/L", "Сделок", "Из них закрывающих")
        for r in pnl:
            ws.append([*who(r["account"]), r["currency"], money(r["pnl"]), r["trades"], r["closed"]])
        if len({r["account"] for r in pnl}) > 1:
            for cur in sorted({r["currency"] for r in pnl}):
                rows = [r for r in pnl if r["currency"] == cur]
                ws.append([self._cell("Итого", bold=True), None, cur, money(sum(r["pnl"] for r in rows), True),
                           sum(r["trades"] for r in rows), sum(r["closed"] for r in rows)])

        if results is None:
            return
        title("Финансовый результат по счёту — всё в USD, по закрытым дням Unity")
        head("Счёт", "Клиент", "С даты", "По дату", "Активы на начало", "Cash in", "Cash out",
             "Переводы между счетами", "Активы на конец", "Финансовый результат", "Примечание")
        ok = [r for r in results if "result" in r]
        for r in results:
            if "result" not in r:
                ws.append([*who(r["account"]), *[None] * 8, r["note"]])
                continue
            ws.append([*who(r["account"]), self._cell(_day(r["from"]), "dd.mm.yyyy"), self._cell(_day(r["to"]), "dd.mm.yyyy"),
                       money(r["start"]), money(r["cash_in"]), money(r["cash_out"]), money(r["transfers"]),
                       money(r["end"]), money(r["result"], True), r["note"]])
        if len(ok) > 1:
            total = lambda k: money(sum(r[k] for r in ok), True)  # noqa: E731
            ws.append([self._cell("Итого", bold=True), None, None, None, total("start"), total("cash_in"),
                       total("cash_out"), total("transfers"), total("end"), total("result")])
        ws.append(["Результат = активы на конец − активы на начало − cash in + cash out − переводы. "
                   "В него входят закрытые сделки, переоценка открытых позиций, комиссии, свопы и дивиденды, "
                   "поэтому он отличается от Closed P/L."])

        title("Cash in / cash out по транзакциям — в валюте операции")
        head("Счёт", "Клиент", "Тип", "Валюта", "Сумма", "Операций")
        groups: dict = {}
        for f in flows:
            groups.setdefault((f["account"], f["type"], f["currency"]), []).append(f["amount"])
        for (acc, kind, cur), amounts in sorted(groups.items()):
            ws.append([*who(acc), TYPE_LABEL.get(kind, kind), cur, money(sum(amounts)), len(amounts)])
        if not groups:
            ws.append(["Операций за период нет"])

    def save(self, path: Path):
        self._filter(self.ws, COLUMNS, (self.rows - 1) % SHEET_ROWS + 1 if self.rows else 0)
        self.wb.save(path)

    def discard(self):
        """Временные файлы листов openpyxl удаляет только при save()."""
        for ws in self.wb.worksheets:
            try:
                ws.close()
                ws._writer.cleanup()
            except Exception as e:
                log.debug("trade export cleanup: %s", e)


# ── задание ──────────────────────────────────────────────────────────────────

def _error_text(e: Exception) -> str:
    if isinstance(e, (StopExport, unity.UnityRateLimitError, requests.HTTPError)):
        return str(e)
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return "Нет связи с Unity API"
    return "Внутренняя ошибка выгрузки — подробности в логе сервера"


def run(export_id: int, base_url: str, token: str, ids: list[str], names: dict[str, str],
        date_from: date, date_to: date, with_finance: bool) -> None:
    def save_state(**fields):
        if not db.update_active(export_id, **fields):
            raise Cancelled

    def explain(e: Exception) -> str:
        if not isinstance(e, StopExport):
            log.warning("trade export %s: %s", export_id, e, exc_info=not isinstance(e, requests.RequestException))
        return _error_text(e)

    book, part = None, DATA_DIR / f"{export_id}.part"
    try:
        save_state(status="running", message="Загружаю сделки")
        cleanup()
        book = _Book(names)
        instruments, pnl, done_to, short, problem = {}, {}, None, 0, None
        assets: dict = {}
        fetch = lambda f, t, o: unity.get_trades_page(base_url, token, ids, f, t, o)  # noqa: E731
        try:
            assets = _retry(unity.get_assets, base_url, token)
            for trades, end, missed in _walk(fetch, token, date_from, date_to, lambda n: save_state(rows_count=book.rows + n)):
                new = {t.get("instrumentId") for t in trades} - instruments.keys() - {None}
                if new:
                    instruments.update(_retry(unity.get_instrument_details, base_url, token, list(new)))
                for t in sorted(trades, key=lambda t: (str(t.get("tradeDate")), str(t.get("transactTime")))):
                    instrument = instruments.get(t.get("instrumentId")) or {}
                    quote_asset = instrument.get("quoteAssetId")
                    currency = assets.get(quote_asset) or (f"#{quote_asset}" if quote_asset else "?")
                    book.add(t, instrument, currency)
                    row = pnl.setdefault((str(t.get("accountId")), currency), {"pnl": 0.0, "trades": 0, "closed": 0})
                    row["trades"] += 1
                    if t.get("closedPnl") is not None:
                        row["pnl"] += _num(t["closedPnl"])
                        row["closed"] += 1 if _num(t["closedPnl"]) else 0
                done_to, short = end, short + missed
                save_state(done_to=done_to, rows_count=book.rows)
        except Cancelled:
            raise
        except Exception as e:
            problem = explain(e)

        if done_to is None:
            save_state(status="error", message=problem)
            return
        notes = []
        if problem:
            notes.append(f"Выгружено только по {done_to:%d.%m.%Y}. {problem}.")
        if short:
            notes.append(f"Unity сообщил на {short} сделок больше, чем отдал, — проверьте выгрузку.")

        flows, results = [], None
        if with_finance:
            save_state(message="Загружаю историю баланса и cash in / cash out")
            try:
                flows, results = _load_finance(base_url, token, ids, date_from, done_to, assets)
            except Exception as e:
                reason = explain(e)
                notes.append("Финансовый результат не загружен"
                             + (" по той же причине." if problem else f": {reason}."))
        pnl_rows = [{"account": acc, "currency": cur, **v, "pnl": round(v["pnl"], 2)}
                    for (acc, cur), v in sorted(pnl.items())]

        save_state(message="Сохраняю файл")
        if results is not None:
            book.add_flows(flows)
        book.write_summary([
            ("Период", f"{date_from:%d.%m.%Y} — {done_to:%d.%m.%Y}"),
            ("Сделок (DIRECT)", book.rows),
            ("Сформировано", f"{datetime.now(TZ):%d.%m.%Y %H:%M} (UTC+5)"),
            *([("Внимание", " ".join(notes))] if notes else []),
        ], pnl_rows, results, flows)
        name = f"trades_{ids[0]}{f'_+{len(ids) - 1}' if len(ids) > 1 else ''}_{date_from}_{done_to}_{export_id}.xlsx"
        book.save(part)
        size = part.stat().st_size
        part.replace(DATA_DIR / name)
        try:
            save_state(status="partial" if notes else "done", file_name=name, file_size=size, rows_count=book.rows,
                       message=" ".join(notes) or None,
                       summary=to_jsonb({"names": names, "pnl": pnl_rows, "results": results}))
        except Cancelled:
            (DATA_DIR / name).unlink(missing_ok=True)
            raise
    except Cancelled:
        log.info("trade export %s: отменена", export_id)
    except Exception:
        log.exception("trade export %s", export_id)
        try:
            db.update_active(export_id, status="error", message="Внутренняя ошибка выгрузки — подробности в логе сервера")
        except Exception as e:
            log.error("trade export %s: не удалось записать ошибку: %s", export_id, e)
    finally:
        if book:
            book.discard()
        part.unlink(missing_ok=True)


def start(export_id: int, *args) -> None:
    """Лимит Unity общий, поэтому выгрузки идут по одной, остальные ждут очереди."""
    def job():
        with _one_at_a_time:
            run(export_id, *args)
    threading.Thread(target=job, name=f"trade-export-{export_id}", daemon=True).start()


def cleanup() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name in db.expire_files(KEEP_DAYS):
        (DATA_DIR / name).unlink(missing_ok=True)


def recover() -> None:
    """При старте backend."""
    db.fail_interrupted()
    cleanup()
    for f in DATA_DIR.glob("*.part"):
        f.unlink(missing_ok=True)
