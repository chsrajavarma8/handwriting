import type { ReactNode } from "react";
import type { SettingField, Settings, SettingsInfo } from "../api";

const GROUPS: { title: string; names: string[]; open?: boolean }[] = [
  { title: "Paper and ink", names: ["paper", "ink", "orientation"], open: true },
  { title: "Size and spacing", names: ["size_mm", "line_spacing_mm", "letter_spacing", "word_spacing"], open: true },
  { title: "Natural look", names: ["randomness", "rotation", "baseline_variation", "slant", "ink_variation", "seed"] },
  { title: "Text layout", names: ["align", "paragraph_spacing", "indent_mm", "page_numbers", "missing"] },
  { title: "Headings", names: ["heading_scale", "subheading_scale", "underline_headings"] },
  { title: "Margins", names: ["margin_top_mm", "margin_bottom_mm", "margin_left_mm", "margin_right_mm"] },
];

const PRESET_HINT: Record<string, string> = {
  neat: "Even and careful",
  natural: "Everyday writing",
  fast: "Quick and slanted",
};
const INK_HEX: Record<string, string> = { blue: "#1c2e82", black: "#202026" };

const words = (s: string) => {
  const t = s.replace(/_/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
};

/** A setting's value as people read it: "2.7 mm", "Yes", "Ruled blue". */
export function showValue(f: SettingField, v: unknown): string {
  if (v === undefined || v === null || v === "") return "Not set";
  if (f.type === "boolean") return v ? "Yes" : "No";
  if (f.type === "number" || f.type === "integer") {
    const unit = /\((mm|degrees)\)/.exec(f.label)?.[1];
    return unit === "mm" ? `${v} mm` : unit === "degrees" ? `${v}°` : String(v);
  }
  return String(v).startsWith("#") ? String(v) : words(String(v));
}

const plainLabel = (f: SettingField) => f.label.replace(/ \((mm|degrees)\)/, "");

/** Every setting the next page will be written with; the changed ones are highlighted. */
export function SettingsInUse({ info, settings, onReset }: { info: SettingsInfo; settings: Settings; onReset: () => void }) {
  const changed = (f: SettingField) => settings[f.name] !== undefined && settings[f.name] !== info.defaults[f.name];
  const n = info.fields.filter(changed).length;
  const main = ["preset", "paper", "ink", "size_mm", "line_spacing_mm"];
  const top = main.map((m) => info.fields.find((f) => f.name === m)).filter((f): f is SettingField => !!f);
  return (
    <div className="in-use">
      <div className="in-use-head">
        <h4>Settings in use</h4>
        <span className="hint">{n === 0 ? "All standard" : `${n} changed`}</span>
        {n > 0 && (
          <button type="button" className="link" onClick={onReset}>
            Reset to standard
          </button>
        )}
      </div>
      <ul className="in-use-main">
        {top.map((f) => (
          <li key={f.name} className={changed(f) ? "changed" : undefined}>
            <span>{plainLabel(f)}</span>
            <strong key={String(settings[f.name])}>{showValue(f, settings[f.name])}</strong>
          </li>
        ))}
      </ul>
      <details>
        <summary>All details</summary>
        <dl className="in-use-all">
          {info.fields.map((f) => (
            <div key={f.name} className={changed(f) ? "changed" : undefined}>
              <dt>{plainLabel(f)}</dt>
              <dd>{showValue(f, settings[f.name])}</dd>
            </div>
          ))}
        </dl>
      </details>
    </div>
  );
}

export function SettingsForm({
  info,
  settings,
  onChange,
  errors,
  notes,
}: {
  info: SettingsInfo;
  settings: Settings;
  onChange: (s: Settings) => void;
  errors: Record<string, string>;
  notes: Record<string, string>;
}) {
  const grouped = new Set(GROUPS.flatMap((g) => g.names));
  const rest = info.fields.map((f) => f.name).filter((n) => n !== "preset" && !grouped.has(n));
  const groups = rest.length ? [...GROUPS, { title: "Other", names: rest }] : GROUPS;
  return (
    <div className="settings">
      <Cards
        legend="Preset"
        name="preset"
        value={String(settings.preset ?? "natural")}
        options={Object.keys(info.presets).map((p) => ({ value: p, label: words(p), hint: PRESET_HINT[p] }))}
        onPick={(p) => onChange({ ...settings, ...info.presets[p], preset: p })}
      />
      {groups.map((g) => {
        const fields = g.names.map((n) => info.fields.find((f) => f.name === n)).filter((f): f is SettingField => !!f);
        if (fields.length === 0) return null;
        const bad = fields.some((f) => errors[f.name]);
        return (
          <details key={g.title} className="setting-group" open={g.open || bad || undefined}>
            <summary>{g.title}</summary>
            <div className="setting-fields">
              {fields.map((f) => (
                <Field
                  key={f.name}
                  field={f}
                  value={settings[f.name]}
                  error={errors[f.name]}
                  note={notes[f.name]}
                  onChange={(v) => onChange({ ...settings, [f.name]: v })}
                />
              ))}
            </div>
          </details>
        );
      })}
    </div>
  );
}

/** Radio buttons drawn as small cards. */
function Cards({
  legend,
  name,
  value,
  options,
  onPick,
}: {
  legend: string;
  name: string;
  value: string;
  options: { value: string; label: string; hint?: string; art?: ReactNode }[];
  onPick: (v: string) => void;
}) {
  return (
    <fieldset className="cards">
      <legend>{legend}</legend>
      <div className="cards-row">
        {options.map((o) => (
          <label key={o.value} className="pick">
            <input type="radio" name={`set-${name}`} value={o.value} checked={value === o.value} onChange={() => onPick(o.value)} />
            {o.art}
            <span>{o.label}</span>
            {o.hint && <small aria-hidden="true">{o.hint}</small>}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Field({
  field,
  value,
  error,
  note,
  onChange,
}: {
  field: SettingField;
  value: unknown;
  error?: string;
  note?: string;
  onChange: (v: unknown) => void;
}) {
  const id = `set-${field.name}`;
  const described = error ? `${id}-err` : note ? `${id}-note` : undefined;
  const message = error ? (
    <span id={`${id}-err`} className="field-error">
      {error}
    </span>
  ) : note ? (
    <span id={`${id}-note`} className="field-note">
      {note}
    </span>
  ) : null;

  if (field.name === "paper") {
    return (
      <div className="field wide">
        <Cards
          legend={field.label}
          name={field.name}
          value={String(value)}
          options={field.choices!.map((c) => ({
            value: c,
            label: words(c),
            art: <span className={`paper-art ${c}`} aria-hidden="true" />,
          }))}
          onPick={onChange}
        />
        {message}
      </div>
    );
  }
  if (field.type === "color") {
    const isHex = typeof value === "string" && value.startsWith("#");
    return (
      <div className="field wide">
        <Cards
          legend={field.label}
          name={field.name}
          value={isHex ? "custom" : String(value)}
          options={[...field.choices!, "custom"].map((c) => ({
            value: c,
            label: words(c),
            art: (
              <span
                className={`ink-art${c === "custom" && !isHex ? " any" : ""}`}
                style={{ background: c === "custom" ? (isHex ? String(value) : undefined) : (INK_HEX[c] ?? c) }}
                aria-hidden="true"
              />
            ),
          }))}
          onPick={(c) => onChange(c === "custom" ? "#1a6b4f" : c)}
        />
        {isHex && (
          <label className="row">
            <input type="color" value={String(value)} onChange={(e) => onChange(e.target.value)} />
            Custom ink colour
          </label>
        )}
        {message}
      </div>
    );
  }

  let control;
  if (field.type === "boolean") {
    control = (
      <input id={id} type="checkbox" className="switch" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
    );
  } else if (field.type === "choice") {
    control = (
      <select id={id} value={String(value)} onChange={(e) => onChange(e.target.value)} aria-describedby={described}>
        {field.choices!.map((c) => (
          <option key={c} value={c}>
            {words(c)}
          </option>
        ))}
      </select>
    );
  } else {
    control = (
      <input
        id={id}
        type="number"
        inputMode="decimal"
        min={field.min}
        max={field.max}
        step={field.step}
        value={value === undefined || value === null ? "" : String(value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={described}
        onChange={(e) => onChange(e.target.value === "" ? "" : Number(e.target.value))}
      />
    );
  }
  const slider = field.type === "number" || (field.type === "integer" && field.name !== "seed");
  const min = field.min ?? 0;
  const max = field.max ?? 100;
  const num = Number(value) || 0;
  return (
    <div className={`field${error ? " invalid" : ""}`}>
      <div className="field-line">
        <label htmlFor={id}>{field.label}</label>
        {control}
      </div>
      {slider && (
        <input
          type="range"
          aria-label={`${field.label} slider`}
          min={min}
          max={max}
          step={field.step}
          value={num}
          style={{ "--at": `${Math.min(100, Math.max(0, (100 * (num - min)) / (max - min)))}%` } as React.CSSProperties}
          onChange={(e) => onChange(Number(e.target.value))}
        />
      )}
      {message}
    </div>
  );
}
