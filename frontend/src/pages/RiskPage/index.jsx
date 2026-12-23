import React, { useCallback, useEffect, useState } from "react";
import axios from "axios";
import { toast } from "react-toastify";
import { Gauge, ListChecks, Loader2, Lock, Pause, Play, RefreshCw, Settings } from "lucide-react";
import PageHeader from "../../components/PageHeader";
import useConfirm from "../../components/useConfirm";
import { S, T, errText } from "../TradeMonitorPage/helpers";
import { getOverview, refresh, setEnabled } from "./api";
import AssetsTab from "./AssetsTab";
import MarginTab from "./MarginTab";
import SettingsTab from "./SettingsTab";

const TABS = [["margin", "Маржа", Gauge], ["assets", "Разрешённые активы", ListChecks], ["settings", "Настройки", Settings]];

export default function RiskPage() {
  const [auth, setAuth] = useState({ loading: true, ok: false });
  const [tab, setTab] = useState("margin");
  const [ov, setOv] = useState(null);
  const [busy, setBusy] = useState("");
  const { confirm, ConfirmDialog } = useConfirm();

  const load = useCallback((quiet) => getOverview().then(({ data }) => setOv(data))
    .catch((e) => { if (!quiet) toast.error(errText(e, "Не удалось загрузить данные о марже")); }), []);

  useEffect(() => {
    axios.get("/api/v1/profile")
      .then(({ data }) => {
        const ok = data.is_admin === true || data.department === "Back Office";
        setAuth({ loading: false, ok });
        if (ok) load();
      })
      .catch(() => setAuth({ loading: false, ok: false }));
  }, [load]);

  useEffect(() => {
    if (!auth.ok) return undefined;
    const id = setInterval(() => load(true), 60_000);
    return () => clearInterval(id);
  }, [auth.ok, load]);

  if (auth.loading) return <div style={{ padding: 40, textAlign: "center" }}>Загрузка...</div>;
  if (!auth.ok) {
    return (
      <div style={{ height: "80vh", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", color: T.muted }}>
        <Lock size={40} color="#ef4444" />
        <h2 style={{ color: T.ink, margin: "16px 0 8px" }}>Доступ ограничен</h2>
        <p>Раздел <b>«Риск и маржа»</b> доступен департаменту Back Office и администраторам.</p>
      </div>
    );
  }

  const s = ov?.settings;
  const onRefresh = async () => {
    setBusy("refresh");
    try { const { data } = await refresh(); setOv(data); toast.success("Данные обновлены"); }
    catch (e) { toast.error(errText(e, "Не удалось получить данные Hidden Road")); }
    finally { setBusy(""); }
  };
  const onToggle = async () => {
    if (s.enabled && !await confirm({ title: "Остановить контроль маржи?", subtitle: "Опрос Hidden Road и алерты в Telegram прекратятся до повторного запуска.", confirmText: "Остановить", danger: true })) return;
    setBusy("toggle");
    try { await setEnabled(!s.enabled); toast.success(s.enabled ? "Контроль маржи остановлен" : "Контроль маржи запущен"); await load(); }
    catch (e) { toast.error(errText(e, "Не удалось изменить статус")); }
    finally { setBusy(""); }
  };

  return (
    <div style={{ fontFamily: "var(--font-sans)" }}>
      <PageHeader title="Риск и маржа" icon={Gauge} subtitle="Hidden Road: хватает ли маржи по счёту, алерты в Telegram и разрешённые активы"
        actions={s && (
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span style={{ fontSize: 12, fontWeight: 600, padding: "8px 14px", borderRadius: 8, background: s.enabled ? "#e9f7f4" : "#fff7ed", color: s.enabled ? T.blue : "#9a3412", border: `1px solid ${s.enabled ? "#a8e3da" : "#fed7aa"}` }}>
              {s.enabled ? `Контроль включён · каждые ${s.interval_min} мин` : "Контроль остановлен"}
            </span>
            <button style={S.ghost} onClick={onRefresh} disabled={!!busy}>
              {busy === "refresh" ? <Loader2 size={14} style={S.spin} /> : <RefreshCw size={14} />}Обновить
            </button>
            <button className="btn" onClick={onToggle} disabled={!!busy} style={s.enabled ? { background: "#fff", color: T.red, border: "1px solid #fca5a5" } : undefined}>
              {busy === "toggle" ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : s.enabled ? <Pause size={14} style={{ marginRight: 6 }} /> : <Play size={14} style={{ marginRight: 6 }} />}
              {s.enabled ? "Остановить" : "Запустить"}
            </button>
          </div>
        )} />

      {ov?.settings.enabled && ov.fails > 0 && (
        <div className="card" role="alert" style={{ marginBottom: 16, background: "#fef2f2", border: "1px solid #fecaca", color: T.red, fontSize: 13 }}>
          Последние опросы не удались ({ov.fails}), показаны прежние данные. {ov.last_error}
        </div>
      )}

      <div style={{ display: "flex", gap: 2, marginBottom: 20, borderBottom: `2px solid ${T.border}`, flexWrap: "wrap" }}>
        {TABS.map(([id, label, Icon]) => (
          <button key={id} onClick={() => setTab(id)} aria-current={tab === id ? "page" : undefined} style={{
            display: "flex", alignItems: "center", gap: 7, padding: "9px 16px", border: "none", cursor: "pointer", fontSize: 13,
            fontWeight: tab === id ? 600 : 500, color: tab === id ? T.blue : T.muted, background: tab === id ? "#e9f7f4" : "transparent",
            borderBottom: `2px solid ${tab === id ? T.blue : "transparent"}`, marginBottom: -2, borderRadius: "6px 6px 0 0",
          }}><Icon size={14} />{label}</button>
        ))}
      </div>

      {ov && tab === "margin" && <MarginTab margin={ov.margin} settings={s} />}
      {ov && tab === "assets" && <AssetsTab marginId={ov.margin?.id} />}
      {ov && tab === "settings" && <SettingsTab settings={s} onSaved={(ns) => setOv((p) => ({ ...p, settings: ns }))} />}

      <ConfirmDialog />
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
