import React, { useEffect, useState } from "react";
import { toast } from "react-toastify";
import { Loader2, Save, Send } from "lucide-react";
import { S, T, errText, fmtTs } from "../TradeMonitorPage/helpers";
import { CardTitle } from "../TradeMonitorPage/ui";
import { saveSettings, testTelegram } from "./api";

const NUM = [
  ["warn_pct",     "Предупреждение с",       "%",   "использование маржи = требуемая маржа ÷ equity"],
  ["crit_pct",     "Критично с",             "%",   "при дефиците алерт приходит всегда"],
  ["interval_min", "Опрашивать каждые",      "мин", ""],
  ["repeat_min",   "Напоминать каждые",      "мин", "пока маржа критичная или в дефиците; 0 — не напоминать"],
  ["stale_min",    "Данные устарели через",  "мин", "если Hidden Road не пересчитывал маржу; 0 — не проверять"],
];

export default function SettingsTab({ settings, onSaved }) {
  const [d, setD] = useState(settings);
  const [busy, setBusy] = useState("");
  useEffect(() => setD(settings), [settings]);

  const keys = ["chat_id", ...NUM.map(([k]) => k)];
  const dirty = keys.some((k) => String(d[k] ?? "") !== String(settings[k] ?? ""));
  const empty = NUM.some(([k]) => d[k] === "" || d[k] == null);

  const save = async () => {
    setBusy("save");
    try {
      const { data } = await saveSettings(Object.fromEntries(keys.map((k) => [k, d[k]])));
      onSaved(data);
      toast.success("Настройки сохранены");
    } catch (e) { toast.error(errText(e, "Не удалось сохранить настройки")); }
    finally { setBusy(""); }
  };
  const test = async () => {
    setBusy("test");
    try { await testTelegram(d.chat_id); toast.success("Сообщение отправлено"); }
    catch (e) { toast.error(errText(e, "Не удалось отправить сообщение")); }
    finally { setBusy(""); }
  };

  return (
    <div className="card">
      <CardTitle right={settings.updated_by ? <span style={T.small}>{settings.updated_by} · {fmtTs(settings.updated_at)}</span> : null}>Контроль маржи и алерты</CardTitle>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 16 }}>
        {NUM.map(([k, label, suffix, hint]) => (
          <div key={k} className="input-group" style={{ margin: 0 }}>
            <label className="input-label" htmlFor={`hrp-${k}`}>{label}</label>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <input id={`hrp-${k}`} className="text-input" type="number" min={0} value={d[k] ?? ""} style={{ width: 100 }}
                onChange={(e) => setD((p) => ({ ...p, [k]: e.target.value === "" ? "" : Number(e.target.value) }))} />
              <span style={T.small}>{suffix}</span>
            </div>
            {hint ? <div style={{ ...T.small, fontSize: 11, marginTop: 4 }}>{hint}</div> : null}
          </div>
        ))}
        <div className="input-group" style={{ margin: 0 }}>
          <label className="input-label" htmlFor="hrp-chat">Chat ID группы Telegram</label>
          <input id="hrp-chat" className="text-input" value={d.chat_id || ""} placeholder="как у бота сделок" style={{ width: 230 }}
            onChange={(e) => setD((p) => ({ ...p, chat_id: e.target.value }))} />
          <div style={{ ...T.small, fontSize: 11, marginTop: 4 }}>
            {!d.chat_id && settings.effective_chat_id ? `пусто — алерты идут в ${settings.effective_chat_id}` : "пусто — та же группа, что у бота мониторинга сделок"}
          </div>
        </div>
      </div>
      <div style={{ display: "flex", gap: 10, marginTop: 20 }}>
        <button className="btn" onClick={save} disabled={!dirty || empty || !!busy}>
          {busy === "save" ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <Save size={14} style={{ marginRight: 6 }} />}Сохранить
        </button>
        <button style={S.ghost} onClick={test} disabled={!!busy}>
          {busy === "test" ? <Loader2 size={14} style={S.spin} /> : <Send size={14} />}Тестовое сообщение
        </button>
      </div>
    </div>
  );
}
