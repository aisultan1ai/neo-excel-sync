import React, { useEffect, useState } from "react";
import { toast } from "react-toastify";
import { Loader2, Save, Send } from "lucide-react";
import { saveSettings, testTelegram } from "./api";
import { S, T, errText, fmtTs } from "./helpers";
import { CardTitle, Pill, Toggle } from "./ui";

const CHECKS = [
  ["price",              "Цена сделки vs рынок",        "Цена отличается больше порога и от EOD Unity, и от медианы других сделок по инструменту. Ошибка масштаба (×100, ÷100, 1/x) — всегда."],
  ["eod_jump",           "Скачок эталонной цены",       "EOD изменилась день-к-дню сильнее порога — до того, как по ней пройдут сделки."],
  ["amount_mismatch",    "Сумма ≠ количество × цена",    "quoteAmount не сходится с amount × price (с учётом lotSize, пенсов, наценки и округления)."],
  ["invalid",            "Цена или количество ≤ 0",      "Нулевая или отрицательная цена / количество."],
  ["commission",         "Отрицательная комиссия",       "Комиссия по сделке меньше нуля."],
  ["instrument_changed", "Параметры инструмента",        "Изменились lotSize, priceUnit, mpi, minOrderSize, валюты, isInverse…"],
  ["balance_jump",       "Баланс счёта",                 "Резкий рост/падение баланса, не объяснённый вводом/выводом средств."],
  ["net_commission",     "Net commission (FU)",          "Net commission = Commission − комиссия сделки LP. Алерт, если комиссия LP не начислена (net = commission) или net ≤ 0."],
  ["transfer",           "Переводы между счетами",       "Каждый перевод (транзакция TRANSFER): с какого счёта на какой, между своими счетами клиента или нет."],
];

const CAT_LABEL = { default: "По умолчанию", FX: "FX (валюты, крипто)", EQ: "EQ (акции)", BO: "BO (облигации)", FU: "FU (фьючерсы)", CFD: "CFD", OP: "OP (опционы)", CASH: "CASH" };

const NumField = ({ label, hint, value, onChange, suffix, width = 140, step = "any", min = 0 }) => (
  <div className="input-group" style={{ margin: 0 }}>
    <label className="input-label">{label}</label>
    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
      <input className="text-input" type="number" step={step} min={min} value={value ?? ""} style={{ width }}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />
      {suffix ? <span style={T.small}>{suffix}</span> : null}
    </div>
    {hint ? <div style={{ ...T.small, fontSize: 11, marginTop: 4, maxWidth: 260 }}>{hint}</div> : null}
  </div>
);

const Grid = ({ children }) => (
  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 16 }}>{children}</div>
);

const FIELDS = [
  "chat_id", "run_time", "tz_offset_hours", "skip_weekends", "lookback_days", "intraday_interval_min",
  "show_client_names", "send_empty_summary", "max_alerts_in_telegram", "checks", "price_dev_pct",
  "peer_min_trades", "min_trade_amount", "eod_jump_pct", "eod_jump_scope", "amount_tolerance_pct",
  "balance_jump_ratio", "balance_jump_abs", "balance_min", "transfer_scope", "transfer_min_amount",
  "net_comm_categories", "net_comm_window_sec", "net_comm_no_lp",
];

