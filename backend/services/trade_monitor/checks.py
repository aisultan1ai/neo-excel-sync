"""Правила поиска аномалий в сделках, эталонных ценах, параметрах инструментов и балансах.

Только чистые функции: на вход — уже загруженные данные, на выход — список алертов
и обогащённые строки сделок для Excel. Сеть и БД здесь не используются.

Алерт — dict:
    key        уникальный ключ (по нему алерт не дублируется между запусками)
    kind       тип (см. KINDS), severity: critical | warning
    title      заголовок, text — подробности одной-двумя строками
    account_id, instrument_id, ticker, trade_id, event_date, details
"""
from __future__ import annotations

import statistics
from bisect import bisect_left
from collections import defaultdict
from datetime import date

KINDS = {
    "price_invalid":      "Цена сделки ≤ 0",
    "price_vs_eod":       "Цена сделки не совпадает с эталоном",
    "price_vs_peers":     "Цена сделки отличается от других сделок",
    "eod_jump":           "Резкий скачок эталонной цены",
    "eod_invalid":        "Эталонная цена ≤ 0",
    "qty_invalid":        "Некорректное количество",
    "qty_min_size":       "Количество меньше минимального лота",
    "qty_outlier":        "Аномальное количество",
    "amount_mismatch":    "Сумма ≠ количество × цена",
    "big_notional":       "Крупная сделка",
    "pnl_big":            "Аномальный PnL",
    "commission":         "Аномальная комиссия",
    "instrument_changed": "Изменены параметры инструмента",
    "balance_jump":       "Резкое изменение баланса",
}

# параметры инструмента, изменение которых ломает цены/суммы
WATCH_FIELDS = ("lotSize", "priceUnit", "mpi", "pipSize", "minOrderSize",
                "quoteAssetId", "baseAssetId", "isInverse", "leverageFactor", "category")

_SCALES = ((1000, "×1000"), (100, "×100"), (10, "×10"), (0.1, "÷10"), (0.01, "÷100"), (0.001, "÷1000"))


# ── вспомогательное ──────────────────────────────────────────────────────────

