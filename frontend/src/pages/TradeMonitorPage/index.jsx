import React, { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import axios from "axios";
import { toast } from "react-toastify";
import { Loader2, Lock, Pause, Play, ShieldAlert } from "lucide-react";
import PageHeader from "../../components/PageHeader";
import useConfirm from "../../components/useConfirm";
import { getOverview, setEnabled } from "./api";
import { RUN_STATUS, S, T, TRIGGER, errText, fmtDate, fmtTs } from "./helpers";
import { Pill, TabNav } from "./ui";
import AlertsTab from "./AlertsTab";
import CheckTab from "./CheckTab";
import ExcludedTab from "./ExcludedTab";
import SettingsTab from "./SettingsTab";

export default function TradeMonitorPage() {
  const [auth, setAuth] = useState({ loading: true, ok: false, dept: "" });
  const [params] = useSearchParams();              // с главной: ?tab=check&day=yesterday
  const [tab, setTab] = useState(params.get("tab") === "check" ? "check" : "alerts");
  const [ov, setOv] = useState(null);
  const [counts, setCounts] = useState({});
  const [toggling, setToggling] = useState(false);
  const { confirm, ConfirmDialog } = useConfirm();

  const loadOverview = useCallback(() => getOverview().then(({ data }) => setOv(data))
    .catch((err) => toast.error(errText(err, "Ошибка загрузки настроек мониторинга"))), []);

  useEffect(() => {
    axios.get("/api/v1/profile")
      .then(({ data }) => {
        const ok = data.is_admin === true || data.department === "Back Office";
        setAuth({ loading: false, ok, dept: data.department });
        if (ok) loadOverview();
      })
      .catch(() => setAuth({ loading: false, ok: false, dept: "" }));
  }, [loadOverview]);

  const onCountsChange = useCallback((c) => setCounts(c), []);

  if (auth.loading) return <div style={{ padding: 40, textAlign: "center" }}>Загрузка...</div>;
  if (!auth.ok) {
    return (
      <div style={{ height: "80vh", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", color: T.muted }}>
        <div style={{ background: "#fee2e2", padding: 20, borderRadius: "50%", marginBottom: 20 }}><Lock size={48} color="#ef4444" /></div>
        <h2 style={{ color: T.ink, marginBottom: 10 }}>Доступ ограничен</h2>
        <p style={{ textAlign: "center", maxWidth: 400 }}>Раздел <b>«Мониторинг сделок»</b> доступен департаменту Back Office и администраторам.</p>
        <div style={{ marginTop: 20, fontSize: 13, display: "flex", alignItems: "center", gap: 5 }}><ShieldAlert size={16} /> Ваш отдел: <b>{auth.dept || "—"}</b></div>
      </div>
    );
  }

  const s = ov?.settings;
  const enabled = !!s?.enabled;
  const last = ov?.last_daily;
  const lastSt = last ? RUN_STATUS[last.status] : null;

  const toggle = async () => {
    if (enabled) {
      const ok = await confirm({ title: "Остановить бота мониторинга?", subtitle: "Ежедневные и внутридневные проверки и алерты в Telegram прекратятся до повторного запуска. Ручная проверка останется доступна.", confirmText: "Остановить", danger: true });
      if (!ok) return;
    }
    setToggling(true);
    try {
      await setEnabled(!enabled);
      toast.success(enabled ? "Мониторинг остановлен" : "Мониторинг запущен");
      await loadOverview();
    } catch (err) { toast.error(errText(err, "Не удалось изменить статус")); }
    finally { setToggling(false); }
  };

  const nextRunText = s
    ? `ежедневно в ${s.run_time} (UTC+${s.tz_offset_hours})${s.intraday_interval_min ? ` · внутри дня каждые ${s.intraday_interval_min} мин` : ""}`
    : "";

  return (
    <div style={{ fontFamily: "var(--font-sans)" }}>
      <PageHeader
        title="Бот мониторинга сделок"
        icon={ShieldAlert}
        subtitle="Управление ботом: запуск/остановка, Chat ID, расписание, исключённые счета, пороги · аномалии сделок Unity → Telegram"
        actions={s && (
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "8px 14px", background: enabled ? "#e9f7f4" : "#fff7ed", borderRadius: 8, border: `1px solid ${enabled ? "#a8e3da" : "#fed7aa"}` }}>
              <span style={{ width: 8, height: 8, borderRadius: "50%", background: enabled ? "#16a34a" : "#f97316", boxShadow: enabled ? "0 0 0 3px rgba(22,163,74,0.2)" : "none" }} />
              <span style={{ fontSize: 12, color: enabled ? T.blue : "#9a3412", fontWeight: 600 }}>{enabled ? "Работает" : "Остановлен"}</span>
            </div>
            <button className="btn" onClick={toggle} disabled={toggling}
              style={enabled ? { background: "#fff", color: T.red, border: "1px solid #fca5a5" } : undefined}>
              {toggling ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : enabled ? <Pause size={14} style={{ marginRight: 6 }} /> : <Play size={14} style={{ marginRight: 6 }} />}
              {enabled ? "Остановить" : "Запустить"}
            </button>
          </div>
        )}
      />

      {s && (
        <div className="card" style={{ marginBottom: 16, display: "flex", gap: 24, flexWrap: "wrap", alignItems: "center", padding: "12px 18px" }}>
          <div style={T.small}><span style={T.label}>Расписание</span><div style={{ color: T.ink, fontSize: 13, marginTop: 2 }}>{nextRunText}</div></div>
          <div style={T.small}>
            <span style={T.label}>Последняя ежедневная</span>
            <div style={{ color: T.ink, fontSize: 13, marginTop: 2, display: "flex", gap: 6, alignItems: "center" }}>
              {last ? (<>{fmtTs(last.started_at)} · сделки {fmtDate(last.date_from)}–{fmtDate(last.date_to)} <Pill bg={lastSt?.bg} fg={lastSt?.fg}>{lastSt?.label}</Pill></>) : "ещё не было"}
            </div>
          </div>
          <div style={T.small}><span style={T.label}>Telegram</span>
            <div style={{ marginTop: 2 }}>
              {s.bot_token_configured && s.chat_id ? <Pill bg="#dcfce7" fg="#15803d">настроен</Pill>
                : <Pill bg="#fee2e2" fg="#b91c1c">{!s.bot_token_configured ? "нет TELEGRAM_BOT_TOKEN" : "не указан Chat ID"}</Pill>}
            </div>
          </div>
          <div style={T.small}><span style={T.label}>Unity API</span>
            <div style={{ marginTop: 2 }}>{s.unity_configured ? <Pill bg="#dcfce7" fg="#15803d">подключён</Pill> : <Pill bg="#fee2e2" fg="#b91c1c">не настроен</Pill>}</div>
          </div>
          {ov?.last_run && ov.last_run.trigger !== "daily" && (
            <div style={T.small}><span style={T.label}>Последний запуск</span>
              <div style={{ color: T.ink, fontSize: 13, marginTop: 2 }}>{TRIGGER[ov.last_run.trigger]} · {fmtTs(ov.last_run.started_at)}</div>
            </div>
          )}
        </div>
      )}

      <TabNav active={tab} onChange={setTab} badges={{ alerts: counts.new || 0 }} />

      <div style={{ display: tab === "alerts" ? undefined : "none" }}>
        <AlertsTab kinds={ov?.kinds} onCountsChange={onCountsChange} active={tab === "alerts"} />
      </div>
      <div style={{ display: tab === "check" ? undefined : "none" }}>
        <CheckTab kinds={ov?.kinds} active={tab === "check"} yesterday={params.get("day") === "yesterday"} telegramReady={!!(s?.bot_token_configured && s?.chat_id)} />
      </div>
      <div style={{ display: tab === "excluded" ? undefined : "none" }}>
        <ExcludedTab active={tab === "excluded"} />
      </div>
      <div style={{ display: tab === "settings" ? undefined : "none" }}>
        <SettingsTab settings={s} categories={ov?.categories || ["default"]}
          onSaved={(ns) => setOv((p) => ({ ...p, settings: ns }))} />
      </div>

      <ConfirmDialog />
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
