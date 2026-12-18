import React from "react";
import { AlertTriangle, Ban, Check, Send, Settings, ShieldCheck, Search } from "lucide-react";
import { S, SEVERITY, STATUS, T, fmtDate } from "./helpers";

export const Pill = ({ bg = "#e2e8f0", fg = "#475569", children, title }) => (
  <span title={title} style={{ background: bg, color: fg, borderRadius: 100, padding: "2px 9px", fontSize: 11, fontWeight: 600, whiteSpace: "nowrap", display: "inline-flex", alignItems: "center", gap: 4 }}>
    {children}
  </span>
);

export const CardTitle = ({ children, right }) => (
  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 14, paddingBottom: 10, borderBottom: `1px solid ${T.border}` }}>
    <span style={{ fontSize: 13, fontWeight: 600, color: T.ink }}>{children}</span>
    {right}
  </div>
);

const TABS = [
  { id: "alerts",   label: "Аномалии",           Icon: AlertTriangle },
  { id: "check",    label: "Проверка и выгрузка", Icon: Search },
  { id: "excluded", label: "Исключения",          Icon: Ban },
  { id: "settings", label: "Настройки",           Icon: Settings },
];

export const TabNav = ({ active, onChange, badges = {} }) => (
  <div style={{ display: "flex", gap: 2, marginBottom: 20, borderBottom: `2px solid ${T.border}`, flexWrap: "wrap" }}>
    {TABS.map(({ id, label, Icon }) => {
      const on = active === id;
      return (
        <button key={id} onClick={() => onChange(id)} style={{
          display: "flex", alignItems: "center", gap: 7, padding: "9px 16px", border: "none", cursor: "pointer",
          fontSize: 13, fontWeight: on ? 600 : 500, color: on ? T.blue : T.muted,
          background: on ? "#e9f7f4" : "transparent", borderBottom: `2px solid ${on ? T.blue : "transparent"}`,
          marginBottom: -2, borderRadius: "6px 6px 0 0", transition: "all 0.15s",
        }}>
          <Icon size={14} />
          {label}
          {badges[id] ? <span style={{ background: T.red, color: "#fff", borderRadius: 100, padding: "0 7px", fontSize: 11, fontWeight: 700 }}>{badges[id]}</span> : null}
        </button>
      );
    })}
  </div>
);

/** Сегментированный переключатель как в других разделах. */
export const Segmented = ({ value, onChange, options }) => (
  <div style={{ display: "flex", gap: 2, background: T.bg, borderRadius: 8, padding: 3, border: `1px solid ${T.border}`, width: "fit-content" }}>
    {options.map(([v, label]) => (
      <button key={v} type="button" onClick={() => onChange(v)} style={{
        padding: "6px 14px", border: "none", borderRadius: 6, cursor: "pointer", fontSize: 12,
        fontWeight: value === v ? 600 : 400, background: value === v ? "#fff" : "transparent",
        color: value === v ? T.blue : T.muted, boxShadow: value === v ? "0 1px 3px rgba(0,0,0,0.1)" : "none",
      }}>{label}</button>
    ))}
  </div>
);

export const Toggle = ({ checked, onChange, label, hint, disabled }) => (
  <label style={{ display: "flex", alignItems: "flex-start", gap: 10, cursor: disabled ? "not-allowed" : "pointer", padding: "6px 0", opacity: disabled ? 0.6 : 1 }}>
    <span onClick={(e) => { e.preventDefault(); if (!disabled) onChange(!checked); }} style={{
      flex: "0 0 auto", width: 34, height: 20, borderRadius: 100, background: checked ? T.blue : "#cbd5e1",
      position: "relative", transition: "background 0.15s", marginTop: 1,
    }}>
      <span style={{ position: "absolute", top: 2, left: checked ? 16 : 2, width: 16, height: 16, borderRadius: "50%", background: "#fff", transition: "left 0.15s", boxShadow: "0 1px 2px rgba(0,0,0,0.2)" }} />
    </span>
    <span onClick={(e) => { e.preventDefault(); if (!disabled) onChange(!checked); }}>
      <span style={{ fontSize: 13, color: T.ink, fontWeight: 500 }}>{label}</span>
      {hint ? <span style={{ display: "block", fontSize: 12, color: T.muted, marginTop: 2 }}>{hint}</span> : null}
    </span>
  </label>
);

