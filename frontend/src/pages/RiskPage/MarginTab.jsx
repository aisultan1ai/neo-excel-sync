import React, { useEffect, useState } from "react";
import { Gauge } from "lucide-react";
import { S, T, errText, fmtTs } from "../TradeMonitorPage/helpers";
import { CardTitle, Pill, Segmented } from "../TradeMonitorPage/ui";
import { getHistory } from "./api";
import { LEVEL, pct, usd, usdShort } from "./helpers";
import LineChart from "./LineChart";

const PERIODS = [[24, "24 часа"], [168, "7 дней"], [720, "30 дней"], [2160, "90 дней"]];
const EQUITY = "#0f8a7a", REQ = "#c2571a";

const Tile = ({ label, value, sub, color = T.ink }) => (
  <div className="card" style={{ margin: 0, padding: "14px 16px" }}>
    <div style={T.label}>{label}</div>
    <div style={{ fontSize: 22, fontWeight: 600, color, marginTop: 4 }}>{value}</div>
    {sub ? <div style={{ ...T.small, marginTop: 2 }}>{sub}</div> : null}
  </div>
);

export default function MarginTab({ margin: m, settings: s }) {
  const [hours, setHours] = useState(24);
  const [hist, setHist] = useState({ hours: null, rows: [] });
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    getHistory(hours)
      .then(({ data }) => { if (live) { setHist({ hours, rows: data }); setError(null); } })
      .catch((e) => { if (live) setError(errText(e, "Не удалось загрузить историю")); });
    return () => { live = false; };
  }, [hours, m?.id]);

  if (!m) {
    return (
      <div className="card">
        <div style={S.empty}>
          <Gauge size={24} color={T.faint} />
          <div style={{ color: T.ink, fontWeight: 600, marginTop: 8 }}>Данных о марже ещё нет</div>
          <div style={{ ...T.small, marginTop: 4 }}>
            {s.configured ? "Нажмите «Обновить» — запросим показатели у Hidden Road."
              : "Добавьте HRP_CLIENT_ID и HRP_CLIENT_SECRET в .env на сервере, затем нажмите «Обновить»."}
          </div>
        </div>
      </div>
    );
  }

  const lv = LEVEL[m.level];
  const rows = hist.rows;
  const gapMs = Math.max(s.interval_min * 60e3, ((hist.hours || hours) * 3600e3) / 300) * 3.5;
  const loading = hist.hours !== hours;

  return (
    <>
      <div className="card" style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap", marginBottom: 16 }}>
        <span style={{ background: lv.bg, color: lv.fg, borderRadius: 8, padding: "8px 14px", fontWeight: 600, fontSize: 15, display: "inline-flex", alignItems: "center", gap: 8 }}>
          <lv.Icon size={18} /> {lv.label}
        </span>
        <span style={{ fontSize: 14, color: T.ink }}>
          {m.excess < 0 ? <>Не хватает <b>{usd(-m.excess)}</b> до требуемой маржи.</> : <>Сверх требуемой маржи свободно <b>{usd(m.excess)}</b>.</>}
        </span>
        <span style={{ ...T.small, marginLeft: "auto" }}>
          Расчёт Hidden Road: {fmtTs(m.source_time)} {m.stale ? <Pill bg="#fef3c7" fg="#92400e">данные устарели</Pill> : null}
        </span>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(165px, 1fr))", gap: 12, marginBottom: 16 }}>
        <Tile label="Использование маржи" value={pct(m.utilization)} sub={`пороги: ${s.warn_pct}% и ${s.crit_pct}%`} />
        <Tile label="Equity" value={usd(m.equity)} sub="весь капитал счёта" />
        <Tile label="Требуемая маржа" value={usd(m.margin_req)} sub="под все открытые позиции" />
        <Tile label={m.excess < 0 ? "Дефицит" : "Запас"} value={usd(m.excess)} color={m.excess < 0 ? T.red : T.ink} sub="equity − требуемая маржа" />
        <Tile label="NOP utilization" value={m.nop == null ? "—" : m.nop.toLocaleString("ru-RU", { maximumFractionDigits: 4 })}
          sub="открытая позиция, как отдаёт Hidden Road" />
      </div>

      <div style={{ marginBottom: 12 }}><Segmented value={hours} onChange={setHours} options={PERIODS} /></div>
      {error && <div className="card" style={{ marginBottom: 16, color: T.red, fontSize: 13 }}>{error}</div>}
      {rows.length > 0 && (
        <div style={{ opacity: loading ? 0.5 : 1, transition: "opacity 0.15s" }}>
          <div className="card" style={{ marginBottom: 16 }}>
            <CardTitle>Использование маржи, %</CardTitle>
            <LineChart data={rows} gapMs={gapMs} format={pct} tickFormat={(v) => `${v.toLocaleString("ru-RU")}%`} label="Использование маржи по времени"
              series={[{ key: "utilization", label: "использование", color: EQUITY }]}
              refs={[{ value: s.warn_pct, label: `предупреждение ${s.warn_pct}%`, color: "#d97706" }, { value: s.crit_pct, label: `критично ${s.crit_pct}%`, color: T.red }]} />
          </div>
          <div className="card" style={{ marginBottom: 16 }}>
            <CardTitle>Equity и требуемая маржа, $</CardTitle>
            <LineChart data={rows} gapMs={gapMs} format={usd} tickFormat={usdShort} label="Equity и требуемая маржа по времени"
              series={[{ key: "equity", label: "Equity", color: EQUITY }, { key: "margin_req", label: "Требуемая маржа", color: REQ }]} />
          </div>
          <details className="card">
            <summary style={{ cursor: "pointer", fontSize: 13, fontWeight: 600, color: T.ink }}>Замеры таблицей ({rows.length})</summary>
            {hours > 24 && <div style={{ ...T.small, marginTop: 8 }}>Из каждого интервала показан замер с наименьшим запасом.</div>}
            <div style={{ maxHeight: 420, overflow: "auto", marginTop: 10, border: `1px solid ${T.border}`, borderRadius: 8 }}>
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <thead><tr>
                  <th style={S.th}>Время</th>
                  {["Использование", "Equity", "Требуемая маржа", "Запас"].map((h) => <th key={h} style={{ ...S.th, textAlign: "right" }}>{h}</th>)}
                  <th style={S.th}>Состояние</th>
                </tr></thead>
                <tbody>
                  {[...rows].reverse().map((r) => (
                    <tr key={r.id}>
                      <td style={{ ...S.td, whiteSpace: "nowrap" }}>{fmtTs(r.taken_at)}</td>
                      <td style={{ ...S.td, ...S.num }}>{pct(r.utilization)}</td>
                      <td style={{ ...S.td, ...S.num }}>{usd(r.equity)}</td>
                      <td style={{ ...S.td, ...S.num }}>{usd(r.margin_req)}</td>
                      <td style={{ ...S.td, ...S.num }}>{usd(r.excess)}</td>
                      <td style={S.td}><Pill bg={LEVEL[r.level].bg} fg={LEVEL[r.level].fg}>{LEVEL[r.level].label}</Pill></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </div>
      )}
    </>
  );
}
