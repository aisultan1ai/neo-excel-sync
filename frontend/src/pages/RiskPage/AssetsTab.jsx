import React, { useEffect, useMemo, useState } from "react";
import { toast } from "react-toastify";
import { S, T, errText, fmtTs } from "../TradeMonitorPage/helpers";
import { CardTitle, Pill } from "../TradeMonitorPage/ui";
import { getPermitted } from "./api";

const LIMIT = 300;

export default function AssetsTab({ marginId }) {
  const [data, setData] = useState(null);
  const [q, setQ] = useState("");
  const [tier, setTier] = useState("");
  const [product, setProduct] = useState("");

  useEffect(() => {
    getPermitted().then(({ data: d }) => setData(d))
      .catch((e) => toast.error(errText(e, "Не удалось загрузить список активов")));
  }, [marginId]);

  const assets = useMemo(() => data?.assets || [], [data]);
  const tiers = useMemo(() => [...new Set(assets.map((a) => a.tier).filter(Boolean))].sort(), [assets]);
  const products = useMemo(() => [...new Set(assets.flatMap((a) => a.products))].sort(), [assets]);
  const found = useMemo(() => {
    const s = q.trim().toLowerCase();
    return assets.filter((a) => (!s || a.symbol.toLowerCase().includes(s)) && (!tier || a.tier === tier) && (!product || a.products.includes(product)))
      .sort((a, b) => (b.symbol.toLowerCase() === s) - (a.symbol.toLowerCase() === s) || a.symbol.localeCompare(b.symbol));
  }, [assets, q, tier, product]);

  if (!data) return <div style={{ padding: 40, textAlign: "center", color: T.muted }}>Загрузка…</div>;
  if (!assets.length) {
    return <div className="card"><div style={{ ...S.empty, ...T.small }}>Список ещё не загружен. Нажмите «Обновить», чтобы запросить его у Hidden Road.</div></div>;
  }
  return (
    <div className="card">
      <CardTitle right={<span style={T.small}>обновлён {fmtTs(data.fetched_at)}</span>}>Чем разрешено торговать через Hidden Road</CardTitle>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 12 }}>
        <input className="text-input" placeholder="Поиск: BTC, ETH…" aria-label="Поиск актива" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 220 }} />
        <select className="text-input" aria-label="Уровень риска" value={tier} onChange={(e) => setTier(e.target.value)} style={{ width: 190 }}>
          <option value="">Все уровни риска</option>{tiers.map((t) => <option key={t}>{t}</option>)}
        </select>
        <select className="text-input" aria-label="Продукт" value={product} onChange={(e) => setProduct(e.target.value)} style={{ width: 170 }}>
          <option value="">Все продукты</option>{products.map((p) => <option key={p}>{p}</option>)}
        </select>
        <span style={{ ...T.small, alignSelf: "center" }}>Найдено: {found.length} из {assets.length}</span>
      </div>
      {found.length ? (
        <div style={{ maxHeight: 560, overflow: "auto", border: `1px solid ${T.border}`, borderRadius: 8 }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead><tr>{["Актив", "Класс", "Уровень риска", "Разрешённые продукты"].map((h) => <th key={h} style={S.th}>{h}</th>)}</tr></thead>
            <tbody>
              {found.slice(0, LIMIT).map((a, i) => (
                <tr key={`${a.symbol}-${i}`}>
                  <td style={{ ...S.td, fontWeight: 600 }}>{a.symbol.toUpperCase()}</td>
                  <td style={S.td}>{a.class || "—"}</td>
                  <td style={S.td}>{a.tier || "—"}</td>
                  <td style={S.td}><span style={{ display: "inline-flex", gap: 6 }}>{a.products.length ? a.products.map((p) => <Pill key={p}>{p}</Pill>) : "—"}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div style={{ ...S.empty, ...T.small }}>Такого актива в списке нет — значит, торговля им через Hidden Road не разрешена.</div>}
      {found.length > LIMIT && <div style={{ ...T.small, marginTop: 8 }}>Показаны первые {LIMIT}. Уточните поиск, чтобы увидеть остальные.</div>}
    </div>
  );
}
