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
from datetime import date, timedelta

KINDS = {
    "price_vs_market":    "Цена сделки не совпадает с рынком",
    "price_invalid":      "Цена сделки ≤ 0",
    "qty_invalid":        "Количество ≤ 0",
    "amount_mismatch":    "Сумма ≠ количество × цена",
    "commission":         "Отрицательная комиссия",
    "eod_jump":           "Резкий скачок эталонной цены",
    "eod_invalid":        "Эталонная цена ≤ 0",
    "instrument_changed": "Изменены параметры инструмента",
    "balance_jump":       "Резкое изменение баланса",
    "transfer":           "Перевод между счетами",
}

# параметры инструмента, изменение которых ломает цены/суммы
WATCH_FIELDS = ("lotSize", "priceUnit", "mpi", "pipSize", "minOrderSize",
                "quoteAssetId", "baseAssetId", "isInverse", "leverageFactor", "category")

# EOD старше стольких дней (Unity не закрыл дни) для порога ±N% не годится — цена могла уйти;
# для поиска ошибок масштаба (×100, ÷100) такой эталон всё равно используется.
EOD_MAX_AGE_DAYS = 4
# Цена в столько раз выше/ниже любого эталона (даже устаревшего) — аномалия всегда: так рынок за
# несколько дней не ходит, это ошибка цены/масштаба, даже если она не совпала с «ровным» ×10/×100.
EXTREME_RATIO = 3.0
# Опцион за день может честно измениться в 3 раза; то же для инструментов, чьих параметров Unity не отдал
# (в основном это опционы и фьючерсы).
EXTREME_RATIO_OPTIONS = 10.0
# Нет свежего EOD — грубые ошибки (в EXTREME_RATIO+ раз) ищем по ценам сделок прошлых дней: медиана
# дневных медиан за последние HISTORY_POINTS торговых дней инструмента. Несколько дней, а не один, —
# чтобы один день со сломанной ценой не стал эталоном для следующего.
HISTORY_POINTS = 3
HISTORY_MAX_AGE_DAYS = 10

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

def _median_map(groups: dict, min_n: int) -> dict:
    return {k: (statistics.median(v), len(v)) for k, v in groups.items() if len(v) >= min_n}


def _day_prices(trades: list[dict], min_amount: float) -> dict[tuple, list[float]]:
    """{(instrumentId, 'YYYY-MM-DD'): [цены]} — без мелких сделок: цена у них искажена округлением."""
    out: dict[tuple, list[float]] = defaultdict(list)
    for t in trades:
        iid, p = t.get("instrumentId"), _f(t.get("price"))
        if iid is None or not p or p <= 0:
            continue
        size = _f(t.get("quoteAmount"))
        size = abs(size) if size is not None else abs((_f(t.get("amount")) or 0) * p)
        if min_amount and size < min_amount:
            continue
        out[(iid, str(t.get("tradeDate") or "")[:10])].append(p)
    return out


def daily_medians(trades: list[dict], cfg: dict) -> dict[date, dict[int, float]]:
    """{дата: {instrumentId: медиана цен сделок}} — история цен на случай, когда нет EOD."""
    out: dict[date, dict[int, float]] = defaultdict(dict)
    for (iid, d), prices in _day_prices(trades, float(cfg.get("min_trade_amount") or 0)).items():
        if d:
            out[date.fromisoformat(d)][iid] = statistics.median(prices)
    return dict(out)


class PriceHistory:
    """Цены сделок прошлых дней: {дата: {instrumentId: медиана}}."""

    def __init__(self, by_date: dict[date, dict[int, float]]):
        self.points: dict[int, list[tuple[date, float]]] = defaultdict(list)
        for d in sorted(by_date):
            for iid, p in by_date[d].items():
                self.points[iid].append((d, p))

    def ref(self, iid, d: date) -> tuple[date | None, float | None, int]:
        """(последний день со сделками до d, медиана последних HISTORY_POINTS дней, сколько дней взято)."""
        first = d - timedelta(days=HISTORY_MAX_AGE_DAYS)
        pts = [(dd, p) for dd, p in self.points.get(iid, []) if first <= dd < d][-HISTORY_POINTS:]
        if not pts:
            return None, None, 0
        return pts[-1][0], statistics.median(p for _, p in pts), len(pts)


