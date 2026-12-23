import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "react-toastify";
import { AlertTriangle, CheckCircle, Edit2, FileDiff, FileDown, Gauge, Plus, Scale, Search, ShieldAlert, Trash2 } from "lucide-react";
import PageHeader from "../../components/PageHeader";
import useConfirm from "../../components/useConfirm";
import { LEVEL, pct, usd } from "../RiskPage/helpers";
import { RUN_STATUS, S, T, errText, fmtDate, fmtNum, fmtTs } from "../TradeMonitorPage/helpers";
import {
  checkSystemHealth, deleteProblemApi, fetchAlerts, fetchExports, fetchMargin, fetchMonitor, fetchPodftToday,
  fetchPodftTrades, fetchProblems, fetchProfile, saveProblemApi,
} from "./api";
import { AlertsBlock, Block, ExportsBlock, Note, Tile } from "./blocks";
import { getLocalYMD } from "./helpers";
import PodftModal from "./PodftModal";
import ProblemModal from "./ProblemModal";

const REFRESH_MS = 60_000;

const healthView = (h) => !h ? { ok: true, text: "Проверяю…" }
  : h.api !== "Online" ? { ok: false, text: "Сервер недоступен" }
  : h.db !== "Connected" ? { ok: false, text: "Нет связи с базой данных" }
  : { ok: true, text: "Система работает" };

const alertsView = (a) => ({
  value: fmtNum(a.total, 0),
  tone: a.critical ? "bad" : a.total ? "warn" : "ok",
  sub: a.critical ? `критичных: ${fmtNum(a.critical, 0)}` : a.total ? "критичных нет" : "новых нет",
});

const marginView = ({ settings, margin: m, fails }) => {
  if (!m) return settings.configured ? { value: "Нет данных", sub: "нажмите «Обновить» в разделе" } : { value: "Не подключено", sub: "нет ключей Hidden Road" };
  const tone = { ok: "ok", warn: "warn", crit: "bad", deficit: "bad" }[m.level];
  const left = m.excess < 0 ? `не хватает ${usd(-m.excess)}` : `запас ${usd(m.excess)}`;
  const old = !settings.enabled || fails > 0 || m.stale;
  return {
    value: pct(m.utilization), tone: old && tone === "ok" ? "idle" : tone,
    sub: `${m.level === "ok" ? "" : `${LEVEL[m.level].label}: `}${left}${old ? ` · на ${fmtTs(m.taken_at)}` : ""}`,
  };
};

const botView = ({ settings, last_daily: daily, last_run: last }) => {
  const run = daily || last;
  const when = run ? `${fmtTs(run.started_at)} · сделки за ${fmtDate(run.date_from)}${run.date_to !== run.date_from ? `–${fmtDate(run.date_to)}` : ""}` : "проверок ещё не было";
  if (!settings.enabled) return { value: "Остановлен", tone: "warn", sub: run ? `последняя: ${when}` : when };
  if (!run) return { value: "Ждёт запуска", sub: `ежедневно в ${settings.run_time}` };
  return { value: RUN_STATUS[run.status]?.label || run.status, tone: { ok: "ok", error: "bad" }[run.status], sub: when };
};

const QUICK = [
  ["/sverka", FileDiff, "Новая сверка"],
  ["/trade-export", FileDown, "Выгрузить сделки"],
  ["/positions", Scale, "Сверить позиции"],
  ["/trade-monitor?tab=check&day=yesterday", Search, "Проверить сделки за вчера", true],
];

