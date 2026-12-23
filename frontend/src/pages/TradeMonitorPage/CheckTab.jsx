import React, { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "react-toastify";
import { Download, FileSpreadsheet, Loader2, Play, RefreshCw, Trash2 } from "lucide-react";
import useConfirm from "../../components/useConfirm";
import { deleteRuns, downloadReport, getRun, listAlerts, listRuns, setAlertStatus, startRun } from "./api";
import { PRESETS, RUN_STATUS, S, T, TRIGGER, daysAgo, downloadBlob, errText, fmtDate, fmtTs } from "./helpers";
import { AlertsTable, CardTitle, Pill } from "./ui";

const Stat = ({ label, value, color }) => (
  <div style={{ flex: "1 1 130px", padding: "10px 14px", background: T.bg, border: `1px solid ${T.border}`, borderRadius: 10 }}>
    <div style={T.label}>{label}</div>
    <div style={{ fontSize: 20, fontWeight: 700, color: color || T.ink, marginTop: 2, fontVariantNumeric: "tabular-nums" }}>{value ?? "—"}</div>
  </div>
);

export default function CheckTab({ kinds, active, telegramReady, yesterday }) {
  const [period, setPeriod] = useState({ from: daysAgo(yesterday ? 1 : 2), to: daysAgo(1) });
  const [notify, setNotify] = useState(false);
  const [run, setRun] = useState(null);           // выбранный/текущий запуск
  const [alerts, setAlerts] = useState([]);
  const [hiddenExcluded, setHiddenExcluded] = useState(0);
  const [selected, setSelected] = useState([]);    // отмеченные запуски для удаления
  const [deleting, setDeleting] = useState(false);
  const { confirm, ConfirmDialog } = useConfirm();
  const [runs, setRuns] = useState([]);
  const [starting, setStarting] = useState(false);
  const [downloading, setDownloading] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const poll = useRef(null);

  const loadRuns = useCallback(() => listRuns(40).then(({ data }) => setRuns(data || [])).catch(() => {}), []);
  useEffect(() => { if (active) loadRuns(); }, [active, loadRuns]);

  const loadAlerts = useCallback(async (runId) => {
    try {
      const { data } = await listAlerts({ run_id: runId, limit: 5000 });
      setAlerts(data.items || []);
      setHiddenExcluded(data.hidden_excluded || 0);
    } catch (err) { toast.error(errText(err, "Ошибка загрузки аномалий")); }
  }, []);

  const stopPoll = () => { if (poll.current) { clearInterval(poll.current); poll.current = null; } };
  useEffect(() => stopPoll, []);

  const watch = useCallback((runId) => {
    stopPoll();
    const tick = async () => {
      try {
        const { data } = await getRun(runId);
        setRun(data);
        if (data.status !== "running") {
          stopPoll();
          loadRuns();
          if (data.status === "ok") {
            loadAlerts(runId);
            if (data.stats?.telegram_error) toast.warn(`Telegram: ${data.stats.telegram_error}`);
          } else toast.error(data.error || "Проверка завершилась с ошибкой");
        }
      } catch { stopPoll(); }
    };
    tick();
    poll.current = setInterval(tick, 2000);
  }, [loadAlerts, loadRuns]);

  const handleStart = async () => {
    if (!period.from || !period.to) { toast.warn("Укажите период"); return; }
    if (period.from > period.to) { toast.warn("Дата «с» больше даты «по»"); return; }
    setStarting(true);
    setAlerts([]);
    try {
      const { data } = await startRun(period.from, period.to, notify);
      watch(data.run_id);
    } catch (err) { toast.error(errText(err, "Не удалось запустить проверку")); }
    finally { setStarting(false); }
  };

  const openRun = (r) => {
    stopPoll();
    setRun(r);
    setAlerts([]);
    if (r.status === "running") watch(r.id);
    else if (r.status === "ok") loadAlerts(r.id);
  };

  const handleDownload = async (r) => {
    setDownloading(r.id);
    try {
      const res = await downloadReport(r.id);
      downloadBlob(res.data, `trade_monitor_${r.date_from}_${r.date_to}_${r.id}.xlsx`);
    } catch (err) {
      let msg = "Отчёт недоступен";
      try { msg = JSON.parse(await err?.response?.data?.text())?.detail || msg; } catch { /* blob без JSON */ }
      toast.error(msg);
    } finally { setDownloading(null); }
  };

  const handleStatus = async (a, status) => {
    setBusyId(a.id);
    try { await setAlertStatus(a.id, status); await loadAlerts(run.id); }
    catch (err) { toast.error(errText(err, "Не удалось изменить статус")); }
    finally { setBusyId(null); }
  };

  const removeRuns = async (ids) => {
    if (!ids.length) return;
    const ok = await confirm({
      title: ids.length === 1 ? `Удалить запуск #${ids[0]} из истории?` : `Удалить из истории запусков: ${ids.length}?`,
      subtitle: "Удалятся записи запусков, их Excel-отчёты и найденные ими аномалии (кроме тех, что нашёл и другой, "
        + "оставшийся запуск). Если потом снова проверить этот период, такие аномалии найдутся заново и придут в Telegram повторно.",
      confirmText: "Удалить", danger: true,
    });
    if (!ok) return;
    setDeleting(true);
    try {
      const { data } = await deleteRuns(ids);
      const n = data.deleted?.length || 0;
      if (n) toast.success(`${n === 1 ? "Запуск удалён" : `Удалено запусков: ${n}`} · аномалий: ${data.alerts_deleted || 0}`);
      if (data.skipped_running?.length) toast.warn(`Выполняющиеся запуски не удалены: #${data.skipped_running.join(", #")}`);
      if (run && data.deleted?.includes(run.id)) { stopPoll(); setRun(null); setAlerts([]); }
      setSelected([]);
      loadRuns();
    } catch (err) { toast.error(errText(err, "Не удалось удалить")); }
    finally { setDeleting(false); }
  };

  const doneRuns = runs.filter((r) => r.status !== "running");
  const allChecked = doneRuns.length > 0 && doneRuns.every((r) => selected.includes(r.id));
  const toggleSel = (id) => setSelected((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  const running = run?.status === "running";
  const st = run?.stats || {};

  return (
    <div>
      <div className="card" style={{ marginBottom: 16 }}>
        <CardTitle>Проверить сделки за период</CardTitle>
        <p style={{ ...T.small, marginTop: 0, marginBottom: 14 }}>
          Загружаются DIRECT-сделки всех клиентов из Unity. Цена сравнивается с эталоном Unity (EOD <b>предыдущего дня</b>)
          и с медианой цен других сделок по инструменту; если Unity ещё не закрыл дни и EOD нет, грубые ошибки ищутся
          по ценам сделок за предыдущие дни. Также проверяются сумма = количество × цена, цена/количество ≤ 0, отрицательная комиссия,
          параметры инструментов и балансы. Мелкие сделки (меньше порога в настройках) по цене и сумме не проверяются.
          Результат — список аномалий и Excel со всеми сделками.
          Исключённые счета не проверяются. Период — до 31 дня.
        </p>
        <div style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">С</label>
            <input className="text-input" type="date" value={period.from} onChange={(e) => setPeriod((p) => ({ ...p, from: e.target.value }))} style={{ width: 150 }} />
          </div>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">По</label>
            <input className="text-input" type="date" value={period.to} onChange={(e) => setPeriod((p) => ({ ...p, to: e.target.value }))} style={{ width: 150 }} />
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            {PRESETS.map(([label, fn]) => (
              <button key={label} style={{ ...S.ghost, padding: "6px 10px", fontSize: 12 }} onClick={() => setPeriod(fn())}>{label}</button>
            ))}
          </div>
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 14, fontSize: 13, color: telegramReady ? T.ink : T.faint, cursor: telegramReady ? "pointer" : "not-allowed" }}
          title={telegramReady ? "" : "Telegram не настроен: Chat ID в настройках и TELEGRAM_BOT_TOKEN в env"}>
          <input type="checkbox" checked={notify && telegramReady} disabled={!telegramReady} onChange={(e) => setNotify(e.target.checked)} />
          Отправить новые аномалии в Telegram-группу
        </label>
        <div style={{ display: "flex", gap: 10, marginTop: 14, alignItems: "center" }}>
          <button className="btn" onClick={handleStart} disabled={starting || running}>
            {starting || running ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <Play size={14} style={{ marginRight: 6 }} />}
            {running ? "Идёт проверка…" : "Проверить"}
          </button>
          {running && <span style={T.small}>{run.progress || "…"}</span>}
        </div>
      </div>

      {run && run.status !== "running" && (
        <div className="card" style={{ marginBottom: 16 }}>
          <CardTitle right={run.has_report && (
            <button className="btn" onClick={() => handleDownload(run)} disabled={downloading === run.id}>
              {downloading === run.id ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <FileSpreadsheet size={14} style={{ marginRight: 6 }} />}
              Скачать Excel (все сделки)
            </button>
          )}>
            Запуск #{run.id} · {TRIGGER[run.trigger] || run.trigger} · {fmtDate(run.date_from)} — {fmtDate(run.date_to)}
          </CardTitle>
          {run.status === "error" ? (
            <div style={{ padding: 12, background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 8, color: T.red, fontSize: 13 }}>{run.error}</div>
          ) : (
            <>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
                <Stat label="Сделок проверено" value={st.trades} />
                <Stat label="Инструментов" value={st.instruments} />
                {st.transfers != null ? <Stat label="Переводов" value={st.transfers} /> : null}
                {st.net_checked ? <Stat label="Net commission проверено" value={st.net_checked} /> : null}
                <Stat label="Аномалий" value={st.alerts} color={st.alerts ? T.amber : T.green} />
                <Stat label="Из них новых" value={st.alerts_new} />
                <Stat label="Критичных" value={st.critical} color={st.critical ? T.red : T.ink} />
              </div>
              {st.trades_excluded ? <div style={{ ...T.small, marginBottom: 10 }}>Пропущено сделок по исключённым счетам: {st.trades_excluded}</div> : null}
              {st.eod_unavailable?.length ? (
                <div style={{ padding: "10px 12px", background: "#fffbeb", border: "1px solid #fde68a", borderRadius: 8, marginBottom: 12, fontSize: 12, color: "#92400e", lineHeight: 1.5 }}>
                  <b>
                    {st.eod_warning || "Unity не отдал эталонные цены (EOD) за часть дней."}
                  </b>
                  <div>Ответ Unity: {[...new Set(st.eod_unavailable.map((e) => e.error))].join("; ")}</div>
                </div>
              ) : null}
              {hiddenExcluded ? <div style={{ ...T.small, marginBottom: 8 }}>Скрыто аномалий по исключённым счетам: {hiddenExcluded}</div> : null}
              <AlertsTable items={alerts} kinds={kinds} onStatus={handleStatus} busyId={busyId} maxHeight={520} />
            </>
          )}
        </div>
      )}

      <div className="card">
        <CardTitle right={
          <div style={{ display: "flex", gap: 8 }}>
            {selected.length > 0 && (
              <button style={{ ...S.ghost, padding: "6px 10px", fontSize: 12, color: T.red, borderColor: "#fca5a5" }}
                onClick={() => removeRuns(selected)} disabled={deleting}>
                {deleting ? <Loader2 size={12} style={S.spin} /> : <Trash2 size={12} />} Удалить выбранные ({selected.length})
              </button>
            )}
            <button style={{ ...S.ghost, padding: "6px 10px", fontSize: 12 }} onClick={loadRuns}><RefreshCw size={12} /> Обновить</button>
          </div>
        }>
          История запусков
        </CardTitle>
        {!runs.length ? (
          <div style={S.empty}><span style={{ color: T.faint, fontSize: 13 }}>Запусков ещё не было</span></div>
        ) : (
          <div style={{ maxHeight: 420, overflow: "auto", border: `1px solid ${T.border}`, borderRadius: 8 }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <thead>
                <tr>
                  <th style={{ ...S.th, width: 30 }}>
                    <input type="checkbox" title="Отметить все завершённые" checked={allChecked} disabled={!doneRuns.length}
                      onChange={() => setSelected(allChecked ? [] : doneRuns.map((r) => r.id))} />
                  </th>
                  <th style={S.th}>#</th><th style={S.th}>Запущен</th><th style={S.th}>Тип</th><th style={S.th}>Период сделок</th>
                  <th style={S.th}>Статус</th><th style={{ ...S.th, textAlign: "right" }}>Сделок</th>
                  <th style={{ ...S.th, textAlign: "right" }}>Аномалий / новых</th><th style={S.th}>Кто</th><th style={S.th} />
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => {
                  const rs = RUN_STATUS[r.status] || RUN_STATUS.error;
                  const sel = run?.id === r.id;
                  return (
                    <tr key={r.id} onClick={() => openRun(r)} style={{ cursor: "pointer", background: sel ? "#e9f7f4" : undefined }}>
                      <td style={S.td} onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" checked={selected.includes(r.id)} disabled={r.status === "running"}
                          onChange={() => toggleSel(r.id)} title={r.status === "running" ? "Выполняется — удалить нельзя" : ""} />
                      </td>
                      <td style={{ ...S.td, color: T.muted }}>{r.id}</td>
                      <td style={{ ...S.td, whiteSpace: "nowrap" }}>{fmtTs(r.started_at)}</td>
                      <td style={S.td}>{TRIGGER[r.trigger] || r.trigger}</td>
                      <td style={{ ...S.td, whiteSpace: "nowrap" }}>{fmtDate(r.date_from)}{r.date_to !== r.date_from ? ` — ${fmtDate(r.date_to)}` : ""}</td>
                      <td style={S.td} title={r.error || r.progress || ""}>
                        <Pill bg={rs.bg} fg={rs.fg}>{r.status === "running" && <Loader2 size={10} style={S.spin} />}{rs.label}</Pill>
                        {r.stats?.telegram_error ? <div style={{ ...T.small, color: T.amber, fontSize: 11 }}>Telegram: ошибка</div> : null}
                        {r.stats?.eod_unavailable?.length ? <div style={{ ...T.small, color: T.amber, fontSize: 11 }}>нет EOD: {r.stats.eod_unavailable.length} дн.</div> : null}
                      </td>
                      <td style={{ ...S.td, ...S.num }}>{r.stats?.trades ?? "—"}</td>
                      <td style={{ ...S.td, ...S.num, color: r.stats?.critical ? T.red : T.ink }}>
                        {r.stats?.alerts != null ? `${r.stats.alerts} / ${r.stats.alerts_new}` : "—"}
                      </td>
                      <td style={{ ...S.td, ...T.small }}>{r.started_by || "—"}</td>
                      <td style={S.td} onClick={(e) => e.stopPropagation()}>
                        {r.has_report && (
                          <button style={S.iconBtn} title="Скачать Excel" onClick={() => handleDownload(r)} disabled={downloading === r.id}>
                            {downloading === r.id ? <Loader2 size={14} style={S.spin} /> : <Download size={14} />}
                          </button>
                        )}
                        {r.status !== "running" && (
                          <button style={{ ...S.iconBtn, color: T.red }} title="Удалить запуск" onClick={() => removeRuns([r.id])} disabled={deleting}>
                            <Trash2 size={14} />
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <ConfirmDialog />
    </div>
  );
}