def check_trades(
    trades: list[dict],
    instruments: dict[int, dict],
    eod: EodBook,
    cfg: dict,
    history: dict[date, dict[int, float]] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Проверки по сделкам. Возвращает (алерты, строки для Excel).

    Цена сравнивается с двумя эталонами:
      * EOD Unity предыдущего дня (если его нет — EOD дня сделки);
      * медиана цен других сделок этого инструмента за день (если их меньше peer_min_trades —
        медиана сделок за соседние дни, ±1 день: за неделю цена волатильной бумаги уходит далеко).
    Аномалия — когда цена отличается от ВСЕХ доступных эталонов больше порога категории:
    если рынок реально сдвинулся или эталон Unity устарел, другие сделки клиентов это подтверждают.
    Грубая ошибка (в 3+ раза, ×100, ÷100, перевёрнутая котировка) — аномалия всегда. Её определяет
    главный эталон: свежий EOD → цены сделок прошлых дней (history + дни самого периода) → EOD последнего
    закрытого дня → другие сделки за день. Сделки того же дня — в последнюю очередь: если весь день
    торговали по сломанной цене, они эту цену только подтвердят.
    Сделки меньше min_trade_amount (в валюте котировки) по цене и сумме не проверяются."""
    checks = cfg.get("checks") or {}
    alerts: list[dict] = []
    rows: list[dict] = []

    min_amount = float(cfg.get("min_trade_amount") or 0)
    min_peers = max(int(cfg.get("peer_min_trades") or 3), 2)
    tol = float(cfg.get("amount_tolerance_pct", 3)) / 100

    day_prices = _day_prices(trades, min_amount)
    hist = PriceHistory({**(history or {}), **daily_medians(trades, cfg)})
    day_median = _median_map(day_prices, min_peers)
    near_cache: dict[tuple, tuple | None] = {}

    def near_median(iid, d: date) -> tuple | None:
        """Медиана цен сделок инструмента за d-1 … d+1 (если за сам день сделок мало)."""
        key = (iid, d)
        if key not in near_cache:
            prices = [p for k in (-1, 0, 1) for p in day_prices.get((iid, (d + timedelta(days=k)).isoformat()), [])]
            near_cache[key] = (statistics.median(prices), len(prices)) if len(prices) >= min_peers else None
        return near_cache[key]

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
        markup = _f(t.get("markupAmount")) or 0.0
        side = t.get("side") or ""
        flags: list[str] = []

        ref_prev_date, ref_prev = eod.prev(iid, td) if td else (None, None)
        ref_day = eod.on(iid, td) if td else None
        eod_ref, eod_ref_date = (ref_prev, ref_prev_date) if ref_prev else (ref_day, td if ref_day else None)
        dev_prev, dev_day = _dev(price, ref_prev), _dev(price, ref_day)
        dev_eod = _dev(price, eod_ref)
        eod_stale = bool(eod_ref_date and td and (td - eod_ref_date).days > EOD_MAX_AGE_DAYS)
        near = near_median(iid, td) if td else None
        if td and (iid, td.isoformat()) in day_median:
            peer, peer_n = day_median[(iid, td.isoformat())]
            peer_scope = "день"
        elif near:
            peer, peer_n = near
            peer_scope = "±1 день"
        else:
            peer, peer_n, peer_scope = None, 0, None
        dev_peer = _dev(price, peer)
        thr = price_threshold(cfg, category)
        # цены прошлых дней нужны, только когда нет свежего EOD
        hist_date, hist_ref, hist_n = (hist.ref(iid, td) if td and (eod_ref is None or eod_stale)
                                       else (None, None, 0))
        dev_hist = _dev(price, hist_ref)
        # «Мелкая» — по количеству × рыночной цене, а не по сумме самой сделки: при ошибке ÷100
        # сумма тоже становится в 100 раз меньше, и такую сделку нельзя пропускать.
        est = max([abs(quote_amount or 0)] + [abs((amount or 0) * r) for r in (eod_ref, hist_ref, peer) if r])
        small = bool(min_amount) and est < min_amount

        base = {
            "account_id": acc, "instrument_id": iid, "ticker": ticker, "trade_id": tid,
            "event_date": str(td) if td else None,
        }
        head = f"Счёт {acc} · {ticker} · {side} {fmt_num(amount)} @ {fmt_num(price)}"
        refs = []
        if eod_ref is not None:
            last_closed = eod_stale and eod.dates and eod_ref_date == eod.dates[-1]
            stale_txt = " (последний закрытый день)" if last_closed else " (устарел)" if eod_stale else ""
            refs.append(f"EOD {_ddmm(eod_ref_date)}{stale_txt}: {fmt_num(eod_ref)} ({fmt_pct(dev_eod)})")
        if hist_ref is not None:
            refs.append(f"сделки прошлых дней (по {_ddmm(hist_date)}): {fmt_num(hist_ref)} ({fmt_pct(dev_hist)})")
        if peer is not None:
            refs.append(f"медиана {peer_n} сделок за {peer_scope}: "
                        f"{fmt_num(peer)} ({fmt_pct(dev_peer)})")
        refs_txt = " · ".join(refs) if refs else "эталонов нет"
        trade_details = {
            "side": side, "amount": amount, "price": price, "quote_amount": quote_amount,
            "commission": comm, "closed_pnl": _f(t.get("closedPnl")), "transact_time": t.get("transactTime"),
            "category": category, "price_unit": instr.get("priceUnit"), "lot_size": instr.get("lotSize"),
            "ref_prev_date": str(ref_prev_date) if ref_prev_date else None, "ref_prev": ref_prev,
            "ref_day": ref_day, "dev_prev": dev_prev, "dev_day": dev_day,
            "peer_median": peer, "peer_scope": peer_scope, "peer_n": peer_n, "dev_peer": dev_peer,
            "hist_ref": hist_ref, "hist_date": str(hist_date) if hist_date else None, "hist_days": hist_n,
            "dev_hist": dev_hist,
            "order_id": t.get("orderId"), "small": small, "instrument_known": bool(instr), "eod_stale": eod_stale,
        }

        def add(kind, severity, text, **extra):
            flags.append(kind)
            alerts.append({**base, "key": f"{kind}:{tid}", "kind": kind, "severity": severity,
                           "title": KINDS[kind], "text": f"{head}\n{text}",
                           "details": {**trade_details, **extra}})

        # 1. некорректные цена / количество — проверяем у всех сделок, даже мелких
        if checks.get("invalid", True):
            if price is not None and price <= 0:
                add("price_invalid", "critical", "Цена сделки нулевая или отрицательная")
            if amount is None or amount <= 0:
                add("qty_invalid", "critical", f"Количество: {fmt_num(amount)}")

        # 2. цена против рынка (EOD Unity + другие сделки)
        if checks.get("price", True) and price and price > 0 and not small and (eod_ref or hist_ref or peer):
            fresh_eod = None if eod_stale else eod_ref
            main_ref = fresh_eod or hist_ref or eod_ref or peer
            ratio = price / main_ref
            limit = EXTREME_RATIO_OPTIONS if category == "OP" or not instr else EXTREME_RATIO
            extreme = ratio >= limit or ratio <= 1 / limit
            hint = scale_hint(ratio) or ("1/x — перевёрнутая котировка" if inverse_hint(price, main_ref) else None)
            devs = [d for d in ((None if eod_stale else dev_eod), dev_peer) if d is not None]
            if hint or extreme or (devs and all(abs(d) > thr for d in devs)):
                txt = f"{refs_txt} · порог ±{thr * 100:g}%"
                if extreme:
                    times = ratio if ratio >= 1 else 1 / ratio
                    times_txt = f"{times:.0f} раз" if times >= 10 else f"{times:.1f} раза"
                    txt += f"\nЦена в {times_txt} {'выше' if ratio >= 1 else 'ниже'} эталона {fmt_num(main_ref)}"
                if hint:
                    txt += f"\nПохоже на ошибку масштаба: {hint}"
                if instr.get("priceUnit") and instr.get("priceUnit") != "CURRENCY_PER_UNIT":
                    txt += f" · priceUnit={instr.get('priceUnit')}"
                worst = max(devs, key=abs) if devs else None
                add("price_vs_market", "critical" if extreme else _severity(worst, thr, hint), txt, hint=hint)

        # 3. согласованность: quoteAmount ≈ amount × price (× lotSize, ÷100 для пенсов/облигаций).
        #    Без параметров инструмента множитель (×50, ×100 у фьючерсов/опционов) неизвестен — пропускаем.
        if (checks.get("amount_mismatch", True) and instr and not small
                and amount and price and quote_amount):
            lot = _f(instr.get("lotSize")) or 1.0
            base_q = abs(amount * price)
            expected = [base_q * m for m in {1.0, lot, 0.01, lot / 100} if m > 0]
            q = abs(quote_amount)
            best = min(expected, key=lambda e: abs(q - e))
            allowed = best * tol + abs(markup) + abs(comm or 0) + 1.0   # +1 — округление сумм до центов
            if abs(q - best) > allowed:
                add("amount_mismatch", "warning",
                    f"quoteAmount {fmt_num(quote_amount)}, ожидалось ≈ {fmt_num(base_q)}"
                    + (f" (× lotSize {fmt_num(lot)} = {fmt_num(base_q * lot)})" if lot != 1 else ""),
                    expected=base_q)

        # 4. отрицательная комиссия
        if checks.get("commission", True) and comm is not None and comm < 0:
            add("commission", "warning", f"Отрицательная комиссия: {fmt_num(comm)}")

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


# ── переводы между счетами ───────────────────────────────────────────────────

TRANSFER_REL = {
    "own":     "между своими счетами",
    "other":   "на счёт другого клиента",
    "broker":  "со счётом брокера",
    "unknown": "владелец счёта не определён",
}


def account_label(a: dict | None) -> str | None:
    if not a:
        return None
    name = a.get("name") or a.get("clientProfileName")
    if not name:
        name = " ".join(x for x in (a.get("lastName"), a.get("firstName")) if x) or None
    return name


def transfer_relation(debit: dict | None, credit: dict | None) -> str:
    """own — один клиент (clientProfileId) с обеих сторон; broker — один из счетов внутренний счёт брокера."""
    if not debit or not credit:
        return "unknown"
    if "INTERNAL" in (debit.get("accountRelation"), credit.get("accountRelation")):
        return "broker"
    dp, cp = debit.get("clientProfileId"), credit.get("clientProfileId")
    if dp is None or cp is None:
        return "unknown"
    return "own" if dp == cp else "other"


def check_transfers(txs: list[dict], accounts: dict[int, dict], assets: dict[int, str],
                    cfg: dict) -> tuple[list[dict], list[dict]]:
    """Переводы (TRANSFER) между счетами: алерт на каждый перевод выше порога суммы.

    transfer_scope: own — только между счетами одного клиента; all — все переводы.
    Возвращает (алерты, строки для Excel)."""
    scope = cfg.get("transfer_scope") or "all"
    min_amount = float(cfg.get("transfer_min_amount") or 0)
    alerts, rows = [], []
    for t in txs:
        if t.get("transactionType") not in (None, "TRANSFER") or t.get("id") is None:
            continue
        deb, cred = t.get("debitAccountId"), t.get("creditAccountId")
        deb = int(deb) if deb is not None else None
        cred = int(cred) if cred is not None else None
        da, ca = accounts.get(deb), accounts.get(cred)
        rel = transfer_relation(da, ca)
        amount = abs(_f(t.get("amount")) or 0.0)
        cur = assets.get(int(t["assetId"])) if t.get("assetId") is not None else None
        alert = (scope == "all" or rel == "own") and amount >= min_amount
        row = {
            "transaction_id": t["id"], "date": t.get("transactDate"), "time": t.get("transactTime"),
            "sub_type": t.get("transactionSubType"), "amount": amount, "currency": cur,
            "debit_account": deb, "debit_name": account_label(da),
            "debit_profile": (da or {}).get("clientProfileId"),
            "credit_account": cred, "credit_name": account_label(ca),
            "credit_profile": (ca or {}).get("clientProfileId"),
            "relation": rel, "comment": t.get("comment"), "alerted": alert,
        }
        rows.append(row)
        if not alert:
            continue
        title = "Перевод " + TRANSFER_REL[rel] if rel != "unknown" else KINDS["transfer"]
        text = f"Счёт {deb} → счёт {cred}\nСумма {fmt_num(amount)}{' ' + cur if cur else ''}"
        if rel == "unknown":
            text += f" · {TRANSFER_REL[rel]}"
        if t.get("comment"):
            text += f"\nКомментарий: {str(t['comment'])[:200]}"
        alerts.append({
            "key": f"transfer:{t['id']}", "kind": "transfer", "severity": "warning",
            "title": title, "account_id": deb, "counter_account_id": cred,
            "instrument_id": None, "ticker": cur, "trade_id": None,
            "event_date": t.get("transactDate"), "text": text,
            "details": {k: row[k] for k in ("transaction_id", "time", "sub_type", "amount", "currency",
                                           "debit_name", "credit_name", "debit_profile", "credit_profile",
                                           "relation")},
        })
    return alerts, rows
