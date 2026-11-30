import React, { useCallback, useEffect, useState } from "react";
import { toast } from "react-toastify";
import { Ban, Loader2, Plus, Search, Trash2 } from "lucide-react";
import useConfirm from "../../components/useConfirm";
import { addExcluded, listExcluded, removeExcluded, searchAccounts } from "./api";
import { S, T, errText, fmtNum, fmtTs, parseIds } from "./helpers";
import { CardTitle } from "./ui";

export default function ExcludedTab({ active }) {
  const [items, setItems] = useState([]);
  const [idsText, setIdsText] = useState("");
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [q, setQ] = useState("");
  const [found, setFound] = useState([]);
  const [searching, setSearching] = useState(false);
  const { confirm, ConfirmDialog } = useConfirm();

  const load = useCallback(() => listExcluded().then(({ data }) => setItems(data || []))
    .catch((err) => toast.error(errText(err, "Ошибка загрузки"))), []);
  useEffect(() => { if (active) load(); }, [active, load]);

  useEffect(() => {
    if (!active) return undefined;
    const t = setTimeout(() => {
      setSearching(true);
      searchAccounts(q).then(({ data }) => setFound(data || [])).catch(() => {}).finally(() => setSearching(false));
    }, 300);
    return () => clearTimeout(t);
  }, [q, active]);

  const excludedSet = new Set(items.map((i) => Number(i.account_id)));

  const add = async (ids, cmt) => {
    if (!ids.length) { toast.warn("Укажите номера счетов"); return; }
    setSaving(true);
    try {
      await addExcluded(ids, cmt);
      toast.success(`${ids.length === 1 ? `Счёт ${ids[0]} исключён из мониторинга` : `Исключено счетов: ${ids.length}`} — его аномалии скрыты`);
      setIdsText(""); setComment("");
      load();
    } catch (err) { toast.error(errText(err, "Не удалось добавить")); }
    finally { setSaving(false); }
  };

  const handleRemove = async (row) => {
    const ok = await confirm({ title: `Вернуть счёт ${row.account_id} в мониторинг?`, confirmText: "Вернуть" });
    if (!ok) return;
    try { await removeExcluded(row.account_id); toast.success("Счёт снова проверяется"); load(); }
    catch (err) { toast.error(errText(err, "Ошибка")); }
  };

  const parsed = parseIds(idsText);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1.2fr) minmax(0, 1fr)", gap: 16, alignItems: "start" }}>
      <div className="card">
        <CardTitle>Исключённые счета · {items.length}</CardTitle>
        <p style={{ ...T.small, marginTop: 0 }}>
          По этим счетам не проверяются сделки и балансы и не приходят алерты (например, счета провайдеров ликвидности, тестовые, внутренние).
          Аномалии, найденные по счёту раньше, тоже скрываются; если вернуть счёт в мониторинг — они снова появятся.
        </p>
        {!items.length ? (
          <div style={S.empty}><Ban size={20} color={T.faint} /><div style={{ color: T.faint, fontSize: 13, marginTop: 6 }}>Все счета проверяются</div></div>
        ) : (
          <div style={{ maxHeight: 560, overflow: "auto", border: `1px solid ${T.border}`, borderRadius: 8 }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <thead><tr>
                <th style={S.th}>Счёт</th><th style={S.th}>Клиент</th><th style={S.th}>Комментарий</th><th style={S.th}>Добавил</th><th style={S.th} />
              </tr></thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.account_id}>
                    <td style={{ ...S.td, fontFamily: "var(--font-mono)" }}>{r.account_id}</td>
                    <td style={S.td}>{r.account_name || "—"}{r.balance != null ? <div style={T.small}>баланс {fmtNum(r.balance)}</div> : null}</td>
                    <td style={{ ...S.td, ...T.small }}>{r.comment || ""}</td>
                    <td style={{ ...S.td, ...T.small, whiteSpace: "nowrap" }}>{r.created_by || "—"}<div style={{ fontSize: 11 }}>{fmtTs(r.created_at)}</div></td>
                    <td style={S.td}>
                      <button style={{ ...S.iconBtn, color: T.red }} title="Вернуть в мониторинг" onClick={() => handleRemove(r)}><Trash2 size={14} /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <div className="card">
          <CardTitle>Исключить по номерам</CardTitle>
          <div className="input-group" style={{ marginBottom: 12 }}>
            <label className="input-label">Номера счетов (через запятую, пробел или с новой строки)</label>
            <textarea className="text-input" rows={3} value={idsText} onChange={(e) => setIdsText(e.target.value)}
              placeholder="12345, 67890" style={{ resize: "vertical", fontFamily: "var(--font-mono)" }} />
            {parsed.length > 0 && <div style={{ ...T.small, marginTop: 4 }}>Распознано: {parsed.length}</div>}
          </div>
          <div className="input-group" style={{ marginBottom: 12 }}>
            <label className="input-label">Комментарий (почему исключён)</label>
            <input className="text-input" value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Например: счёт LP-провайдера" maxLength={300} />
          </div>
          <button className="btn" onClick={() => add(parsed, comment)} disabled={saving || !parsed.length}>
            {saving ? <Loader2 size={14} style={{ ...S.spin, marginRight: 6 }} /> : <Plus size={14} style={{ marginRight: 6 }} />}Исключить
          </button>
        </div>

        <div className="card">
          <CardTitle>Найти счёт</CardTitle>
          <div style={{ position: "relative", marginBottom: 10 }}>
            <Search size={14} color={T.faint} style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)" }} />
            <input className="text-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Номер или имя клиента" style={{ paddingLeft: 30 }} />
          </div>
          {searching && <div style={T.small}>Поиск…</div>}
          {!searching && !found.length && (
            <div style={{ ...T.small }}>Список счетов появится после первой ежедневной проверки (снимок балансов из Unity).</div>
          )}
          <div style={{ maxHeight: 320, overflow: "auto" }}>
            {found.map((a) => {
              const ex = excludedSet.has(Number(a.account_id));
              return (
                <div key={a.account_id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "7px 4px", borderBottom: `1px solid ${T.border}` }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 13 }}>{a.account_id}</span>
                    <span style={{ fontSize: 13, color: T.ink, marginLeft: 8 }}>{a.account_name || ""}</span>
                    <div style={{ ...T.small, fontSize: 11 }}>баланс {fmtNum(a.balance)}{a.relation ? ` · ${a.relation}` : ""}</div>
                  </div>
                  <button style={{ ...S.ghost, padding: "4px 10px", fontSize: 12, opacity: ex ? 0.5 : 1 }} disabled={ex || saving}
                    onClick={() => add([Number(a.account_id)], null)}>
                    {ex ? "Исключён" : "Исключить"}
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      </div>
      <ConfirmDialog />
    </div>
  );
}
