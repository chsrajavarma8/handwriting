import { useCallback, useEffect, useState } from "react";
import { api, type Settings, type Style } from "./api";
import { ConfirmDialog, Empty } from "./components/common";
import { Editor } from "./components/Editor";
import { RenderPanel } from "./components/RenderPanel";
import { StyleManager } from "./components/StyleManager";

type Tab = "styles" | "write";

export default function App() {
  const [tab, setTab] = useState<Tab>("styles");
  const [styles, setStyles] = useState<Style[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [settings, setSettings] = useState<Settings>({});
  const [quitAsk, setQuitAsk] = useState(false);
  const [closed, setClosed] = useState(false);

  const reload = useCallback(async () => {
    setLoadError(null);
    try {
      const s = await api.styles();
      setStyles(s);
      setSelected((cur) => (cur !== null && s.some((x) => x.id === cur) ? cur : (s[0]?.id ?? null)));
    } catch (e) {
      setLoadError(e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  // Heartbeat: the packaged app closes itself some time after the last page is closed.
  useEffect(() => {
    if (closed) return;
    const t = setInterval(() => void fetch("/api/health").catch(() => {}), 60_000);
    return () => clearInterval(t);
  }, [closed]);

  async function quit() {
    setQuitAsk(false);
    try {
      await api.quit();
    } catch {
      /* the server may already be gone */
    }
    setClosed(true);
  }

  if (closed) {
    return (
      <div className="closed">
        <Empty title="Handwriting Notes has closed">
          <p>You can close this browser tab. Start the app again from the Start menu.</p>
        </Empty>
      </div>
    );
  }

  return (
    <div className="app">
      <header className="topbar">
        <h1>Handwriting Notes</h1>
        <nav className="tabs" role="tablist" aria-label="Sections">
          <button role="tab" type="button" aria-selected={tab === "styles"} onClick={() => setTab("styles")}>
            1. Handwriting
          </button>
          <button role="tab" type="button" aria-selected={tab === "write"} onClick={() => setTab("write")}>
            2. Write &amp; export
          </button>
        </nav>
        <button type="button" className="quit" onClick={() => setQuitAsk(true)}>
          Quit app
        </button>
      </header>

      {tab === "styles" ? (
        <StyleManager
          styles={styles}
          loading={loading}
          loadError={loadError}
          selected={selected}
          onSelect={setSelected}
          reload={reload}
        />
      ) : (
        <div className="write">
          <div className="write-left">
            <section className="panel style-pick">
              <label htmlFor="write-style">Handwriting style</label>
              {styles.length === 0 ? (
                <p className="hint">
                  No styles yet.{" "}
                  <button type="button" className="link" onClick={() => setTab("styles")}>
                    Create one first
                  </button>
                  .
                </p>
              ) : (
                <select
                  id="write-style"
                  value={selected ?? ""}
                  onChange={(e) => setSelected(Number(e.target.value))}
                >
                  {styles.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.glyph_count} samples)
                    </option>
                  ))}
                </select>
              )}
            </section>
            <Editor styleId={selected} text={text} onText={setText} missingMode={String(settings.missing ?? "gap")} />
          </div>
          <div className="write-right">
            <RenderPanel styleId={selected} text={text} settings={settings} onSettings={setSettings} />
          </div>
        </div>
      )}

      <ConfirmDialog
        open={quitAsk}
        title="Quit Handwriting Notes?"
        confirmLabel="Quit"
        onCancel={() => setQuitAsk(false)}
        onConfirm={() => void quit()}
      >
        <p>Running exports will stop. Your handwriting styles are saved.</p>
      </ConfirmDialog>
    </div>
  );
}
