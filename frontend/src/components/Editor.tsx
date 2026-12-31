import { useEffect, useRef, useState } from "react";
import { api, type MissingReport } from "../api";
import { charLabel, errorText } from "./common";

/** Type, paste or open a .txt file. Shows which characters the style lacks. */
export function Editor({
  styleId,
  text,
  onText,
  missingMode,
}: {
  styleId: number | null;
  text: string;
  onText: (t: string) => void;
  missingMode: string;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [report, setReport] = useState<MissingReport | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (styleId === null || !text.trim()) {
      setReport(null);
      return;
    }
    let live = true;
    setChecking(true);
    const t = setTimeout(async () => {
      try {
        const r = await api.missing({ style_id: styleId, text });
        if (live) {
          setReport(r);
          setError(null);
        }
      } catch (e) {
        if (live) setError(errorText(e));
      } finally {
        if (live) setChecking(false);
      }
    }, 400);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [styleId, text]);

  async function open(f: File | undefined) {
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) {
      setError("That file is larger than 5 MB. Open a smaller text file.");
      return;
    }
    try {
      onText(await f.text());
      setError(null);
    } catch {
      setError(`Could not read "${f.name}".`);
    }
  }

  return (
    <section className="editor panel" aria-labelledby="editor-h">
      <div className="panel-head">
        <h3 id="editor-h">Your text</h3>
        <button type="button" onClick={() => fileInput.current?.click()}>
          Open .txt file…
        </button>
        <input
          ref={fileInput}
          type="file"
          accept=".txt,.md,text/plain"
          hidden
          data-testid="txt-file"
          onChange={(e) => {
            void open(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </div>
      <label htmlFor="doc-text" className="sr-only">
        Text to write
      </label>
      <textarea
        id="doc-text"
        value={text}
        onChange={(e) => onText(e.target.value)}
        placeholder={"# Heading\n\nType or paste your notes here.\n- bullet points\n1. numbered lists"}
        spellCheck
      />
      <p className="hint">
        Start a line with # for a heading, ## for a sub-heading, - for a bullet or 1. for a numbered list.
      </p>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <div className="missing" aria-live="polite">
        {styleId === null ? (
          <p className="hint">Choose a handwriting style to check your text.</p>
        ) : !text.trim() ? null : checking && !report ? (
          <p className="hint">Checking characters…</p>
        ) : report && report.missing.length === 0 ? (
          <p className="ok-text">Every character in your text has a handwriting sample.</p>
        ) : report ? (
          <div className="warning" role="status">
            <p>
              {report.missing.length} character{report.missing.length === 1 ? "" : "s"} in your text{" "}
              {report.missing.length === 1 ? "has" : "have"} no handwriting sample
              {missingMode === "replace" ? " and will be replaced where possible:" : " and will be left as gaps:"}
            </p>
            <ul className="missing-list">
              {report.missing.map((m) => (
                <li key={m.char}>
                  <kbd>{m.char}</kbd> {charLabel(m.char) !== m.char ? charLabel(m.char) : ""} ×{m.count}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </section>
  );
}
