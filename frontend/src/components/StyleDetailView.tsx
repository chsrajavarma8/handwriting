import { useCallback, useEffect, useState } from "react";
import { api, followJob, type Job, type Sample, type Source, type StyleDetail } from "../api";
import { CoverageGrid } from "./CoverageGrid";
import { ErrorBox, Loading, ProgressBar, charLabel, errorText } from "./common";
import { LearnPages } from "./LearnPages";
import { SheetUpload } from "./SheetUpload";

/** One style: coverage, sheets (with detected boxes), samples and labelling. */
export function StyleDetailView({
  styleId,
  onChanged,
  onWrite,
}: {
  styleId: number;
  onChanged: () => void;
  onWrite?: () => void;
}) {
  const [detail, setDetail] = useState<StyleDetail | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [unlabeled, setUnlabeled] = useState<Sample[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [boxesFor, setBoxesFor] = useState<number | null>(null);
  const [showAll, setShowAll] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [d, src, smp, unl] = await Promise.all([
        api.style(styleId),
        api.sources(styleId),
        api.samples(styleId),
        api.samples(styleId, "unlabeled"),
      ]);
      setDetail(d);
      setSources(src);
      setSamples(smp);
      setUnlabeled(unl);
    } catch (e) {
      setError(e);
    }
  }, [styleId]);

  useEffect(() => {
    setDetail(null);
    setBoxesFor(null);
    void load();
  }, [load]);

  if (error) return <ErrorBox error={error} onRetry={load} />;
  if (!detail) return <Loading label="Loading style…" />;

  const refresh = () => {
    void load();
    onChanged();
  };
  const latest = sources.length ? sources[sources.length - 1].id : null;
  const pageSources = new Set(sources.filter((s) => s.kind === "page").map((s) => s.id));
  const shown = showAll ? samples : samples.slice(0, 120);

  return (
    <div className="style-detail">
      <div className="detail-head">
        <h2>{detail.name}</h2>
        {onWrite && samples.length > 0 && (
          <button type="button" className="marker" onClick={onWrite}>
            Write with this handwriting
          </button>
        )}
      </div>

      <section className="panel" aria-labelledby="add-h">
        <h3 id="add-h">Add handwriting</h3>
        <SheetUpload
          styleId={styleId}
          onDone={() => {
            refresh();
            setBoxesFor(null);
          }}
        />
        <FolderScan styleId={styleId} onDone={refresh} />
      </section>

      <LearnPages
        styleId={styleId}
        learned={samples.filter((g) => g.source_id !== null && pageSources.has(g.source_id)).length}
        onDone={refresh}
      />

      <section className="panel" aria-labelledby="cov-h">
        <h3 id="cov-h">Character coverage</h3>
        <CoverageGrid coverage={detail.coverage} />
      </section>

      {unlabeled.length > 0 && (
        <section className="panel" aria-labelledby="lab-h">
          <h3 id="lab-h">Label these characters ({unlabeled.length})</h3>
          <p className="hint">
            These shapes did not match the expected order. Type the character each one shows, or remove it.
          </p>
          <LabelGrid items={unlabeled.slice(0, 60)} onChanged={refresh} />
        </section>
      )}

      <section className="panel" aria-labelledby="src-h">
        <h3 id="src-h">Sheets and pages</h3>
        {sources.length === 0 ? (
          <p className="hint">No sheets yet. Add a picture above.</p>
        ) : (
          <ul className="sources">
            {sources.map((s) => (
              <li key={s.id}>
                <span className={`badge ${s.status}`}>{s.status.replace("_", " ")}</span>
                {s.kind === "page" && <span className="badge page">page</span>} {s.name}
                {s.message && <span className="hint"> — {s.message}</span>}
                {s.kind === "sheet" && (
                  <button
                    type="button"
                    className="link"
                    aria-expanded={boxesFor === s.id}
                    onClick={() => setBoxesFor(boxesFor === s.id ? null : s.id)}
                  >
                    {boxesFor === s.id ? "Hide boxes" : "Show detected boxes"}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {boxesFor !== null && (
          <figure className="boxes">
            <img src={api.boxesImage(styleId, boxesFor)} alt="The sheet with a box around each detected character" />
            <figcaption>Each box is one detected character; the label shows which character it was read as.</figcaption>
          </figure>
        )}
        {boxesFor === null && latest !== null && sources.find((s) => s.id === latest)?.kind === "sheet" && (
          <p className="hint">Use "Show detected boxes" to check how a sheet was split.</p>
        )}
      </section>

      <section className="panel" aria-labelledby="smp-h">
        <h3 id="smp-h">Samples ({samples.length})</h3>
        {samples.length === 0 ? (
          <p className="hint">No samples yet.</p>
        ) : (
          <>
            <ul className="samples">
              {shown.map((g) => (
                <li key={g.id}>
                  <img src={api.sampleImage(g.id)} alt={`Sample of ${charLabel(g.char ?? "?")}`} loading="lazy" />
                  <span>{g.char}</span>
                  <button
                    type="button"
                    className="icon"
                    aria-label={`Remove this sample of ${charLabel(g.char ?? "?")}`}
                    onClick={async () => {
                      await api.deleteSample(g.id).catch(setError);
                      refresh();
                    }}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
            {samples.length > shown.length && (
              <button type="button" onClick={() => setShowAll(true)}>
                Show all {samples.length} samples
              </button>
            )}
          </>
        )}
      </section>
    </div>
  );
}

function LabelGrid({ items, onChanged }: { items: Sample[]; onChanged: () => void }) {
  const [values, setValues] = useState<Record<number, string>>({});
  const [error, setError] = useState<unknown>(null);
  async function save(id: number) {
    const v = values[id];
    if (!v) return;
    try {
      await api.labelSample(id, v);
      onChanged();
    } catch (e) {
      setError(e);
    }
  }
  return (
    <>
      {error !== null && <ErrorBox error={error} />}
      <ul className="samples labels">
        {items.map((g) => (
          <li key={g.id}>
            <img src={api.sampleImage(g.id)} alt="Unlabelled shape" loading="lazy" />
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void save(g.id);
              }}
            >
              <input
                aria-label="Character shown"
                maxLength={1}
                size={2}
                placeholder={g.suggestion ?? "?"}
                value={values[g.id] ?? ""}
                onChange={(e) => setValues({ ...values, [g.id]: e.target.value })}
              />
              <button type="submit" disabled={!values[g.id]}>
                Save
              </button>
              <button
                type="button"
                className="icon"
                aria-label="Remove this shape"
                onClick={async () => {
                  await api.deleteSample(g.id).catch(setError);
                  onChanged();
                }}
              >
                ×
              </button>
            </form>
          </li>
        ))}
      </ul>
    </>
  );
}

/** Import every picture in a folder (sheets, or single characters named like comma.png). */
function FolderScan({ styleId, onDone }: { styleId: number; onDone: () => void }) {
  const [folder, setFolder] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busy = job !== null && (job.state === "queued" || job.state === "running");
  async function scan(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const final = await followJob(await api.scanFolder(styleId, folder), setJob);
      if (final.state === "failed") setError(final.error?.message ?? "The scan failed.");
      if (final.state === "done") onDone();
    } catch (err) {
      setError(errorText(err));
    }
  }
  return (
    <details className="folder-scan">
      <summary>Or scan a folder of pictures</summary>
      <form onSubmit={scan} className="row">
        <label htmlFor="scan-folder">Folder</label>
        <input
          id="scan-folder"
          value={folder}
          onChange={(e) => setFolder(e.target.value)}
          placeholder={"C:\\Users\\you\\Pictures\\handwriting"}
          aria-invalid={error ? true : undefined}
          style={{ flex: 1 }}
        />
        <button type="submit" disabled={!folder.trim() || busy}>
          Scan
        </button>
        {busy && job && (
          <button type="button" onClick={() => void api.cancelJob(job.id).then(setJob)}>
            Cancel
          </button>
        )}
      </form>
      <p className="hint">
        Copy the folder path from File Explorer's address bar. Single characters can be named like upper_A.png,
        lower_a.png, comma.png or question_mark.png.
      </p>
      {busy && job && <ProgressBar done={job.progress.done} total={job.progress.total} label={job.progress.message || "Scanning"} />}
      {job?.state === "done" && <p className="report" role="status">{job.result.summary}</p>}
      {job?.state === "cancelled" && <p role="status">The scan was cancelled.</p>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </details>
  );
}
