import React, { useEffect, useMemo, useRef, useState } from "react";
import { T, fmtTs } from "../TradeMonitorPage/helpers";

const PAD = { l: 82, r: 16, t: 14, b: 26 };

const niceTicks = (lo, hi, n = 4) => {
  const raw = (hi - lo) / n || 1;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw);
  const out = [];
  for (let v = Math.floor(lo / step) * step; v < hi + step; v += step) out.push(v);
  return out;
};

/** Линейный график на одной оси: series = [{ key, label, color }], refs = [{ value, label, color }].
    Там, где замеров не было дольше gapMs, линия прерывается. */
export default function LineChart({ data, series, refs = [], format, tickFormat = format, height = 230, gapMs, label }) {
  const box = useRef(null);
  const [w, setW] = useState(700);
  const [hover, setHover] = useState(null);

  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setW(Math.max(e.contentRect.width, 280)));
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);

  const pts = useMemo(() => data.map((d) => ({ ...d, _t: new Date(d.taken_at).getTime() })), [data]);
  const vals = [...pts.flatMap((p) => series.map((s) => p[s.key])), ...refs.map((r) => r.value)].filter((v) => v != null);
  const ticks = niceTicks(Math.min(...vals), Math.max(...vals));
  const y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const t0 = pts[0]._t, t1 = pts[pts.length - 1]._t;
  const x = (t) => PAD.l + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * (w - PAD.l - PAD.r);
  const y = (v) => PAD.t + (1 - (v - y0) / (y1 - y0)) * (height - PAD.t - PAD.b);

  const path = (key) => {
    let d = "", prev = null;
    pts.forEach((p) => {
      if (p[key] == null) { prev = null; return; }
      d += `${prev != null && p._t - prev <= gapMs ? "L" : "M"}${x(p._t).toFixed(1)},${y(p[key]).toFixed(1)}`;
      prev = p._t;
    });
    return d;
  };

  const onMove = (e) => {
    const px = e.clientX - box.current.getBoundingClientRect().left;
    let best = 0;
    pts.forEach((p, i) => { if (Math.abs(x(p._t) - px) < Math.abs(x(pts[best]._t) - px)) best = i; });
    setHover(best);
  };
  const onKey = (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    setHover((h) => Math.min(Math.max((h ?? pts.length - 1) + step, 0), pts.length - 1));
  };

  const h = hover != null ? pts[Math.min(hover, pts.length - 1)] : null;
  const last = pts[pts.length - 1];
  const nx = Math.max(2, Math.min(6, Math.floor(w / 150)));
  const xTicks = t1 === t0 ? [t0] : Array.from({ length: nx }, (_, i) => t0 + ((t1 - t0) * i) / (nx - 1));
  const tickText = (t) => (t1 - t0 > 36 * 3600e3 ? fmtTs(t).slice(0, 5) : fmtTs(t).slice(11));

  return (
    <div>
      {series.length > 1 && (
        <div style={{ display: "flex", gap: 16, marginBottom: 6 }}>
          {series.map((s) => (
            <span key={s.key} style={{ ...T.small, display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span style={{ width: 16, height: 2, background: s.color }} />{s.label}
            </span>
          ))}
        </div>
      )}
      <div ref={box} style={{ position: "relative" }}>
        <svg width={w} height={height} role="img" aria-label={label} tabIndex={0} style={{ display: "block", touchAction: "pan-y" }}
          onPointerMove={onMove} onPointerLeave={() => setHover(null)} onKeyDown={onKey} onBlur={() => setHover(null)}>
          {ticks.map((v) => (
            <g key={v}>
              <line x1={PAD.l} x2={w - PAD.r} y1={y(v)} y2={y(v)} stroke={T.border} />
              <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" fontSize="11" fill={T.muted}>{tickFormat(v)}</text>
            </g>
          ))}
          {xTicks.map((t, i) => (
            <text key={t} x={x(t)} y={height - 8} fontSize="11" fill={T.muted}
              textAnchor={xTicks.length === 1 ? "middle" : i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle"}>{tickText(t)}</text>
          ))}
          {refs.map((r) => (
            <g key={r.label}>
              <line x1={PAD.l} x2={w - PAD.r} y1={y(r.value)} y2={y(r.value)} stroke={r.color} strokeWidth="1" strokeDasharray="4 4" />
              <text x={PAD.l + 6} y={y(r.value) - 5} fontSize="11" fill={T.muted}>{r.label}</text>
            </g>
          ))}
          {series.map((s) => (
            <path key={s.key} d={path(s.key)} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          ))}
          {h && <line x1={x(h._t)} x2={x(h._t)} y1={PAD.t} y2={height - PAD.b} stroke={T.faint} />}
          {series.map((s) => {
            const p = h || last;
            return p[s.key] == null ? null
              : <circle key={s.key} cx={x(p._t)} cy={y(p[s.key])} r="4" fill={s.color} stroke="#fff" strokeWidth="2" />;
          })}
        </svg>
        {h && (
          <div style={{
            position: "absolute", top: 8, pointerEvents: "none", background: "#fff", border: `1px solid ${T.border}`, borderRadius: 8,
            padding: "8px 10px", boxShadow: "0 6px 20px rgba(15,23,42,0.12)", whiteSpace: "nowrap",
            ...(x(h._t) > w / 2 ? { right: w - x(h._t) + 12 } : { left: x(h._t) + 12 }),
          }}>
            <div style={{ ...T.small, marginBottom: 4 }}>{fmtTs(h.taken_at)}</div>
            {series.map((s) => (
              <div key={s.key} style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13, color: T.ink }}>
                <span style={{ width: 12, height: 2, background: s.color }} />
                <b style={{ fontVariantNumeric: "tabular-nums" }}>{format(h[s.key])}</b>
                <span style={T.small}>{s.label}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