export default function SettingsTab({ settings, categories, onSaved }) {
  const [d, setD] = useState(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);

  useEffect(() => { if (settings) setD(JSON.parse(JSON.stringify(settings))); }, [settings]);
  if (!d) return <div style={{ padding: 40, textAlign: "center", color: T.muted }}>Загрузка…</div>;

  const set = (k) => (v) => setD((p) => ({ ...p, [k]: v }));
  const setCheck = (k) => (v) => setD((p) => ({ ...p, checks: { ...p.checks, [k]: v } }));
  const setCat = (k) => (v) => setD((p) => ({ ...p, price_dev_pct: { ...p.price_dev_pct, [k]: v } }));
  const dirty = FIELDS.some((k) => JSON.stringify(d[k]) !== JSON.stringify(settings[k]));

  const save = async (extra = {}) => {
    const payload = {};
    FIELDS.forEach((k) => { if (d[k] !== null && d[k] !== undefined) payload[k] = d[k]; });
    const pdp = {};
    Object.entries(payload.price_dev_pct || {}).forEach(([k, v]) => { if (v != null && v > 0) pdp[k] = v; });
    payload.price_dev_pct = pdp;
    setSaving(true);
    try {
      const { data } = await saveSettings({ ...payload, ...extra });
      toast.success("Настройки сохранены");
      onSaved(data);
    } catch (err) { toast.error(errText(err, "Ошибка сохранения")); }
    finally { setSaving(false); }
  };

  const handleTest = async () => {
    setTesting(true);
    try { await testTelegram(d.chat_id); toast.success("Тестовое сообщение отправлено — проверьте группу"); }
    catch (err) { toast.error(errText(err, "Не удалось отправить")); }
    finally { setTesting(false); }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16, paddingBottom: 70 }}>
      {/* Telegram и источник данных */}
      <div className="card">
        <CardTitle>Telegram и Unity API</CardTitle>
        <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "flex-start" }}>
          <div style={{ minWidth: 320 }}>
            <div className="input-group" style={{ marginBottom: 8 }}>
              <label className="input-label">Chat ID группы</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input className="text-input" value={d.chat_id || ""} onChange={(e) => set("chat_id")(e.target.value)}
                  placeholder="-1001234567890" style={{ width: 220, fontFamily: "var(--font-mono)" }} />
                <button style={S.ghost} onClick={handleTest} disabled={testing || !d.chat_id || !settings.bot_token_configured}>
                  {testing ? <Loader2 size={14} style={S.spin} /> : <Send size={14} />} Тест
                </button>
              </div>
            </div>
            <div style={{ ...T.small, fontSize: 11, maxWidth: 360, lineHeight: 1.5 }}>
              Добавьте бота в группу и отправьте в ней любое сообщение; Chat ID группы начинается с <code>-100</code>
              (его покажет, например, @getidsbot). Токен бота задаётся в переменной окружения <code>TELEGRAM_BOT_TOKEN</code>.
            </div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
            <div>Токен бота (env):{" "}
              {settings.bot_token_configured ? <Pill bg="#dcfce7" fg="#15803d">задан</Pill> : <Pill bg="#fee2e2" fg="#b91c1c">не задан TELEGRAM_BOT_TOKEN</Pill>}
            </div>
            <div>Unity API:{" "}
              {settings.unity_configured
                ? <Pill bg="#dcfce7" fg="#15803d">подключён{settings.unity_owner ? ` · настройки ${settings.unity_owner}` : " · из env"}</Pill>
                : <Pill bg="#fee2e2" fg="#b91c1c">не настроен</Pill>}
            </div>
            <button style={{ ...S.ghost, padding: "5px 10px", fontSize: 12, width: "fit-content" }} onClick={() => save({ use_my_unity: true })} disabled={saving}>
              Использовать мои настройки Unity
            </button>
            <div style={{ ...T.small, fontSize: 11, maxWidth: 340 }}>
              Base URL и токен Unity берутся из раздела «Остатки» → Настройки (или из env UNITY_BASE_URL / UNITY_AUTH_TOKEN).
            </div>
          </div>
        </div>
      </div>

      {/* Расписание */}
      <div className="card">
        <CardTitle>Расписание и сообщения</CardTitle>
        <Grid>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Время ежедневной проверки</label>
            <input className="text-input" type="time" value={d.run_time || "09:00"} onChange={(e) => set("run_time")(e.target.value)} style={{ width: 140 }} />
            <div style={{ ...T.small, fontSize: 11, marginTop: 4 }}>Проверяются сделки за прошедшие дни, снимается баланс всех счетов</div>
          </div>
          <NumField label="Часовой пояс, UTC+" value={d.tz_offset_hours} onChange={set("tz_offset_hours")} step="0.5" min={-12} width={90}
            hint="Казахстан — 5" />
          <NumField label="Сколько дней проверять" value={d.lookback_days} onChange={set("lookback_days")} step="1" min={1} width={90} suffix="дн."
            hint="2 = вчера и позавчера: поздно проведённые сделки и скачки эталона за 2 дня не потеряются" />
          <NumField label="Внутридневная проверка" value={d.intraday_interval_min} onChange={set("intraday_interval_min")} step="5" min={0} width={90} suffix="мин"
            hint="0 — выключена. Иначе сделки текущего дня проверяются каждые N минут, в Telegram — только новые аномалии" />
          <NumField label="Макс. алертов в одном сообщении" value={d.max_alerts_in_telegram} onChange={set("max_alerts_in_telegram")} step="1" min={1} width={90} />
        </Grid>
        <div style={{ marginTop: 12, display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 4 }}>
          <Toggle checked={!!d.send_empty_summary} onChange={set("send_empty_summary")} label="Сводка, даже если аномалий нет"
            hint="Каждое утро «✅ аномалий не найдено» — видно, что проверка вообще работает" />
          <Toggle checked={!!d.skip_weekends} onChange={set("skip_weekends")} label="Не проверять в выходные"
            hint="В понедельник проверка догонит пропущенные дни" />
          <Toggle checked={!!d.show_client_names} onChange={set("show_client_names")} label="Имена клиентов в Telegram"
            hint="По умолчанию в группу уходят только номера счетов" />
        </div>
      </div>

      {/* Проверки */}
      <div className="card">
        <CardTitle>Какие проверки включены</CardTitle>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(340px, 1fr))", gap: "2px 20px" }}>
          {CHECKS.map(([k, label, hint]) => (
            <Toggle key={k} checked={d.checks?.[k] !== false} onChange={setCheck(k)} label={label} hint={hint} />
          ))}
        </div>
      </div>

      {/* Пороги */}
      <div className="card">
        <CardTitle>Пороги</CardTitle>
        <div style={{ ...T.label, marginBottom: 4 }}>Допустимое отклонение цены сделки от рынка, по категориям</div>
        <div style={{ ...T.small, fontSize: 11, marginBottom: 10 }}>
          Аномалия — если цена отличается больше порога и от EOD Unity, и от медианы цен других сделок
          (за день, а если других сделок в этот день мало — за весь проверяемый период).
        </div>
        <Grid>
          {categories.map((c) => (
            <NumField key={c} label={CAT_LABEL[c] || c} value={d.price_dev_pct?.[c]} onChange={setCat(c)} suffix="%" width={90}
              hint={c === "default" ? "для категорий без своего порога" : undefined} />
          ))}
        </Grid>

        <div style={{ ...T.label, margin: "20px 0 8px" }}>Сделки и эталон</div>
        <Grid>
          <NumField label="Не проверять сделки меньше" value={d.min_trade_amount} onChange={set("min_trade_amount")} width={120}
            hint="в валюте котировки; отсекает дробные сделки на центы. 0 — проверять все" />
          <NumField label="Мин. сделок для медианы" value={d.peer_min_trades} onChange={set("peer_min_trades")} step="1" min={2} width={90} />
          <NumField label="Допуск: сумма ≈ кол-во × цена" value={d.amount_tolerance_pct} onChange={set("amount_tolerance_pct")} suffix="%" width={90}
            hint="плюс 1 единица валюты на округление" />
          <NumField label="Скачок EOD день-к-дню" value={d.eod_jump_pct} onChange={set("eod_jump_pct")} suffix="%" width={90} />
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Скачки EOD смотреть по</label>
            <select className="text-input" value={d.eod_jump_scope} onChange={(e) => set("eod_jump_scope")(e.target.value)} style={{ width: 230 }}>
              <option value="traded">инструментам со сделками</option>
              <option value="all">всем инструментам брокера</option>
            </select>
          </div>
        </Grid>

        <div style={{ ...T.label, margin: "20px 0 8px" }}>Баланс счёта (сравнение со вчерашним снимком, за вычетом ввода/вывода)</div>
        <Grid>
          <NumField label="Изменение в" value={d.balance_jump_ratio} onChange={set("balance_jump_ratio")} suffix="раз" width={90} hint="например 500 тыс → 1,5 млн при 3" />
          <NumField label="или на сумму от" value={d.balance_jump_abs} onChange={set("balance_jump_abs")} width={150} />
          <NumField label="Не смотреть счета меньше" value={d.balance_min} onChange={set("balance_min")} width={150} hint="мелкие счета не шумят" />
        </Grid>

        <div style={{ ...T.label, margin: "20px 0 8px" }}>Net commission (комиссия клиента − комиссия сделки LP)</div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
          {categories.filter((c) => c !== "default").map((c) => {
            const on = (d.net_comm_categories || []).includes(c);
            return (
              <button key={c} type="button" className="btn" onClick={() => set("net_comm_categories")(
                on ? d.net_comm_categories.filter((x) => x !== c) : [...(d.net_comm_categories || []), c])}
                style={{ padding: "4px 12px", fontSize: 12, background: on ? T.blue : "#fff", color: on ? "#fff" : T.ink, border: `1px solid ${on ? T.blue : T.border}` }}>
                {CAT_LABEL[c] || c}
              </button>
            );
          })}
        </div>
        <Grid>
          <NumField label="Окно поиска сделки LP" value={d.net_comm_window_sec} onChange={set("net_comm_window_sec")} suffix="сек" width={90}
            hint="сделка LP: тот же инструмент, сторона и объём, ближайшая по времени" />
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Сделка LP не найдена</label>
            <Toggle checked={!!d.net_comm_no_lp} onChange={set("net_comm_no_lp")} label="сообщать (net = commission)" />
          </div>
        </Grid>

        <div style={{ ...T.label, margin: "20px 0 8px" }}>Переводы между счетами (TRANSFER)</div>
        <Grid>
          <div className="input-group" style={{ margin: 0 }}>
            <label className="input-label">Присылать</label>
            <select className="text-input" value={d.transfer_scope} onChange={(e) => set("transfer_scope")(e.target.value)} style={{ width: 230 }}>
              <option value="all">все переводы</option>
              <option value="own">только между своими счетами</option>
            </select>
            <div style={{ ...T.small, fontSize: 11, marginTop: 4, maxWidth: 260 }}>«свои» — у обоих счетов один клиентский профиль Unity</div>
          </div>
          <NumField label="Не присылать переводы меньше" value={d.transfer_min_amount} onChange={set("transfer_min_amount")} width={150}
            hint="в валюте перевода; 0 — все. В Excel попадают все переводы" />
        </Grid>
      </div>

      {/* липкая панель сохранения */}
      <div style={{ position: "sticky", bottom: 12, display: "flex", justifyContent: "flex-end", alignItems: "center", gap: 12, padding: "10px 14px", background: "#fff", border: `1px solid ${dirty ? "#7fd9cb" : T.border}`, borderRadius: 10, boxShadow: "0 6px 20px rgba(15,23,42,0.08)" }}>
        <span style={T.small}>
          {dirty ? "Есть несохранённые изменения" : settings.updated_by ? `Сохранено: ${settings.updated_by} · ${fmtTs(settings.updated_at)}` : ""}
        </span>
        {dirty && <button style={S.ghost} onClick={() => setD(JSON.parse(JSON.stringify(settings)))}>Отменить</button>}
        <button className="btn" onClick={() => save()} disabled={saving || !dirty}>
          {saving ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <Save size={14} style={{ marginRight: 6 }} />}Сохранить
        </button>
      </div>
    </div>
  );
}
