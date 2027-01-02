import { useEffect, useState, type ReactNode } from "react";
import { api, type Settings, type SettingsInfo } from "../api";
import { ErrorBox, Loading, errorText } from "./common";
import { ExportPanel } from "./ExportPanel";
import { SettingsForm, SettingsInUse } from "./SettingsForm";

/** Settings (under ``children``, the editor), page preview and PDF export. */
export function RenderPanel({
  styleId,
  styleName,
  text,
  settings,
  onSettings,
  children,
}: {
  styleId: number | null;
  styleName?: string;
  text: string;
  settings: Settings;
  onSettings: (s: Settings) => void;
  children?: ReactNode;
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

  return (
    <div className="write">
      <div className="write-left">
        {children}
        {infoError ? (
          <ErrorBox error={infoError} onRetry={loadInfo} />
        ) : !info ? (
          <Loading label="Loading settings…" />
        ) : (
          <section className="panel" aria-labelledby="settings-h">
            <h3 id="settings-h">Page settings</h3>
            <SettingsInUse info={info} settings={settings} onReset={() => onSettings(info.defaults)} />
            <SettingsForm info={info} settings={settings} onChange={onSettings} errors={errors} notes={notes} />
            {errors._ && <ErrorBox error={errors._} />}
          </section>
        )}
      </div>

      {info && (
        <div className="write-right">
          <ExportPanel styleId={styleId} styleName={styleName} text={text} settings={checked} ready={ready} />
          <section className="panel" aria-labelledby="preview-h">
            <div className="panel-head">
              <h3 id="preview-h">Preview</h3>
              {pages !== null && (
                <nav className="pager" aria-label="Preview pages">
                  <button type="button" onClick={() => void preview(page - 1)} disabled={page === 0 || previewing}>
                    Previous
                  </button>
                  <span>
                    Page {page + 1} of {pages}
                  </span>
                  <button type="button" onClick={() => void preview(page + 1)} disabled={page + 1 >= pages || previewing}>
                    Next
                  </button>
                </nav>
              )}
              <button type="button" className="primary" onClick={() => void preview(0)} disabled={!ready || previewing}>
                {previewing ? "Writing…" : img ? "Update preview" : "Preview first page"}
              </button>
            </div>
            {previewError !== null && <ErrorBox error={previewError} onRetry={() => void preview()} />}
            <div className={`page-frame${previewing ? " busy" : ""}`}>
              {img ? (
                <img key={img} className="page-preview" src={img} alt={`Preview of page ${page + 1}`} />
              ) : (
                <div className="page-blank">
                  {!previewing && (
                    <p>
                      {ready
                        ? "Preview the first page to see your handwriting here."
                        : styleId === null
                          ? "Choose a handwriting style first."
                          : !text.trim()
                            ? "Type some text to preview."
                            : Object.keys(errors).length > 0
                              ? "Fix the settings marked in red."
                              : "Checking settings…"}
                    </p>
                  )}
                </div>
              )}
              {previewing && (
                <div className="page-busy">
                  <Loading label="Writing the page…" />
                </div>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
