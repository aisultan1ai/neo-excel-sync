import React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Download } from "lucide-react";
import { S, SEVERITY, T, fmtDate, fmtNum } from "../TradeMonitorPage/helpers";
import { Pill } from "../TradeMonitorPage/ui";

const TONE = { ok: "#15803d", warn: "#b45309", bad: "#b91c1c", idle: "#94a3b8" };

/** Плитка показателя. state: undefined — грузится, null — не удалось загрузить. */
export function Tile({ icon: Icon, label, state, view, to, onClick }) {
  const v = state === undefined ? { value: "…", tone: "idle" }
    : state === null ? { value: "—", sub: "не удалось загрузить", tone: "idle" } : view(state);
  const color = TONE[v.tone || "idle"];
  const body = (
    <>
      <span style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: T.muted, fontWeight: 500 }}>
        <Icon size={16} color={color} />{label}
      </span>
      <span style={{ display: "block", fontSize: 26, fontWeight: 600, lineHeight: 1.2, margin: "10px 0 4px", color: v.tone === "bad" ? T.red : T.ink }}>{v.value}</span>
      <span style={{ ...T.small, display: "block", color: v.tone === "bad" || v.tone === "warn" ? color : T.muted }}>{v.sub || "\u00a0"}</span>
    </>
  );
  return to ? <Link to={to} className="card dash-tile">{body}</Link>
    : <button type="button" onClick={onClick} className="card dash-tile">{body}</button>;
}

export const Block = ({ title, count, right, children }) => (
  <section className="card" style={{ padding: 0, margin: 0, overflow: "hidden" }}>
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, padding: "14px 18px", borderBottom: `1px solid ${T.border}` }}>
      <h3 style={{ margin: 0, fontSize: 15, fontWeight: 600, color: T.ink, display: "flex", alignItems: "center", gap: 8 }}>
        {title}{count ? <Pill>{fmtNum(count, 0)}</Pill> : null}
      </h3>
      {right}
    </div>
    {children}
  </section>
);

export const Note = ({ children }) => <div style={{ ...T.small, padding: "22px 18px", textAlign: "center" }}>{children}</div>;

export const More = ({ to, children }) => (
  <Link to={to} style={{ fontSize: 13, fontWeight: 600, color: T.blue, textDecoration: "none", display: "inline-flex", alignItems: "center", gap: 4, whiteSpace: "nowrap" }}>
    {children}<ArrowRight size={14} />
  </Link>
);

export function AlertsBlock({ alerts, kinds }) {
  return (
    <Block title="Новые аномалии" count={alerts?.total} right={<More to="/trade-monitor">Все</More>}>
      {alerts === undefined ? <Note>Загрузка…</Note>
        : alerts === null ? <Note>Не удалось загрузить аномалии</Note>
        : !alerts.items.length ? <Note>Новых аномалий нет</Note>
        : alerts.items.map((a) => {
          const sev = SEVERITY[a.severity] || SEVERITY.warning;
          return (
            <Link key={a.id} to="/trade-monitor" className="dash-row">
              <Pill bg={sev.bg} fg={sev.fg}>{sev.label}</Pill>
              <span style={{ flex: 1, minWidth: 0 }}>
                <span className="dash-cut" style={{ fontSize: 13, fontWeight: 600, color: T.ink }}>
                  {kinds?.[a.kind] || a.kind}{a.ticker ? ` · ${a.ticker}` : ""}
                </span>
                <span className="dash-cut" style={T.small}>
                  {a.account_id ? `Счёт ${a.account_id}${a.account_name ? ` · ${a.account_name}` : ""}` : String(a.message || "").split("\n")[0]}
                </span>
              </span>
              <span style={{ ...T.small, whiteSpace: "nowrap" }}>{fmtDate(a.event_date)}</span>
            </Link>
          );
        })}
    </Block>
  );
}

export function ExportsBlock({ rows }) {
  return (
    <Block title="Мои выгрузки" right={<More to="/trade-export">Все</More>}>
      {rows === undefined ? <Note>Загрузка…</Note>
        : rows === null ? <Note>Не удалось загрузить выгрузки</Note>
        : !rows.length ? <Note>Здесь появятся файлы из раздела «Выгрузка сделок»</Note>
        : rows.slice(0, 4).map((r) => {
          const active = r.status === "queued" || r.status === "running";
          return (
            <div key={r.id} className="dash-row">
              <span style={{ flex: 1, minWidth: 0 }}>
                <span className="dash-cut" style={{ fontSize: 13, fontWeight: 600, color: T.ink }}>{r.account_ids.replaceAll(",", ", ")} {r.account_names}</span>
                <span className="dash-cut" style={T.small}>{fmtDate(r.date_from)} — {fmtDate(r.date_to)}</span>
              </span>
              {active ? <Pill bg="#e0f2fe" fg="#0369a1">{r.status === "queued" ? "в очереди" : `${r.percent}%`}</Pill>
                : r.has_file ? (
                  <a href={`/api/v1/trade-exports/${r.id}/file`} title="Скачать Excel" aria-label={`Скачать выгрузку по счёту ${r.account_ids}`} style={{ ...S.ghost, padding: "6px 9px", textDecoration: "none" }}>
                    <Download size={15} color={T.blue} />
                  </a>
                ) : <Pill>{{ error: "ошибка", cancelled: "отменена" }[r.status] || "файл удалён"}</Pill>}
            </div>
          );
        })}
    </Block>
  );
}
