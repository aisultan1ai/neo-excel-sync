import React, { useCallback, useEffect, useState } from "react";
import { toast } from "react-toastify";
import { AlertTriangle, ChevronDown, ChevronRight, Download, FileDown, Loader2, Trash2, X } from "lucide-react";
import { api } from "../../api";
import PageHeader from "../../components/PageHeader";
import useConfirm from "../../components/useConfirm";
import { S, T, errText, fmtDate, fmtNum, fmtTs, iso, parseIds } from "../TradeMonitorPage/helpers";
import { CardTitle, Pill, Segmented } from "../TradeMonitorPage/ui";

const PERIODS = [["all", "За всё время"], ["5", "5 лет"], ["3", "3 года"], ["2", "2 года"], ["custom", "Свои даты"]];
const STATUS = {
  queued:    { label: "В очереди",   bg: "#f1f5f9", fg: "#475569" },
  running:   { label: "Выгружается", bg: "#e0f2fe", fg: "#0369a1" },
  done:      { label: "Готово",      bg: "#dcfce7", fg: "#15803d" },
  partial:   { label: "Неполная",    bg: "#fef3c7", fg: "#92400e" },
  error:     { label: "Ошибка",      bg: "#fee2e2", fg: "#b91c1c" },
  cancelled: { label: "Отменена",    bg: "#f1f5f9", fg: "#475569" },
};
const isActive = (r) => r.status === "queued" || r.status === "running";
const yearsAgo = (n) => { const d = new Date(); d.setFullYear(d.getFullYear() - n); return iso(d); };
const size = (b) => (b >= 1048576 ? `${fmtNum(b / 1048576, 1)} МБ` : `${fmtNum(Math.max(b / 1024, 1), 0)} КБ`);
const money = (v) => (v == null ? "—" : Number(v).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const tone = (v) => ({ color: v > 0 ? T.green : v < 0 ? T.red : T.ink, fontWeight: 600 });

const Table = ({ head, rows }) => (
  <div style={{ overflowX: "auto", border: `1px solid ${T.border}`, borderRadius: 8, background: "#fff" }}>
    <table style={{ width: "100%", borderCollapse: "collapse" }}>
      <thead><tr>{head.map(([h, num]) => <th key={h} style={{ ...S.th, ...(num ? { textAlign: "right" } : null) }}>{h}</th>)}</tr></thead>
      <tbody>{rows}</tbody>
    </table>
  </div>
);

function Summary({ data }) {
  const name = (acc) => <><b>{acc}</b> <span style={T.small}>{data.names?.[acc]}</span></>;
  return (
    <div style={{ padding: 14, background: T.bg, display: "grid", gap: 14 }}>
      <div>
        <div style={{ fontSize: 13, fontWeight: 600, color: T.ink, marginBottom: 6 }}>Closed Trade P/L за период</div>
        {data.pnl.length ? (
          <Table head={[["Счёт"], ["Валюта"], ["Closed P/L", 1], ["Сделок", 1]]} rows={data.pnl.map((r) => (
            <tr key={`${r.account}-${r.currency}`}>
              <td style={S.td}>{name(r.account)}</td>
              <td style={S.td}>{r.currency}</td>
              <td style={{ ...S.td, ...S.num, ...tone(r.pnl) }}>{money(r.pnl)}</td>
              <td style={{ ...S.td, ...S.num }}>{fmtNum(r.trades, 0)}</td>
            </tr>
          ))} />
        ) : <div style={T.small}>Сделок за период нет</div>}
      </div>
      {data.results && (
        <div>
          <div style={{ fontSize: 13, fontWeight: 600, color: T.ink, marginBottom: 6 }}>Финансовый результат по счёту, USD</div>
          <Table head={[["Счёт"], ["Активы на начало", 1], ["Cash in", 1], ["Cash out", 1], ["Переводы", 1], ["Активы на конец", 1], ["Результат", 1]]}
            rows={data.results.map((r) => (
              <React.Fragment key={r.account}>
                <tr>
                  <td style={S.td}>{name(r.account)}{r.to ? <div style={T.small}>{fmtDate(r.from)} — {fmtDate(r.to)}</div> : null}</td>
                  {["start", "cash_in", "cash_out", "transfers", "end"].map((k) => <td key={k} style={{ ...S.td, ...S.num }}>{money(r[k])}</td>)}
                  <td style={{ ...S.td, ...S.num, ...tone(r.result) }}>{money(r.result)}</td>
                </tr>
                {r.note && <tr><td colSpan={7} style={{ ...S.td, fontSize: 12, color: "#92400e", background: "#fffbeb" }}>{r.note}</td></tr>}
              </React.Fragment>
            ))} />
          <div style={{ ...T.small, marginTop: 6 }}>
            Изменение активов без вводов, выводов и переводов. Включает открытые позиции, комиссии и свопы, поэтому отличается от Closed P/L.
          </div>
        </div>
      )}
    </div>
  );
}

export default function TradeExportPage() {
  const [input, setInput] = useState("");
  const [period, setPeriod] = useState("all");
  const [from, setFrom] = useState(yearsAgo(2));
  const [to, setTo] = useState(iso(new Date()));
  const [finance, setFinance] = useState(true);
  const [rows, setRows] = useState(null);
  const [open, setOpen] = useState(null);
  const [starting, setStarting] = useState(false);
  const { confirm, ConfirmDialog } = useConfirm();

  const load = useCallback((quiet) => api.get("/trade-exports").then(({ data }) => setRows(data))
    .catch((e) => { if (!quiet) toast.error(errText(e, "Не удалось загрузить список выгрузок")); }), []);
  useEffect(() => { load(); }, [load]);

  const active = (rows || []).some(isActive);
  useEffect(() => {
    if (!active) return undefined;
    const id = setInterval(() => load(true), 2500);
    return () => clearInterval(id);
  }, [active, load]);

  const ids = parseIds(input);
  const start = async () => {
    if (period === "custom" && from && to && from > to) { toast.warn("Дата «с» больше даты «по»"); return; }
    setStarting(true);
    try {
      await api.post("/trade-exports", {
        account_ids: ids.map(String), with_finance: finance,
        from_date: period === "all" ? null : period === "custom" ? from || null : yearsAgo(Number(period)),
        to_date: period === "custom" ? to || null : null,
      });
      setInput("");
      await load(true);
    } catch (e) { toast.error(errText(e, "Не удалось запустить выгрузку")); }
    finally { setStarting(false); }
  };
  const cancel = async (r) => {
    try { await api.post(`/trade-exports/${r.id}/cancel`); await load(true); }
    catch (e) { toast.error(errText(e, "Не удалось отменить")); }
  };
  const remove = async (r) => {
    if (!await confirm({ title: "Удалить выгрузку?", subtitle: "Файл будет удалён с сервера.", confirmText: "Удалить", danger: true })) return;
    try { await api.delete(`/trade-exports/${r.id}`); await load(true); }
    catch (e) { toast.error(errText(e, "Не удалось удалить")); }
  };

  return (
    <div style={{ fontFamily: "var(--font-sans)" }}>
      <PageHeader title="Выгрузка сделок" icon={FileDown} subtitle="Unity · все DIRECT-сделки по счёту за любой период одним файлом Excel" />

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="input-group" style={{ margin: "0 0 14px" }}>
          <label className="input-label" htmlFor="te-ids">ID счетов Unity</label>
          <input id="te-ids" className="text-input" value={input} placeholder="Один или несколько через запятую: 1001, 1002" style={{ maxWidth: 460 }}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && ids.length && !starting) start(); }} />
          {ids.length > 20 && <div style={{ fontSize: 12, color: T.red, marginTop: 4 }}>За один раз — не больше 20 счетов</div>}
        </div>
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center", marginBottom: 14 }}>
          <Segmented value={period} onChange={setPeriod} options={PERIODS} />
          {period === "custom" && (
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
              <input className="text-input" type="date" aria-label="С даты" value={from} onChange={(e) => setFrom(e.target.value)} style={{ width: 160 }} />
              —
              <input className="text-input" type="date" aria-label="По дату" value={to} onChange={(e) => setTo(e.target.value)} style={{ width: 160 }} />
            </span>
          )}
          {period === "all" && <span style={T.small}>с даты открытия счёта по сегодня</span>}
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: T.ink, cursor: "pointer", marginBottom: 16 }}>
          <input type="checkbox" checked={finance} onChange={(e) => setFinance(e.target.checked)} />
          Добавить финансовый результат и транзакции cash in / cash out
        </label>
        <button className="btn" onClick={start} disabled={!ids.length || ids.length > 20 || starting}>
          {starting ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <FileDown size={14} style={{ marginRight: 6 }} />}Выгрузить
        </button>
      </div>

      <div className="card">
        <CardTitle right={<span style={T.small}>файлы хранятся 30 дней</span>}>Мои выгрузки</CardTitle>
        {!rows ? <div style={T.small}>Загрузка…</div> : !rows.length ? (
          <div style={{ ...S.empty, ...T.small }}>Укажите счёт и нажмите «Выгрузить». Выгрузка идёт на сервере — страницу можно закрыть.</div>
        ) : (
          <div style={{ display: "grid", gap: 10 }}>
            {rows.map((r) => {
              const st = STATUS[r.status];
              const shown = open === r.id;
              return (
                <div key={r.id} style={{ border: `1px solid ${T.border}`, borderRadius: 10, overflow: "hidden" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "12px 14px", flexWrap: "wrap" }}>
                    <div style={{ flex: "1 1 280px", minWidth: 0 }}>
                      <div style={{ fontSize: 14, color: T.ink }}>
                        <b>{r.account_ids.replaceAll(",", ", ")}</b> <span style={T.small}>{r.account_names}</span>
                      </div>
                      <div style={T.small}>
                        {fmtDate(r.date_from)} — {fmtDate(r.date_to)} · сделок: <b>{fmtNum(r.rows_count, 0)}</b>
                        {r.file_size && r.has_file ? ` · ${size(r.file_size)}` : ""} · {fmtTs(r.created_at)}
                      </div>
                    </div>
                    <Pill bg={st.bg} fg={st.fg}>{r.status === "running" ? `${st.label} · ${r.percent}%` : st.label}</Pill>
                    {r.summary && (
                      <button style={S.ghost} onClick={() => setOpen(shown ? null : r.id)} aria-expanded={shown}>
                        {shown ? <ChevronDown size={14} /> : <ChevronRight size={14} />}Итоги
                      </button>
                    )}
                    {r.has_file && (
                      <a className="btn" href={`${api.defaults.baseURL}/trade-exports/${r.id}/file`} style={{ textDecoration: "none" }}>
                        <Download size={14} style={{ marginRight: 6 }} />Скачать
                      </a>
                    )}
                    {isActive(r)
                      ? <button style={S.ghost} onClick={() => cancel(r)}><X size={14} />Отменить</button>
                      : <button style={S.iconBtn} title="Удалить" aria-label="Удалить выгрузку" onClick={() => remove(r)}><Trash2 size={15} /></button>}
                  </div>
                  {r.status === "running" && (
                    <div style={{ padding: "0 14px 12px" }}>
                      <div style={{ height: 6, borderRadius: 3, background: T.border, overflow: "hidden" }}>
                        <div style={{ width: `${r.percent}%`, height: "100%", background: T.blue, transition: "width 0.4s" }} />
                      </div>
                      <div style={{ ...T.small, marginTop: 5 }}>
                        {r.message}{r.percent < 100 && r.done_to ? ` · готово по ${fmtDate(r.done_to)}` : ""}
                      </div>
                    </div>
                  )}
                  {!isActive(r) && r.message && (
                    <div style={{ display: "flex", gap: 8, padding: "8px 14px", fontSize: 12, background: r.status === "error" ? "#fef2f2" : "#fffbeb", color: r.status === "error" ? T.red : "#92400e" }}>
                      <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />{r.message}
                    </div>
                  )}
                  {shown && r.summary && <Summary data={r.summary} />}
                </div>
              );
            })}
          </div>
        )}
      </div>
      <ConfirmDialog />
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