export default function DashboardPage() {
  const [me, setMe] = useState(null);
  const [health, setHealth] = useState(null);
  const [data, setData] = useState({});           // по блокам: undefined — грузится, null — ошибка
  const [problem, setProblem] = useState(null);   // { mode, item }
  const [podftOpen, setPodftOpen] = useState(false);
  const [podftTrades, setPodftTrades] = useState([]);
  const [podftLoading, setPodftLoading] = useState(false);
  const [podftUpdatedAt, setPodftUpdatedAt] = useState(null);
  const { confirm, ConfirmDialog } = useConfirm();

  const load = useCallback((key, fetcher) => fetcher()
    .then((v) => setData((p) => ({ ...p, [key]: v })))
    .catch(() => setData((p) => ({ ...p, [key]: p[key] ?? null }))), []);

  useEffect(() => { fetchProfile().then(setMe).catch(() => setMe({ username: "", isAdmin: false, canMonitor: false })); }, []);

  const canMonitor = me?.canMonitor;
  useEffect(() => {
    if (canMonitor === undefined) return undefined;
    const refresh = () => {
      checkSystemHealth().then(setHealth);
      load("podft", fetchPodftToday);
      load("problems", fetchProblems);
      load("exports", fetchExports);
      if (canMonitor) {
        load("alerts", fetchAlerts);
        load("monitor", fetchMonitor);
        load("margin", fetchMargin);
      }
    };
    refresh();
    const id = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(id);
  }, [canMonitor, load]);

  const loadPodftTrades = useCallback(async (dateStr) => {
    setPodftLoading(true);
    try { setPodftTrades(await fetchPodftTrades(dateStr || getLocalYMD())); }
    catch { setPodftTrades([]); }
    finally { setPodftUpdatedAt(new Date()); setPodftLoading(false); }
  }, []);
  const openPodft = () => { setPodftOpen(true); loadPodftTrades(data.podft?.date); };

  const handleProblemSaved = async (action, item) => {
    if (!me?.isAdmin) return;
    if (action === "delete") {
      setProblem(null);     // карточка проблемы перекрыла бы окно подтверждения
      if (!await confirm({ title: "Удалить проблему?", subtitle: item.title, confirmText: "Удалить", danger: true })) return;
    }
    try {
      if (action === "delete") await deleteProblemApi(item.id);
      else await saveProblemApi(action, item.id, item.title, item.description);
      setProblem(null);
      await load("problems", fetchProblems);
    } catch (e) { toast.error(errText(e, "Не удалось сохранить изменения")); }
  };

  if (!me) return <div style={{ padding: 40 }}>Загрузка…</div>;

  const hv = healthView(health);
  const problems = data.problems;

  return (
    <div style={{ fontFamily: "var(--font-sans)" }}>
      <PageHeader title={me.username ? `Добро пожаловать, ${me.username}!` : "Добро пожаловать!"} subtitle="Что требует внимания сегодня"
        actions={
          <span role="status" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "8px 14px", borderRadius: 999, fontSize: 13, fontWeight: 600, background: hv.ok ? "#ecfdf5" : "#fef2f2", color: hv.ok ? "#065f46" : "#991b1b", border: `1px solid ${hv.ok ? "#a7f3d0" : "#fecaca"}` }}>
            <span style={{ width: 8, height: 8, borderRadius: "50%", background: !health ? "#94a3b8" : hv.ok ? "#10b981" : "#ef4444" }} />{hv.text}
          </span>
        } />

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 16, marginBottom: 20 }}>
        {me.canMonitor && <Tile icon={AlertTriangle} label="Новые аномалии" state={data.alerts} view={alertsView} to="/trade-monitor" />}
        {me.canMonitor && <Tile icon={Gauge} label="Маржа Hidden Road" state={data.margin} view={marginView} to="/risk" />}
        <Tile icon={CheckCircle} label="ПОД/ФТ сделки сегодня" state={data.podft} onClick={openPodft}
          view={(p) => ({ value: fmtNum(p.count, 0), sub: "открыть список", tone: p.count ? "ok" : "idle" })} />
        {me.canMonitor && <Tile icon={ShieldAlert} label="Последняя проверка бота" state={data.monitor} view={botView} to="/trade-monitor" />}
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 20, alignItems: "flex-start" }}>
        <div style={{ flex: "2 1 460px", minWidth: 0, display: "grid", gap: 20 }}>
          {me.canMonitor && <AlertsBlock alerts={data.alerts} kinds={data.monitor?.kinds} />}
          <Block title="Активные проблемы" count={problems?.length} right={me.isAdmin && (
            <button type="button" style={{ ...S.ghost, padding: "6px 12px" }} onClick={() => setProblem({ mode: "create", item: null })}><Plus size={14} />Добавить</button>
          )}>
            <div style={{ maxHeight: 300, overflowY: "auto" }}>
              {problems === undefined ? <Note>Загрузка…</Note>
                : problems === null ? <Note>Не удалось загрузить проблемы</Note>
                : !problems.length ? <Note>Активных проблем нет</Note>
                : problems.map((p) => (
                  <div key={p.id} className="dash-row">
                    <button type="button" className="dash-link" onClick={() => setProblem({ mode: "view", item: p })}>
                      <span className="dash-cut" style={{ fontSize: 13, fontWeight: 600, color: T.ink }}>{p.title}</span>
                      <span className="dash-cut" style={T.small}>{fmtTs(p.created_at).slice(0, 10)}</span>
                    </button>
                    {me.isAdmin && (
                      <>
                        <button type="button" style={S.iconBtn} title="Изменить" aria-label="Изменить проблему" onClick={() => setProblem({ mode: "edit", item: p })}><Edit2 size={15} /></button>
                        <button type="button" style={S.iconBtn} title="Удалить" aria-label="Удалить проблему" onClick={() => handleProblemSaved("delete", p)}><Trash2 size={15} /></button>
                      </>
                    )}
                  </div>
                ))}
            </div>
          </Block>
        </div>

        <div style={{ flex: "1 1 280px", minWidth: 0, display: "grid", gap: 20 }}>
          <Block title="Быстрый запуск">
            {QUICK.filter(([, , , monitorOnly]) => !monitorOnly || me.canMonitor).map(([to, Icon, label]) => (
              <Link key={to} to={to} className="dash-row" style={{ fontSize: 14, fontWeight: 500, color: T.ink }}>
                <Icon size={17} color={T.blue} />{label}
              </Link>
            ))}
          </Block>
          <ExportsBlock rows={data.exports} />
        </div>
      </div>

      {podftOpen && <PodftModal podft={data.podft || { count: 0, date: null }} podftTrades={podftTrades} podftLoading={podftLoading} podftUpdatedAt={podftUpdatedAt}
        onClose={() => { setPodftOpen(false); setPodftTrades([]); }} onRefresh={loadPodftTrades} getLocalYMD={getLocalYMD} />}
      {problem && <ProblemModal open mode={problem.mode} problem={problem.item} isAdmin={me.isAdmin}
        onClose={() => setProblem(null)} onSaved={handleProblemSaved} onEditMode={(p) => setProblem({ mode: "edit", item: p })} />}
      <ConfirmDialog />
    </div>
  );
}
