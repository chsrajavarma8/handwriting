import type { Coverage } from "../api";
import { charLabel } from "./common";

const GROUPS: [string, string][] = [
  ["Lower case", "abcdefghijklmnopqrstuvwxyz"],
  ["Capitals", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"],
  ["Digits", "0123456789"],
  ["Symbols", ".,!?'\"-:;()/&@%+="],
];

/** Which characters have samples, how many, and which are missing. */
export function CoverageGrid({ coverage }: { coverage: Coverage }) {
  const known = new Set(GROUPS.flatMap(([, chars]) => chars.split("")));
  const extra = Object.keys(coverage.per_char).filter((c) => !known.has(c));
  const groups = extra.length ? [...GROUPS, ["Other", extra.join("")] as [string, string]] : GROUPS;
  return (
    <div className="coverage">
      <p className="coverage-summary">
        {coverage.characters} characters, {coverage.samples} samples.{" "}
        {coverage.missing.length ? `${coverage.missing.length} common characters missing.` : "Nothing common is missing."}
      </p>
      {groups.map(([title, chars]) => (
        <section key={title} aria-label={title}>
          <h4>{title}</h4>
          <ul className="coverage-grid">
            {chars.split("").map((c) => {
              const n = coverage.per_char[c] ?? 0;
              const cls = n === 0 ? "missing" : n === 1 ? "single" : "ok";
              const name = c !== c.toLowerCase() ? `capital ${c}` : charLabel(c);
              return (
                <li
                  key={c}
                  className={`cell ${cls}`}
                  title={`${name}: ${n === 0 ? "missing" : `${n} sample${n === 1 ? "" : "s"}`}`}
                  aria-label={`${name}: ${n === 0 ? "missing" : `${n} sample${n === 1 ? "" : "s"}`}`}
                >
                  <span className="cell-char">{c}</span>
                  <span className="cell-count">{n === 0 ? "–" : n}</span>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      <p className="legend">
        <span className="cell ok swatch" aria-hidden="true" /> 2+ samples
        <span className="cell single swatch" aria-hidden="true" /> 1 sample
        <span className="cell missing swatch" aria-hidden="true" /> missing
      </p>
    </div>
  );
}
