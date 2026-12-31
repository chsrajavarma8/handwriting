import { useEffect, useRef, useState } from "react";
import { api, followJob, type Job, type SettingField, type Settings, type SettingsInfo } from "../api";
import { ErrorBox, Loading, ProgressBar, errorText } from "./common";

const BASIC = ["paper", "ink", "size_mm", "line_spacing_mm", "align", "page_numbers", "missing"];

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
  const [more, setMore] = useState(false);
  const fields = info.fields.filter((f) => f.name !== "preset" && (more || BASIC.includes(f.name)));
  return (
    <div className="settings">
      <label className="field">
        <span>Preset</span>
        <select
          value={String(settings.preset ?? "natural")}
          onChange={(e) => onChange({ ...settings, ...info.presets[e.target.value], preset: e.target.value })}
        >
          {Object.keys(info.presets).map((p) => (
            <option key={p} value={p}>
              {p[0].toUpperCase() + p.slice(1)}
            </option>
          ))}
        </select>
      </label>
      {fields.map((f) => (
        <Field key={f.name} field={f} value={settings[f.name]} error={errors[f.name]} note={notes[f.name]} onChange={(v) => onChange({ ...settings, [f.name]: v })} />
      ))}
      <button type="button" className="link" aria-expanded={more} onClick={() => setMore(!more)}>
        {more ? "Fewer settings" : "More settings"}
      </button>
    </div>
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
  let control;
  if (field.type === "boolean") {
    control = <input id={id} type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />;
  } else if (field.type === "choice") {
    control = (
      <select id={id} value={String(value)} onChange={(e) => onChange(e.target.value)} aria-describedby={described}>
        {field.choices!.map((c) => (
          <option key={c} value={c}>
            {c.replace("_", " ")}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "color") {
    const isHex = typeof value === "string" && value.startsWith("#");
    control = (
      <span className="row">
        <select
          id={id}
          value={isHex ? "custom" : String(value)}
          onChange={(e) => onChange(e.target.value === "custom" ? "#1a2b80" : e.target.value)}
        >
          {field.choices!.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
          <option value="custom">custom…</option>
        </select>
        {isHex && <input type="color" aria-label="Custom ink colour" value={String(value)} onChange={(e) => onChange(e.target.value)} />}
      </span>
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
  return (
    <div className={`field${error ? " invalid" : ""}`}>
      <label htmlFor={id}>{field.label}</label>
      {control}
      {error && (
        <span id={`${id}-err`} className="field-error">
          {error}
        </span>
      )}
      {!error && note && (
        <span id={`${id}-note`} className="field-note">
          {note}
        </span>
      )}
    </div>
  );
}

/** Settings, page preview and PDF export. */
export function RenderPanel({
  styleId,
  text,
  settings,
  onSettings,
}: {
  styleId: number | null;
  text: string;
  settings: Settings;
  onSettings: (s: Settings) => void;
}) {
  const [info, setInfo] = useState<SettingsInfo | null>(null);
  const [infoError, setInfoError] = useState<unknown>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [checked, setChecked] = useState<Settings | null>(null);
  const [page, setPage] = useState(0);
  const [pages, setPages] = useState<number | null>(null);
  const [img, setImg] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [filename, setFilename] = useState("handwritten-notes.pdf");
  const [job, setJob] = useState<Job | null>(null);
  const [exportError, setExportError] = useState<unknown>(null);
  const abort = useRef<AbortController | null>(null);

  const loadInfo = async () => {
    setInfoError(null);
    try {
      const i = await api.settings();
      setInfo(i);
      if (Object.keys(settings).length === 0) onSettings(i.defaults);
    } catch (e) {
      setInfoError(e);
    }
  };
  useEffect(() => {
    void loadInfo();
    return () => abort.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Validate settings on the server (RenderSettings.validate) as they change.
  useEffect(() => {
    if (!info || Object.keys(settings).length === 0) return;
    let live = true;
    const t = setTimeout(async () => {
      try {
        const editable = Object.fromEntries(
          Object.entries(settings).filter(([k]) => info.fields.some((f) => f.name === k)),
        );
        const r = await api.validateSettings(editable);
        if (!live) return;
        setErrors(r.errors);
        setNotes(r.notes);
        setChecked(r.valid ? editable : null);
      } catch (e) {
        if (live) setErrors({ _: errorText(e) });
      }
    }, 300);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [settings, info]);

  useEffect(() => () => {
    if (img) URL.revokeObjectURL(img);
  }, [img]);

  const valid = checked !== null && Object.keys(errors).length === 0;
  const ready = styleId !== null && text.trim().length > 0 && valid;
  const exporting = job !== null && (job.state === "queued" || job.state === "running");

  async function preview(p = page) {
    if (!ready || styleId === null || !checked) return;
    setPreviewing(true);
    setPreviewError(null);
    try {
      const r = await api.preview({ style_id: styleId, text, settings: checked, page: p, width: 1240 });
      setImg(r.url);
      setPages(r.pages);
      setPage(p);
    } catch (e) {
      setPreviewError(e);
    } finally {
      setPreviewing(false);
    }
  }

  async function exportPdf() {
    if (!ready || styleId === null || !checked) return;
    setExportError(null);
    abort.current = new AbortController();
    try {
      const started = await api.render({ style_id: styleId, text, settings: checked, filename });
      const final = await followJob(started, setJob, { signal: abort.current.signal });
      if (final.state === "failed") setExportError(new Error(final.error?.message ?? "The export failed."));
    } catch (e) {
      setExportError(e);
    }
  }

  if (infoError) return <ErrorBox error={infoError} onRetry={loadInfo} />;
  if (!info) return <Loading label="Loading settings…" />;

  return (
    <div className="render">
      <section className="panel" aria-labelledby="settings-h">
        <h3 id="settings-h">Page settings</h3>
        <SettingsForm info={info} settings={settings} onChange={onSettings} errors={errors} notes={notes} />
        {errors._ && <ErrorBox error={errors._} />}
      </section>

      <section className="panel" aria-labelledby="preview-h">
        <div className="panel-head">
          <h3 id="preview-h">Preview</h3>
          <button type="button" className="primary" onClick={() => void preview(0)} disabled={!ready || previewing}>
            {previewing ? "Writing…" : img ? "Update preview" : "Preview first page"}
          </button>
        </div>
        {!ready && (
          <p className="hint">
            {styleId === null
              ? "Choose a handwriting style first."
              : !text.trim()
                ? "Type some text to preview."
                : "Fix the settings marked in red."}
          </p>
        )}
        {pages !== null && (
          <nav className="pager" aria-label="Preview pages">
            <button type="button" onClick={() => void preview(page - 1)} disabled={page === 0 || previewing}>
              ← Previous
            </button>
            <span>
              Page {page + 1} of {pages}
            </span>
            <button type="button" onClick={() => void preview(page + 1)} disabled={page + 1 >= pages || previewing}>
              Next →
            </button>
          </nav>
        )}
        {previewError !== null && <ErrorBox error={previewError} onRetry={() => void preview()} />}
        {previewing && !img && <Loading label="Writing the page…" />}
        {img ? (
          <img className={`page-preview${previewing ? " stale" : ""}`} src={img} alt={`Preview of page ${page + 1}`} />
        ) : (
          !previewing && ready && <p className="hint">Press "Preview first page" to see your handwriting.</p>
        )}
      </section>

      <section className="panel" aria-labelledby="export-h">
        <h3 id="export-h">Download PDF</h3>
        <div className="row">
          <label htmlFor="pdf-name">File name</label>
          <input id="pdf-name" value={filename} onChange={(e) => setFilename(e.target.value)} />
          <button type="button" className="primary" onClick={() => void exportPdf()} disabled={!ready || exporting}>
            Make PDF
          </button>
        </div>
        {job && exporting && (
          <>
            <ProgressBar done={job.progress.done} total={job.progress.total} label={job.progress.message || "Starting"} />
            <button type="button" onClick={() => void api.cancelJob(job.id).then(setJob).catch(setExportError)}>
              Cancel
            </button>
          </>
        )}
        {job?.state === "done" && job.download && (
          <p role="status">
            Your PDF is ready ({job.result.pages} page{job.result.pages === 1 ? "" : "s"}).{" "}
            <a className="button primary" href={job.download} download={job.result.filename}>
              Download {job.result.filename}
            </a>
          </p>
        )}
        {job?.state === "cancelled" && <p role="status">The export was cancelled.</p>}
        {exportError !== null && <ErrorBox error={exportError} />}
      </section>
    </div>
  );
}
