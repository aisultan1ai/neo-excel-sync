import { AlertTriangle, CheckCircle2, OctagonAlert } from "lucide-react";

export const LEVEL = {
  ok:      { label: "Маржи хватает",      bg: "#dcfce7", fg: "#15803d", Icon: CheckCircle2 },
  warn:    { label: "Маржа под нагрузкой", bg: "#fef3c7", fg: "#92400e", Icon: AlertTriangle },
  crit:    { label: "Запас почти исчерпан", bg: "#fee2e2", fg: "#b91c1c", Icon: AlertTriangle },
  deficit: { label: "Дефицит маржи",      bg: "#b91c1c", fg: "#ffffff", Icon: OctagonAlert },
};

export const usd = (v) => v == null ? "—" : `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("ru-RU", { maximumFractionDigits: 0 })}`;
export const pct = (v) => v == null ? "—" : `${v.toLocaleString("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;

export const usdShort = (v) => {
  const a = Math.abs(v), sign = v < 0 ? "−" : "";
  const f = (x) => x.toLocaleString("ru-RU", { maximumFractionDigits: 2 });
  if (a >= 1e9) return `${sign}$${f(a / 1e9)} млрд`;
  if (a >= 1e6) return `${sign}$${f(a / 1e6)} млн`;
  if (a >= 1e3) return `${sign}$${f(a / 1e3)} тыс`;
  return `${sign}$${f(a)}`;
};