def _f(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def fmt_num(v, max_dec: int = 6) -> str:
    if v is None:
        return "—"
    v = float(v)
    if v == 0:
        return "0"
    a = abs(v)
    dec = 2 if a >= 100 else 4 if a >= 1 else max_dec
    s = f"{v:,.{dec}f}".replace(",", " ")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def fmt_pct(dev: float | None) -> str:
    return "—" if dev is None else f"{dev * 100:+.1f}%"


def scale_hint(ratio: float | None) -> str | None:
    """Похоже ли отношение двух цен на ошибку порядка (×100, ÷100 …) или на обратную котировку."""
    if not ratio or ratio <= 0:
        return None
    for k, label in _SCALES:
        if abs(ratio / k - 1) <= 0.15:
            return label
    return None


def inverse_hint(price: float | None, ref: float | None) -> bool:
    """price ≈ 1/ref — котировка перевёрнута (USD/KZT вместо KZT/USD)."""
    if not price or not ref or price <= 0 or ref <= 0:
        return False
    if abs(ref - 1) < 0.2:          # около 1 — инверсию от нормы не отличить
        return False
    return abs(price * ref - 1) <= 0.1


def _dev(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return a / b - 1


def _severity(dev: float | None, thr: float, hint: str | None) -> str:
    if hint or (dev is not None and abs(dev) >= max(3 * thr, 0.5)):
        return "critical"
    return "warning"


def price_threshold(cfg: dict, category: str | None) -> float:
    m = cfg.get("price_dev_pct") or {}
    v = m.get(category or "") if category else None
    if v is None:
        v = m.get("default", 15)
    return float(v) / 100


class EodBook:
    """Эталонные цены по дням: {date: {instrument_id: rate}}."""

    def __init__(self, by_date: dict[date, dict[int, float]]):
        self.by_date = {d: r for d, r in by_date.items() if r}
        self.dates = sorted(self.by_date)

    def on(self, iid: int, d: date) -> float | None:
        return (self.by_date.get(d) or {}).get(iid)

    def prev(self, iid: int, d: date, max_back: int = 10) -> tuple[date | None, float | None]:
        """Последняя эталонная цена строго ДО даты d (предыдущий торговый день)."""
        i = bisect_left(self.dates, d) - 1
        steps = 0
        while i >= 0 and steps < max_back:
            dd = self.dates[i]
            r = self.by_date[dd].get(iid)
            if r is not None:
                return dd, r
            i -= 1
            steps += 1
        return None, None


def _instr_label(instr: dict | None, iid) -> str:
    if not instr:
        return f"id {iid}"
    return instr.get("ticker") or instr.get("code") or instr.get("name") or f"id {iid}"


def _ddmm(d) -> str:
    if not d:
        return "—"
    s = str(d)[:10]
    return f"{s[8:10]}.{s[5:7]}"


# ── сделки ───────────────────────────────────────────────────────────────────

def check_trades(
    trades: list[dict],
    instruments: dict[int, dict],
    eod: EodBook,
    cfg: dict,
    balances: dict[int, dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Проверки по сделкам. Возвращает (алерты, строки для Excel)."""
    checks = cfg.get("checks") or {}
    balances = balances or {}
    alerts: list[dict] = []
    rows: list[dict] = []

    # группы для сравнения с другими сделками того же инструмента
    peer_prices: dict[tuple, list[float]] = defaultdict(list)
    peer_amounts: dict[int, list[float]] = defaultdict(list)
    for t in trades:
        iid, p, a = t.get("instrumentId"), _f(t.get("price")), _f(t.get("amount"))
        if iid is None:
            continue
        if p and p > 0:
            peer_prices[(iid, t.get("tradeDate"))].append(p)
        if a and a > 0:
            peer_amounts[iid].append(a)
    peer_median = {k: statistics.median(v) for k, v in peer_prices.items() if len(v) >= int(cfg.get("peer_min_trades", 3))}
    amount_median = {k: statistics.median(v) for k, v in peer_amounts.items() if len(v) >= 5}

    peer_thr = float(cfg.get("peer_dev_pct", 20)) / 100
    qty_ratio = float(cfg.get("qty_outlier_ratio", 100))
    tol = float(cfg.get("amount_tolerance_pct", 3)) / 100
    max_notional = float(cfg.get("max_trade_notional") or 0)
    pnl_abs = float(cfg.get("pnl_abs") or 0)
    pnl_bal_pct = float(cfg.get("pnl_balance_pct") or 0) / 100
    comm_pct = float(cfg.get("commission_pct") or 0) / 100

    for t in trades:
        tid = str(t.get("id"))
        acc = t.get("accountId")
        iid = t.get("instrumentId")
        instr = instruments.get(iid) or {}
        ticker = _instr_label(instr, iid)
        category = instr.get("category")
        td_raw = t.get("tradeDate")
        try:
            td = date.fromisoformat(str(td_raw)[:10]) if td_raw else None
        except ValueError:
            td = None
        price, amount = _f(t.get("price")), _f(t.get("amount"))
        quote_amount, comm = _f(t.get("quoteAmount")), _f(t.get("commission"))
        pnl, markup = _f(t.get("closedPnl")), _f(t.get("markupAmount")) or 0.0
        side = t.get("side") or ""
        flags: list[str] = []

        ref_prev_date, ref_prev = eod.prev(iid, td) if td else (None, None)
        ref_day = eod.on(iid, td) if td else None
        dev_prev, dev_day = _dev(price, ref_prev), _dev(price, ref_day)
        thr = price_threshold(cfg, category)
        pm = peer_median.get((iid, td_raw))
        dev_peer = _dev(price, pm)

        base = {
            "account_id": acc, "instrument_id": iid, "ticker": ticker, "trade_id": tid,
            "event_date": str(td) if td else None,
        }
        head = f"Счёт {acc} · {ticker} · {side} {fmt_num(amount)} @ {fmt_num(price)}"
        refs_txt = (f"Эталон EOD {_ddmm(ref_prev_date)}: {fmt_num(ref_prev)} ({fmt_pct(dev_prev)})"
                    + (f" · EOD {_ddmm(td)}: {fmt_num(ref_day)} ({fmt_pct(dev_day)})" if ref_day is not None else ""))
        trade_details = {
            "side": side, "amount": amount, "price": price, "quote_amount": quote_amount,
            "commission": comm, "closed_pnl": pnl, "transact_time": t.get("transactTime"),
            "category": category, "price_unit": instr.get("priceUnit"), "lot_size": instr.get("lotSize"),
            "ref_prev_date": str(ref_prev_date) if ref_prev_date else None, "ref_prev": ref_prev,
            "ref_day": ref_day, "dev_prev": dev_prev, "dev_day": dev_day,
            "peer_median": pm, "dev_peer": dev_peer, "order_id": t.get("orderId"),
        }

        def add(kind, severity, text, **extra):
            flags.append(kind)
            alerts.append({**base, "key": f"{kind}:{tid}", "kind": kind, "severity": severity,
                           "title": KINDS[kind], "text": f"{head}\n{text}",
                           "details": {**trade_details, **extra}})

        # 1. цена против эталона (сравниваем с ценой ПРЕДЫДУЩЕГО дня, чтобы скачок эталона
        #    в день сделки не «узаконил» ошибочную цену)
        price_flagged = False
        if price is not None and price <= 0:
            add("price_invalid", "critical", "Цена сделки нулевая или отрицательная")
            price_flagged = True
        elif checks.get("price_vs_eod", True) and price:
            ref, dev = (ref_prev, dev_prev) if ref_prev else (ref_day, dev_day)
            if ref and dev is not None and abs(dev) > thr:
                ratio = price / ref
                hint = scale_hint(ratio) or ("1/x — перевёрнутая котировка" if inverse_hint(price, ref) else None)
                txt = refs_txt + f" · порог ±{thr * 100:g}%"
                if hint:
                    txt += f"\nПохоже на ошибку масштаба: {hint}"
                if instr.get("priceUnit") and instr.get("priceUnit") != "CURRENCY_PER_UNIT":
                    txt += f" · priceUnit={instr.get('priceUnit')}"
                add("price_vs_eod", _severity(dev, thr, hint), txt, hint=hint)
                price_flagged = True

        # 2. цена против медианы других сделок по тому же инструменту за день
        if (checks.get("price_vs_peers", True) and not price_flagged and price and pm
                and dev_peer is not None and abs(dev_peer) > peer_thr):
            hint = scale_hint(price / pm)
            n = len(peer_prices[(iid, td_raw)])
            add("price_vs_peers", _severity(dev_peer, peer_thr, hint),
                f"Медиана {n} сделок за день: {fmt_num(pm)} ({fmt_pct(dev_peer)}) · {refs_txt}"
                + (f"\nПохоже на ошибку масштаба: {hint}" if hint else ""), hint=hint)

        # 3. количество
        if checks.get("qty", True):
            min_size = _f(instr.get("minOrderSize"))
            med = amount_median.get(iid)
            if amount is None or amount <= 0:
                add("qty_invalid", "critical", f"Количество: {fmt_num(amount)}")
            elif min_size and amount < min_size * 0.999:
                add("qty_min_size", "warning", f"Количество {fmt_num(amount)} < minOrderSize {fmt_num(min_size)}")
            elif med and amount / med >= qty_ratio:
                add("qty_outlier", "warning",
                    f"Количество в {amount / med:,.0f} раз больше медианы по инструменту ({fmt_num(med)})".replace(",", " "))

        # 4. согласованность: quoteAmount ≈ amount × price (× lotSize, ÷100 для пенсов/облигаций)
        if checks.get("amount_mismatch", True) and amount and price and quote_amount:
            lot = _f(instr.get("lotSize")) or 1.0
            base_q = abs(amount * price)
            mults = {1.0, lot, 0.01, lot / 100}
            expected = [base_q * m for m in mults if m > 0]
            q = abs(quote_amount)
            best = min(expected, key=lambda e: abs(q - e))
            allowed = best * tol + abs(markup) + abs(comm or 0)
            if abs(q - best) > allowed:
                add("amount_mismatch", "warning",
                    f"quoteAmount {fmt_num(quote_amount)}, ожидалось ≈ {fmt_num(base_q)}"
                    + (f" (× lotSize {fmt_num(lot)} = {fmt_num(base_q * lot)})" if lot != 1 else ""),
                    expected=base_q)

        # 5. крупная сделка (в валюте котировки инструмента)
        if checks.get("big_notional", True) and max_notional and quote_amount and abs(quote_amount) >= max_notional:
            add("big_notional", "warning",
                f"Сумма сделки {fmt_num(quote_amount)} (в валюте котировки) ≥ {fmt_num(max_notional)}")

        # 6. реализованный PnL
        if checks.get("pnl", True) and pnl:
            bal = _f((balances.get(acc) or {}).get("balance")) if acc is not None else None
            big_abs = pnl_abs and abs(pnl) >= pnl_abs
            big_rel = pnl_bal_pct and bal and bal > 0 and abs(pnl) >= pnl_bal_pct * bal and abs(pnl) >= 1000
            if big_abs or big_rel:
                parts = [f"closedPnl {fmt_num(pnl)}"]
                if bal:
                    parts.append(f"{abs(pnl) / bal * 100:.0f}% от баланса {fmt_num(bal)}")
                add("pnl_big", "critical" if (big_abs and big_rel) else "warning", " · ".join(parts), balance=bal)

        # 7. комиссия
        if checks.get("commission", True) and comm is not None:
            if comm < 0:
                add("commission", "warning", f"Отрицательная комиссия: {fmt_num(comm)}")
            elif comm_pct and quote_amount and abs(quote_amount) > 0 and comm > comm_pct * abs(quote_amount):
                add("commission", "warning",
                    f"Комиссия {fmt_num(comm)} = {comm / abs(quote_amount) * 100:.1f}% от суммы {fmt_num(quote_amount)}")

        rows.append({**trade_details, "trade_id": tid, "account_id": acc, "instrument_id": iid, "ticker": ticker,
                     "trade_date": str(td_raw or ""), "flags": flags})

    return alerts, rows


# ── эталонные цены ───────────────────────────────────────────────────────────

def check_eod_jumps(
    eod: EodBook, dates: list[date], instruments: dict[int, dict], cfg: dict,
    scope_ids: set[int] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Скачки эталонной цены день-к-дню (20 → 0.02 и наоборот).
    scope_ids=None — все инструменты, по которым есть EOD."""
    if not (cfg.get("checks") or {}).get("eod_jump", True):
        return [], []
    thr = float(cfg.get("eod_jump_pct", 40)) / 100
    alerts, rows = [], []
    for d in dates:
        today = eod.by_date.get(d) or {}
        for iid, rate in today.items():
            if scope_ids is not None and iid not in scope_ids:
                continue
            prev_d, prev = eod.prev(iid, d)
            instr = instruments.get(iid) or {}
            ticker = _instr_label(instr, iid)
            base = {"account_id": None, "instrument_id": iid, "ticker": ticker, "trade_id": None,
                    "event_date": str(d)}
            if rate is None or rate <= 0:
                alerts.append({**base, "key": f"eod_invalid:{iid}:{d}", "kind": "eod_invalid", "severity": "critical",
                               "title": KINDS["eod_invalid"],
                               "text": f"{ticker} · EOD {_ddmm(d)} = {fmt_num(rate)} (был {fmt_num(prev)} на {_ddmm(prev_d)})",
                               "details": {"rate": rate, "prev_rate": prev, "prev_date": str(prev_d) if prev_d else None}})
                continue
            if not prev or prev <= 0:
                continue
            dev = rate / prev - 1
            if abs(dev) <= thr:
                continue
            hint = scale_hint(rate / prev) or ("1/x — перевёрнутая котировка" if inverse_hint(rate, prev) else None)
            txt = (f"{ticker} · EOD {_ddmm(prev_d)}: {fmt_num(prev)} → {_ddmm(d)}: {fmt_num(rate)} "
                   f"({fmt_pct(dev)}, порог ±{thr * 100:g}%)")
            if hint:
                txt += f"\nПохоже на ошибку масштаба: {hint}"
            alerts.append({**base, "key": f"eod_jump:{iid}:{d}", "kind": "eod_jump",
                           "severity": _severity(dev, thr, hint), "title": KINDS["eod_jump"], "text": txt,
                           "details": {"rate": rate, "prev_rate": prev, "prev_date": str(prev_d), "dev": dev,
                                       "hint": hint, "category": instr.get("category")}})
            rows.append({"instrument_id": iid, "ticker": ticker, "date": str(d), "prev_date": str(prev_d),
                         "prev_rate": prev, "rate": rate, "dev": dev, "hint": hint})
    return alerts, rows


# ── параметры инструментов ───────────────────────────────────────────────────

def check_instrument_changes(old: dict[int, dict], new: dict[int, dict], cfg: dict, today: date) -> list[dict]:
    if not (cfg.get("checks") or {}).get("instrument_changed", True):
        return []
    alerts = []
    for iid, n in new.items():
        o = old.get(iid)
        if not o:
            continue
        changes = {f: (o.get(f), n.get(f)) for f in WATCH_FIELDS if o.get(f) != n.get(f) and f in n}
        if not changes:
            continue
        ticker = _instr_label(n, iid)
        sig = ";".join(f"{f}={v[1]}" for f, v in sorted(changes.items()))
        critical = any(f in changes for f in ("lotSize", "priceUnit", "quoteAssetId", "baseAssetId", "isInverse"))
        alerts.append({
            "key": f"instrument_changed:{iid}:{sig}", "kind": "instrument_changed",
            "severity": "critical" if critical else "warning", "title": KINDS["instrument_changed"],
            "account_id": None, "instrument_id": iid, "ticker": ticker, "trade_id": None, "event_date": str(today),
            "text": f"{ticker}: " + "; ".join(f"{f} {v[0]} → {v[1]}" for f, v in changes.items()),
            "details": {"changes": {f: {"old": v[0], "new": v[1]} for f, v in changes.items()}},
        })
    return alerts


# ── балансы ──────────────────────────────────────────────────────────────────

def balance_candidate(prev: float | None, cur: float | None, cfg: dict) -> bool:
    """Первичный отбор (без учёта ввода/вывода) — нужна ли детализация по счёту."""
    if prev is None or cur is None:
        return False
    delta = cur - prev
    lo = float(cfg.get("balance_min") or 0)
    if max(abs(prev), abs(cur)) < lo:
        return False
    abs_thr = float(cfg.get("balance_jump_abs") or 0)
    ratio = float(cfg.get("balance_jump_ratio") or 0)
    if abs_thr and abs(delta) >= abs_thr:
        return True
    if ratio and ratio > 1 and abs(delta) >= lo:
        if prev <= 0 < cur or cur <= 0 < prev:
            return True
        if prev > 0 and cur > 0 and (cur / prev >= ratio or prev / cur >= ratio):
            return True
    return False


def balance_alert(acc: int, name: str | None, prev_date, prev: float, cur_date, cur: float,
                  external: float | None, cfg: dict) -> dict | None:
    """Алерт, если изменение баланса не объясняется вводом/выводом средств."""
    explained = external or 0.0
    unexplained = (cur - prev) - explained
    if not balance_candidate(prev, prev + unexplained, cfg):
        return None
    abs_thr = float(cfg.get("balance_jump_abs") or 0)
    ratio_txt = f" (×{cur / prev:.1f})" if prev and prev > 0 and cur > 0 else ""
    text = (f"Счёт {acc}\n"
            f"Баланс {_ddmm(prev_date)}: {fmt_num(prev)} → {_ddmm(cur_date)}: {fmt_num(cur)}{ratio_txt}\n"
            f"Изменение {fmt_num(cur - prev)}, ввод/вывод {fmt_num(explained)}, не объяснено {fmt_num(unexplained)}")
    return {
        "key": f"balance_jump:{acc}:{cur_date}", "kind": "balance_jump",
        "severity": "critical" if (abs_thr and abs(unexplained) >= abs_thr) else "warning",
        "title": KINDS["balance_jump"], "account_id": acc, "instrument_id": None, "ticker": None,
        "trade_id": None, "event_date": str(cur_date), "text": text,
        "details": {"prev_date": str(prev_date), "prev_balance": prev, "balance": cur,
                    "external_transfers": external, "unexplained": unexplained, "account_name": name},
    }
