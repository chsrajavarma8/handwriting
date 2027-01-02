import { useEffect, useRef, useState } from "react";
import { api, followJob, type Job, type Settings } from "../api";
import { ErrorBox } from "./common";
import { InkProgress, LiveText, PageStack } from "./motion";

const fileSize = (bytes: number) =>
  bytes < 2 ** 20 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 2 ** 20).toFixed(1)} MB`;
const duration = (ms: number) =>
  ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`;

/** Make the PDF, show the pages piling up, then offer the download. */
export function ExportPanel({
  styleId,
  styleName,
  text,
  settings,
  ready,
}: {
  styleId: number | null;
  styleName?: string;
  text: string;
  settings: Settings | null;
  ready: boolean;
}) {
  const [filename, setFilename] = useState("handwritten-notes.pdf");
  const [job, setJob] = useState<Job | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [took, setTook] = useState<number | null>(null);
  const [madeWith, setMadeWith] = useState<string | undefined>();
  const [fetched, setFetched] = useState(0);
  const firstPage = useRef<{ at: number; done: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);

  const busy = starting || (job !== null && (job.state === "queued" || job.state === "running"));

  async function make() {
    if (!ready || styleId === null || !settings) return;
    setError(null);
    setJob(null);
    setFetched(0);
    setStarting(true);
    setMadeWith(styleName);
    firstPage.current = null;
    abort.current = new AbortController();
    const t0 = performance.now();
    try {
      const started = await api.render({ style_id: styleId, text, settings, filename });
      setStarting(false);
      const final = await followJob(
        started,
        (j) => {
          if (!firstPage.current && j.progress.done > 0) firstPage.current = { at: performance.now(), done: j.progress.done };
          setJob(j);
        },
        { signal: abort.current.signal, interval: 150 },
      );
      if (final.state === "done") setTook(performance.now() - t0);
      if (final.state === "failed") setError(new Error(final.error?.message ?? "The export failed."));
    } catch (e) {
      setError(e);
    } finally {
      setStarting(false);
    }
  }

  const done = job?.progress.done ?? 0;
  const total = job?.progress.total ?? null;
  const pct = total ? Math.round((100 * done) / total) : undefined;
  const message = job?.progress.message || "Getting the paper ready";
  // Time left, from the pace since the first finished page.
  const f = firstPage.current;
  let left: string | null = null;
  if (f && total && done > f.done && done < total) {
    const secs = ((performance.now() - f.at) / (done - f.done) / 1000) * (total - done);
    left = secs < 60 ? `About ${Math.max(1, Math.round(secs))} s left` : `About ${Math.round(secs / 60)} min left`;
  }

  return (
    <section className="panel export" aria-labelledby="export-h">
      <h3 id="export-h">Download PDF</h3>
      <div className="row">
        <label htmlFor="pdf-name">File name</label>
        <input id="pdf-name" className="grow" value={filename} onChange={(e) => setFilename(e.target.value)} />
        <button type="button" className="primary" onClick={() => void make()} disabled={!ready || busy}>
          Make PDF
        </button>
      </div>

      {busy && (
        <div className="making">
          <PageStack finished={done} state="writing" />
          <div className="making-info">
            <p className="making-text">
              <span className="sr-only" role="status">
                {message}
              </span>
              <LiveText text={message} />
            </p>
            <InkProgress pct={pct} label="Making the PDF" />
            <p className="making-meta">
              <span>{pct === undefined ? "" : `${pct}%`}</span>
              <span>{left}</span>
            </p>
            {job && (
              <button type="button" onClick={() => void api.cancelJob(job.id).then(setJob).catch(setError)}>
                Cancel
              </button>
            )}
          </div>
        </div>
      )}

      {job?.state === "done" && job.download && (
        <div className="making made">
          <PageStack finished={job.result.pages - 1} state="done" />
          <div className="making-info">
            <p className="making-text" role="status">
              Your PDF is ready
            </p>
            <dl className="made-details">
              <div>
                <dt>Pages</dt>
                <dd>{job.result.pages}</dd>
              </div>
              {job.result.bytes !== undefined && (
                <div>
                  <dt>Size</dt>
                  <dd>{fileSize(job.result.bytes)}</dd>
                </div>
              )}
              {took !== null && (
                <div>
                  <dt>Made in</dt>
                  <dd>{duration(took)}</dd>
                </div>
              )}
              {madeWith && (
                <div>
                  <dt>Handwriting</dt>
                  <dd>{madeWith}</dd>
                </div>
              )}
            </dl>
            <a
              className="button marker download"
              href={job.download}
              download={job.result.filename}
              onClick={() => setFetched((n) => n + 1)}
            >
              <svg key={fetched} className={fetched ? "dl-icon go" : "dl-icon"} viewBox="0 0 24 24" aria-hidden="true">
                <path className="dl-arrow" d="M12 3v11m-5-5 5 5 5-5" />
                <path d="M4 16v4h16v-4" />
              </svg>
              Download {job.result.filename}
            </a>
            {fetched > 0 && (
              <p className="hint" role="status">
                Download started. Look in your browser's downloads.
              </p>
            )}
          </div>
        </div>
      )}
      {job?.state === "cancelled" && <p role="status">The export was cancelled.</p>}
      {error !== null && <ErrorBox error={error} />}
    </section>
  );
}