/** Таблица аномалий: используется на вкладке «Аномалии» и в результатах проверки. */
export function AlertsTable({ items, kinds, onStatus, busyId, maxHeight = 640 }) {
  if (!items.length) {
    return <div style={S.empty}><ShieldCheck size={22} color={T.green} /><div style={{ color: T.muted, fontSize: 13, marginTop: 6 }}>Аномалий нет</div></div>;
  }
  return (
    <div style={{ maxHeight, overflow: "auto", border: `1px solid ${T.border}`, borderRadius: 8 }}>
      <table style={{ width: "100%", borderCollapse: "collapse" }}>
        <thead>
          <tr>
            <th style={S.th}>Важность</th>
            <th style={S.th}>Дата</th>
            <th style={S.th}>Тип</th>
            <th style={S.th}>Счёт</th>
            <th style={S.th}>Инструмент</th>
            <th style={S.th}>Описание</th>
            <th style={S.th}>Статус</th>
            {onStatus && <th style={S.th}>Разбор</th>}
          </tr>
        </thead>
        <tbody>
          {items.map((a) => {
            const sev = SEVERITY[a.severity] || SEVERITY.warning;
            const st = STATUS[a.status] || STATUS.new;
            return (
              <tr key={a.id} style={{ background: a.status === "ok" ? "#fbfdfb" : undefined, opacity: a.status === "ok" ? 0.75 : 1 }}>
                <td style={S.td}><Pill bg={sev.bg} fg={sev.fg}>{sev.label}</Pill></td>
                <td style={{ ...S.td, whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>{fmtDate(a.event_date)}</td>
                <td style={{ ...S.td, fontWeight: 600, minWidth: 170 }}>{(a.kind === "transfer" && a.title) || kinds?.[a.kind] || a.title || a.kind}</td>
                <td style={{ ...S.td, whiteSpace: "nowrap" }}>
                  {a.account_id ? <span style={{ fontFamily: "var(--font-mono)" }}>{a.account_id}</span> : "—"}
                  {a.counter_account_id ? <span style={{ fontFamily: "var(--font-mono)" }}> → {a.counter_account_id}</span> : null}
                  {a.account_name ? <div style={T.small}>{a.account_name}</div> : null}
                </td>
                <td style={{ ...S.td, whiteSpace: "nowrap" }}>{a.ticker || "—"}</td>
                <td style={{ ...S.td, whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.45, minWidth: 280 }}>
                  {a.message}
                  {a.trade_id ? <div style={{ ...T.small, marginTop: 2 }}>Сделка <span style={{ fontFamily: "var(--font-mono)" }}>{a.trade_id}</span></div> : null}
                  {a.details?.transaction_id ? <div style={{ ...T.small, marginTop: 2 }}>Транзакция <span style={{ fontFamily: "var(--font-mono)" }}>{a.details.transaction_id}</span></div> : null}
                </td>
                <td style={{ ...S.td, whiteSpace: "nowrap" }}>
                  <Pill bg={st.bg} fg={st.fg}>{st.label}</Pill>
                  {a.sent ? <div title="Отправлено в Telegram" style={{ ...T.small, marginTop: 4, display: "flex", alignItems: "center", gap: 4 }}><Send size={11} /> в Telegram</div> : null}
                  {a.reviewed_by ? <div style={{ ...T.small, fontSize: 11, marginTop: 2 }}>{a.reviewed_by}</div> : null}
                </td>
                {onStatus && (
                  <td style={{ ...S.td, whiteSpace: "nowrap" }}>
                    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      <button disabled={busyId === a.id || a.status === "error"} onClick={() => onStatus(a, "error")}
                        title="Подтвердить: это ошибка" style={{ ...S.ghost, padding: "4px 8px", fontSize: 12, color: T.red, opacity: a.status === "error" ? 0.45 : 1 }}>
                        <AlertTriangle size={12} /> Ошибка
                      </button>
                      <button disabled={busyId === a.id || a.status === "ok"} onClick={() => onStatus(a, "ok")}
                        title="Ложное срабатывание — всё в порядке" style={{ ...S.ghost, padding: "4px 8px", fontSize: 12, color: T.green, opacity: a.status === "ok" ? 0.45 : 1 }}>
                        <Check size={12} /> Норма
                      </button>
                    </div>
                    {a.status !== "new" && (
                      <button onClick={() => onStatus(a, "new")} style={{ ...S.iconBtn, fontSize: 11, marginTop: 4 }}>вернуть в новые</button>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
