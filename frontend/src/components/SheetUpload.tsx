import { useEffect, useRef, useState } from "react";
import { api, followJob, type Job } from "../api";
import { ErrorBox, ProgressBar, errorText } from "./common";
import { Tick } from "./motion";

const ACCEPT = "image/png,image/jpeg,image/webp,image/bmp,image/tiff";

/** Drag and drop (or choose) a picture of a handwriting sheet, then process it. */
export function SheetUpload({ styleId, onDone }: { styleId: number; onDone: (job: Job) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const busy = sending || (job !== null && (job.state === "queued" || job.state === "running"));

  useEffect(() => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function choose(f: File | undefined | null) {
    setError(null);
    setJob(null);
    if (!f) return;
    if (!f.type.startsWith("image/") && !/\.(png|jpe?g|webp|bmp|tiff?)$/i.test(f.name)) {
      setError(new Error(`"${f.name}" is not a picture. Choose a PNG or JPG image.`));
      return;
    }
    setFile(f);
  }

  async function upload() {
    if (!file) return;
    setError(null);
    setJob(null);
    setSending(true);
    try {
      const started = await api.uploadSheet(styleId, file);
      setSending(false);
      const final = await followJob(started, setJob);
      if (final.state === "failed") setError(new Error(final.error?.message ?? "Processing failed."));
      if (final.state === "done") {
        onDone(final);
        setFile(null);
        setPreview(null);
      }
    } catch (e) {
      setError(e);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="upload">
      <div
        className={`dropzone${drag ? " drag" : ""}`}
        aria-busy={busy}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          if (!busy) choose(e.dataTransfer.files?.[0]);
        }}
      >
        <svg className="drop-art" viewBox="0 0 96 76" aria-hidden="true">
          <g className="drop-sheet">
            <rect x="28" y="4" width="40" height="50" rx="1.5" />
            <path d="M34 16h28M34 25h28M34 34h28M34 43h16" />
          </g>
          <path className="drop-tray" d="M12 46v22h72V46H66l-5 9H35l-5-9z" />
        </svg>
        <p className="drop-title">{drag ? "Drop it to add this picture" : "Drag a photo or scan of your handwriting sheet here"}</p>
        <button type="button" onClick={() => input.current?.click()} disabled={busy}>
          Choose a picture…
        </button>
        <input
          ref={input}
          type="file"
          accept={ACCEPT}
          hidden
          data-testid="sheet-file"
          onChange={(e) => {
            choose(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <p className="hint">
          Write each character 3–5 times in a row, in this order: a–z, A–Z, 1–0. Leave a wider gap between different
          characters. Use dark ink on plain white paper, and take the photo straight on in good light.
        </p>
      </div>
      {file && preview && (
        <figure className="sheet-preview">
          <div className={`scan${busy ? " scanning" : ""}`}>
            <img src={preview} alt={`Preview of ${file.name}`} />
          </div>
          <figcaption>
            {file.name} ({Math.round(file.size / 1024)} KB)
          </figcaption>
        </figure>
      )}
      {file && (
        <button type="button" className="primary" onClick={upload} disabled={busy}>
          {busy ? "Processing…" : "Add this sheet"}
        </button>
      )}
      {busy && (
        <ProgressBar
          done={job?.progress.done ?? 0}
          total={job?.progress.done ? job.progress.total : null}
          label={job ? job.progress.message || "Finding the letters" : "Adding the picture"}
        />
      )}
      {job?.state === "done" && job.result && (
        <p className="report pop" role="status">
          <Tick />
          <span>{job.result.summary}</span>
          {job.result.errors?.length > 0 && (
            <span className="report-errors"> {job.result.errors.map((e: { error: string }) => e.error).join(" ")}</span>
          )}
        </p>
      )}
      {error !== null && <ErrorBox error={errorText(error)} />}
    </div>
  );
}
