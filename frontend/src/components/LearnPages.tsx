import { useState } from "react";
import { api, followJob, type Job, type LearnResult } from "../api";
import { ConfirmDialog, ProgressBar, errorText } from "./common";

const PAGE_BREAK = "=== page ===";

/**
 * Learn character samples from pages of ordinary notes plus their transcript.
 * The letters of joined-up words are found by lining the transcript up with
 * the writing; only words that fit well are kept.
 */
export function LearnPages({ styleId, learned, onDone }: { styleId: number; learned: number; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [transcript, setTranscript] = useState("");
  const [folder, setFolder] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmForget, setConfirmForget] = useState(false);
  const busy = job !== null && (job.state === "queued" || job.state === "running");
  const isPdf = file?.name.toLowerCase().endsWith(".pdf") ?? false;

  async function run(start: () => Promise<Job>) {
    setError(null);
    try {
      const final = await followJob(await start(), setJob);
      if (final.state === "failed") setError(final.error?.message ?? "Learning failed.");
      if (final.state === "done") onDone();
    } catch (err) {
      setError(errorText(err));
    }
  }

  const result = job?.state === "done" ? (job.result as LearnResult) : null;

  return (
    <section className="panel" aria-labelledby="learn-h">
      <h3 id="learn-h">Learn from your written pages</h3>
      <p className="hint">
        Add a photo or scan of notes you wrote, and type exactly what the page says, line by line (keep your own
        spelling). The app finds each letter inside your words, even joined-up ones, and keeps only those that fit well.
        Type ~~ for a word you cannot read.
      </p>
      <form
        className="learn-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (file) void run(() => api.learnPage(styleId, file, transcript));
        }}
      >
        <label htmlFor="learn-file">Page picture or PDF</label>
        <input
          id="learn-file"
          type="file"
          accept="image/png,image/jpeg,image/webp,image/bmp,image/tiff,application/pdf,.pdf"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <label htmlFor="learn-text">What the page says</label>
        <textarea
          id="learn-text"
          rows={8}
          value={transcript}
          onChange={(e) => setTranscript(e.target.value)}
          placeholder={"Basic Networking Commands\nAim: To study and execute basic networking\ncommands in windows"}
          aria-describedby="learn-text-hint"
        />
        <p className="hint" id="learn-text-hint">
          {isPdf
            ? `This PDF can hold several pages: put a line ${PAGE_BREAK} between the text of each page.`
            : "One line of text for each written line."}
        </p>
        <div className="row">
          <button type="submit" disabled={!file || !transcript.trim() || busy}>
            Learn from this page
          </button>
          {busy && job && (
            <button type="button" onClick={() => void api.cancelJob(job.id).then(setJob)}>
              Cancel
            </button>
          )}
        </div>
      </form>

      <details className="folder-scan">
        <summary>Or learn from a folder of pages</summary>
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => api.learnFolder(styleId, folder));
          }}
        >
          <label htmlFor="learn-folder">Folder of pages</label>
          <input
            id="learn-folder"
            value={folder}
            onChange={(e) => setFolder(e.target.value)}
            placeholder={"C:\\Users\\you\\Documents\\notes"}
            style={{ flex: 1 }}
          />
          <button type="submit" disabled={!folder.trim() || busy}>
            Learn
          </button>
        </form>
        <p className="hint">
          Put the text of each page next to it in a .txt file with the same name, for example notes.jpg and notes.txt.
          For a PDF, separate its pages in the .txt file with a line {PAGE_BREAK}.
        </p>
      </details>

      {busy && job && (
        <ProgressBar done={job.progress.done} total={job.progress.total} label={job.progress.message || "Learning"} />
      )}
      {job?.state === "cancelled" && <p role="status">Learning was cancelled; nothing was changed.</p>}
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {result && (
        <div className="report" role="status">
          <p>{result.summary}</p>
          <ul className="learn-pages">
            {result.pages.map((p) => (
              <li key={p.key}>
                <strong>{p.name}</strong>: {p.kept} kept. <span className="hint">{p.message}</span>
                {p.picture && (
                  <details>
                    <summary>Show what was found</summary>
                    <img
                      src={p.picture}
                      alt={`${p.name} with a box around each character found: green kept, red skipped`}
                      loading="lazy"
                    />
                  </details>
                )}
              </li>
            ))}
          </ul>
          {result.skipped.length > 0 && (
            <ul className="hint">
              {result.skipped.map((s) => (
                <li key={s.file}>
                  Skipped {s.file}: {s.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {learned > 0 && (
        <p>
          <button type="button" className="link" onClick={() => setConfirmForget(true)}>
            Remove everything learned from pages ({learned} samples)
          </button>
        </p>
      )}
      {learned > 0 && (
        <ConfirmDialog
          open={confirmForget}
          title="Remove learned samples?"
          confirmLabel="Remove"
          danger
          onCancel={() => setConfirmForget(false)}
          onConfirm={() => {
            setConfirmForget(false);
            api
              .forgetLearned(styleId)
              .then(() => {
                setJob(null);
                onDone();
              })
              .catch((err) => setError(errorText(err)));
          }}
        >
          The {learned} samples learned from written pages will be removed. Your sample sheets stay.
        </ConfirmDialog>
      )}
    </section>
  );
}
