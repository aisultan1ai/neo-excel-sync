import React, { useCallback, useEffect, useState } from "react";
import { toast } from "react-toastify";
import { Loader2, RefreshCw, Search } from "lucide-react";
import { listAlerts, setAlertStatus } from "./api";
import { S, T, errText } from "./helpers";
import { AlertsTable, Segmented } from "./ui";

const EMPTY = { status: "new", kind: "", severity: "", from: "", to: "", q: "", include_excluded: false };

export default function AlertsTab({ kinds, onCountsChange, active }) {
  const [f, setF] = useState(EMPTY);
  const [query, setQuery] = useState("");
  const [data, setData] = useState({ items: [], total: 0, by_status: {} });
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data: d } = await listAlerts({ ...f, status: f.status === "all" ? "" : f.status, limit: 1000 });
      setData(d);
      onCountsChange?.(d.by_status || {});
    } catch (err) { toast.error(errText(err, "Ошибка загрузки аномалий")); }
    finally { setLoading(false); }
  }, [f, onCountsChange]);

  useEffect(() => { if (active) load(); }, [load, active]);
  useEffect(() => {
    const t = setTimeout(() => setF((p) => (p.q === query ? p : { ...p, q: query })), 350);
    return () => clearTimeout(t);
  }, [query]);

  const handleStatus = async (a, status) => {
    setBusyId(a.id);
    try {
      await setAlertStatus(a.id, status);
      await load();
    } catch (err) { toast.error(errText(err, "Не удалось изменить статус")); }
    finally { setBusyId(null); }
  };

  const bs = data.by_status || {};
  const set = (k) => (e) => setF((p) => ({ ...p, [k]: e.target.value }));

  return (
    <div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Статус</label>
            <Segmented value={f.status} onChange={(v) => setF((p) => ({ ...p, status: v }))} options={[
              ["new", `Новые · ${bs.new || 0}`], ["error", `Ошибки · ${bs.error || 0}`], ["ok", `Норма · ${bs.ok || 0}`], ["all", "Все"],
            ]} />
          </div>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Тип</label>
            <select className="text-input" value={f.kind} onChange={set("kind")} style={{ width: 250 }}>
              <option value="">Все типы</option>
              {Object.entries(kinds || {}).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </div>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Важность</label>
            <select className="text-input" value={f.severity} onChange={set("severity")} style={{ width: 140 }}>
              <option value="">Любая</option>
              <option value="critical">Критично</option>
              <option value="warning">Внимание</option>
            </select>
          </div>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Дата с</label>
            <input className="text-input" type="date" value={f.from} onChange={set("from")} style={{ width: 150 }} />
          </div>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">по</label>
            <input className="text-input" type="date" value={f.to} onChange={set("to")} style={{ width: 150 }} />
          </div>
          <div style={{ position: "relative" }}>
            <Search size={14} color={T.faint} style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)" }} />
            <input className="text-input" value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Счёт, тикер, ID сделки" style={{ paddingLeft: 30, width: 220 }} />
          </div>
          {(f.kind || f.severity || f.from || f.to || query) && (
            <button style={{ ...S.ghost, padding: "6px 10px", fontSize: 12 }}
              onClick={() => { setF((p) => ({ ...EMPTY, status: p.status, include_excluded: p.include_excluded })); setQuery(""); }}>Сбросить</button>
          )}
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, color: T.muted, cursor: "pointer", alignSelf: "center" }}
            title="Аномалии по исключённым счетам (в том числе найденные до исключения) по умолчанию скрыты">
            <input type="checkbox" checked={f.include_excluded} onChange={(e) => setF((p) => ({ ...p, include_excluded: e.target.checked }))} />
            Показать исключённые счета
          </label>
          <button style={{ ...S.ghost, marginLeft: "auto" }} onClick={load} disabled={loading}>
            {loading ? <Loader2 size={14} style={S.spin} /> : <RefreshCw size={14} />} Обновить
          </button>
        </div>
      </div>

      <div className="card">
        <div style={{ ...T.small, marginBottom: 10 }}>
          {loading ? "Загрузка…" : `Показано ${data.items.length}${data.total > data.items.length ? ` из ${data.total}` : ""}`}
          {data.hidden_excluded ? ` · скрыто по исключённым счетам: ${data.hidden_excluded}` : ""}
          {" · «Ошибка» — подтверждённая проблема, «Норма» — ложное срабатывание (повторно в Telegram не придёт)"}
        </div>
        <AlertsTable items={data.items} kinds={kinds} onStatus={handleStatus} busyId={busyId} />
      </div>
    </div>
  );
}
