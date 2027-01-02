import { useId } from "react";

/** A pen whose tip is at 0,0 of its own coordinates. */
export function Pen({ className }: { className?: string }) {
  return (
    <g className={className} aria-hidden="true">
      <path d="M0 0 L3.2 -8.6 L7.6 -5.2 Z" fill="#0f1a52" />
      <path d="M3.2 -8.6 L17 -27 L21.4 -23.6 L7.6 -5.2 Z" fill="#ffd93b" />
      <path d="M17 -27 L19.4 -30.2 L23.8 -26.8 L21.4 -23.6 Z" fill="#e2465f" />
    </g>
  );
}

/** Rows of joined-up loops, as in a penmanship exercise book. */
export function loops(x: number, y: number, count: number, r = 4): string {
  let d = `M${x} ${y}`;
  for (let i = 0; i < count; i++) d += ` c${r * 1.5} 0 ${r * 1.9} ${-r * 3} ${r * 0.6} ${-r * 3} c${-r * 1.2} 0 ${-r * 0.6} ${r * 3} ${r * 1.1} ${r * 3}`;
  return d;
}

/** Loading: a pen line that keeps writing loops. */
export function Scribble() {
  return (
    <svg className="scribble" viewBox="0 0 64 20" aria-hidden="true">
      <path d={loops(4, 16, 8)} pathLength={100} />
    </svg>
  );
}

const WAVE = (() => {
  let d = "M8 20 q4.5 -13 9 0";
  for (let x = 17; x < 590; x += 9) d += " t9 0";
  return d;
})();

/** Progress drawn in ink: the pen sits where the work has got to. */
export function InkProgress({ pct, label }: { pct: number | undefined; label: string }) {
  const known = pct !== undefined;
  return (
    <svg
      className={`ink-progress${known ? "" : " unknown"}`}
      viewBox="-2 -14 626 42"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
    >
      <line className="ink-rule" x1="0" x2="604" y1="24" y2="24" />
      <path className="ink-ghost" d={WAVE} />
      <path className="ink-line" d={WAVE} pathLength={100} style={known ? { strokeDashoffset: 100 - pct } : undefined} />
      <g className="ink-pen" style={{ offsetPath: `path("${WAVE}")`, ...(known ? { offsetDistance: `${pct}%` } : {}) }}>
        <Pen />
      </g>
    </svg>
  );
}

/** Text whose letters ripple while work goes on; a letter that changes rises into place. */
export function LiveText({ text }: { text: string }) {
  return (
    <span className="live-text" aria-hidden="true">
      {text.split("").map((c, i) => (
        <span key={`${i}${c}`} style={{ animationDelay: `0s, ${i * 45}ms` }}>
          {c}
        </span>
      ))}
    </span>
  );
}

/** A tick that draws itself once. */
export function Tick() {
  return (
    <svg className="tick" viewBox="0 0 32 32" aria-hidden="true">
      <circle cx="16" cy="16" r="15" />
      <path d="M8.5 17 l5 5.5 L24 10.5" pathLength={100} />
    </svg>
  );
}

/** The pile of finished pages, with the page being written on top. */
export function PageStack({ finished, state }: { finished: number; state: "writing" | "done" }) {
  const clip = useId();
  const under = Math.min(finished, 5);
  return (
    <svg className={`page-stack ${state}`} viewBox="0 0 130 150" aria-hidden="true">
      {Array.from({ length: under }, (_, i) => (
        <rect key={i} className="sheet-edge" x={14 + (under - i) * 3} y={12 + (under - i) * 3} width="88" height="122" rx="1.5" />
      ))}
      <g className="sheet-top">
        <clipPath id={clip}>
          <rect x="14" y="12" width="88" height="122" />
        </clipPath>
        <rect className="sheet-face" x="14" y="12" width="88" height="122" rx="1.5" />
        <g clipPath={`url(#${clip})`}>
          <line className="sheet-margin" x1="27" x2="27" y1="12" y2="134" />
          {Array.from({ length: 7 }, (_, i) => (
            <g key={i}>
              <line className="sheet-rule" x1="14" x2="102" y1={32 + i * 15} y2={32 + i * 15} />
              <path
                className="sheet-ink"
                d={loops(31, 31 + i * 15, i === 6 ? 6 : 14, 2.6)}
                pathLength={100}
                style={{ animationDelay: `${i * 0.32}s` }}
              />
            </g>
          ))}
        </g>
      </g>
      {state === "done" && (
        <g className="stack-tick">
          <circle cx="98" cy="126" r="16" />
          <path d="M90 127 l6 6 L107 120" pathLength={100} />
        </g>
      )}
    </svg>
  );
}
