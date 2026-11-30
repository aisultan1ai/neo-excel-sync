export const T = {
  ink: "#1e293b", muted: "#64748b", faint: "#94a3b8", border: "#e2e8f0", bg: "#f8fafc",
  blue: "#065a50", green: "#15803d", red: "#b91c1c", amber: "#b45309",
  label: { fontSize: 11, fontWeight: 600, letterSpacing: "0.07em", textTransform: "uppercase", color: "#94a3b8" },
  small: { fontSize: 12, color: "#64748b" },
};

export const S = {
  ghost: { background: "#fff", border: `1px solid ${T.border}`, borderRadius: 8, padding: "8px 14px", cursor: "pointer", fontSize: 13, color: T.ink, display: "inline-flex", alignItems: "center", gap: 6 },
  th: { textAlign: "left", padding: "8px 10px", fontSize: 11, fontWeight: 600, color: T.muted, textTransform: "uppercase", letterSpacing: "0.04em", borderBottom: `1px solid ${T.border}`, background: T.bg, position: "sticky", top: 0, whiteSpace: "nowrap", zIndex: 1 },
  td: { padding: "8px 10px", fontSize: 13, color: T.ink, borderBottom: `1px solid ${T.border}`, verticalAlign: "top" },
  num: { textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" },
  empty: { textAlign: "center", padding: "28px 20px", background: T.bg, borderRadius: 8, border: `1px dashed ${T.border}` },
  iconBtn: { background: "none", border: "none", cursor: "pointer", padding: 4, borderRadius: 6, color: T.muted, display: "inline-flex", alignItems: "center" },
  spin: { animation: "spin 1s linear infinite" },
};

const pad = (n) => String(n).padStart(2, "0");
export const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const daysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return iso(d); };

export const PRESETS = [
  ["Вчера",          () => ({ from: daysAgo(1), to: daysAgo(1) })],
  ["2 дня",          () => ({ from: daysAgo(2), to: daysAgo(1) })],
  ["Сегодня",        () => ({ from: daysAgo(0), to: daysAgo(0) })],
  ["7 дней",         () => ({ from: daysAgo(7), to: daysAgo(1) })],
  ["Текущий месяц",  () => { const d = new Date(); return { from: iso(new Date(d.getFullYear(), d.getMonth(), 1)), to: iso(d) }; }],
];

// "2026-11-28" → "28.11.2026"; ISO с временем → "28.11.2026 09:00"
export const fmtDate = (s) => {
  if (!s) return "—";
  const [d, t = ""] = String(s).replace(" ", "T").split("T");
  const [y, m, day] = d.split("-");
  const hm = t.slice(0, 5);
  return `${day}.${m}.${y}${hm ? ` ${hm}` : ""}`;
};

// серверные TIMESTAMPTZ → локальное время браузера
export const fmtTs = (s) => {
  if (!s) return "—";
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return fmtDate(s);
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

export const fmtNum = (n, max = 2) =>
  n == null || n === "" ? "—" : Number(n).toLocaleString("ru-RU", { maximumFractionDigits: max });

export const errText = (err, fallback) => {
  const d = err?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => String(x.msg || "").replace(/^Value error, /, "")).join("; ");
  return fallback;
};

export const downloadBlob = (blob, filename) => {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
};

export const SEVERITY = {
  critical: { label: "Критично", bg: "#fee2e2", fg: "#b91c1c" },
  warning:  { label: "Внимание", bg: "#fef3c7", fg: "#b45309" },
};

export const STATUS = {
  new:   { label: "Новая",  bg: "#e0f2fe", fg: "#0369a1" },
  error: { label: "Ошибка", bg: "#fee2e2", fg: "#b91c1c" },
  ok:    { label: "Норма",  bg: "#dcfce7", fg: "#15803d" },
};

export const TRIGGER = { daily: "Ежедневная", intraday: "Внутридневная", manual: "Ручная" };

export const RUN_STATUS = {
  running: { label: "Выполняется", bg: "#e0f2fe", fg: "#0369a1" },
  ok:      { label: "Готово",      bg: "#dcfce7", fg: "#15803d" },
  error:   { label: "Ошибка",      bg: "#fee2e2", fg: "#b91c1c" },
};

// парсинг списка счетов из поля ввода: "123, 456 789\n1011" → [123, 456, 789, 1011]
export const parseIds = (s) =>
  [...new Set(String(s || "").split(/[^0-9]+/).filter(Boolean).map(Number).filter((n) => n > 0))];
