import { useCallback, useEffect, useState } from "react";
import { api, type Settings, type Style } from "./api";
import { ConfirmDialog, Empty } from "./components/common";
import { Editor } from "./components/Editor";
import { Home } from "./components/Home";
import { RenderPanel } from "./components/RenderPanel";
import { StyleManager } from "./components/StyleManager";

type Page = "home" | "handwriting" | "write";

const PAGES: [Page, string][] = [
  ["home", "Home"],
  ["handwriting", "Handwriting"],
  ["write", "Write & export"],
];
const currentPage = (): Page => PAGES.find(([p]) => window.location.hash === `#/${p}`)?.[0] ?? "home";

export default function App() {
  // The page lives in the address (#/handwriting), so Back and bookmarks work.
  const [page, setPage] = useState<Page>(currentPage);
  const [styles, setStyles] = useState<Style[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [settings, setSettings] = useState<Settings>({});
  const [quitAsk, setQuitAsk] = useState(false);
  const [closed, setClosed] = useState(false);

  useEffect(() => {
    const onHash = () => {
      setPage(currentPage());
      window.scrollTo?.(0, 0);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const go = (p: Page) => {
    window.location.hash = `/${p}`;
  };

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
          <p>You can close this window. Open Handwriting Notes again whenever you need it.</p>
        </Empty>
      </div>
    );
  }

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/home">
          <svg viewBox="0 0 64 64" aria-hidden="true">
            <rect width="64" height="64" rx="12" />
            <path d="M14 44c6-14 10-22 14-22s-2 18 4 18 8-16 12-16 2 10 6 10" />
          </svg>
          Handwriting Notes
        </a>
        <nav aria-label="Pages">
          {PAGES.map(([p, label]) => (
            <a key={p} href={`#/${p}`} aria-current={page === p ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        <button type="button" className="quit" onClick={() => setQuitAsk(true)}>
          Quit app
        </button>
      </header>

      <div className="page" key={page}>
        {page === "home" && (
          <Home styles={styles} selected={selected} onChoose={() => go("handwriting")} onWrite={() => go("write")} />
        )}
        {page === "handwriting" && (
          <StyleManager
            styles={styles}
            loading={loading}
            loadError={loadError}
            selected={selected}
            onSelect={setSelected}
            reload={reload}
            onWrite={() => go("write")}
          />
        )}
        {page === "write" && (
          <RenderPanel
            styleId={selected}
            styleName={styles.find((s) => s.id === selected)?.name}
            text={text}
            settings={settings}
            onSettings={setSettings}
          >
            <h1>Write and export</h1>
            <section className="panel style-pick">
              <label htmlFor="write-style">Handwriting style</label>
              {styles.length === 0 ? (
                <p className="hint">
                  No styles yet.{" "}
                  <button type="button" className="link" onClick={() => go("handwriting")}>
                    Create one first
                  </button>
                </p>
              ) : (
                <select id="write-style" value={selected ?? ""} onChange={(e) => setSelected(Number(e.target.value))}>
                  {styles.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.glyph_count} samples)
                    </option>
                  ))}
                </select>
              )}
            </section>
            <Editor styleId={selected} text={text} onText={setText} missingMode={String(settings.missing ?? "gap")} />
          </RenderPanel>
        )}
      </div>

      <footer className="site-footer">
        <span>Handwriting Notes, made by Chekuri Satyanarayana raja Varma</span>
        <a href="https://www.rajavarma.site" target="_blank" rel="noreferrer">
          rajavarma.site
        </a>
      </footer>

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
