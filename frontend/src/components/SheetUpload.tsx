import { useEffect, useRef, useState } from "react";
import { api, followJob, type Job } from "../api";
import { ErrorBox, ProgressBar, errorText } from "./common";

const ACCEPT = "image/png,image/jpeg,image/webp,image/bmp,image/tiff";

/** Drag and drop (or choose) a picture of a handwriting sheet, then process it. */
export function SheetUpload({ styleId, onDone }: { styleId: number; onDone: (job: Job) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<unknown>(null);
  const busy = job !== null && (job.state === "queued" || job.state === "running");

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
    try {
      const started = await api.uploadSheet(styleId, file);
      const final = await followJob(started, setJob);
      if (final.state === "failed") setError(new Error(final.error?.message ?? "Processing failed."));
      if (final.state === "done") {
        onDone(final);
        setFile(null);
        setPreview(null);
      }
    } catch (e) {
      setError(e);
    }
  }

  return (
    <div className="upload">
      <div
        className={`dropzone${drag ? " drag" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          choose(e.dataTransfer.files?.[0]);
        }}
      >
        <p>Drag a photo or scan of your handwriting sheet here, or</p>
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
          <img src={preview} alt={`Preview of ${file.name}`} />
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
      {job && busy && <ProgressBar done={job.progress.done} total={job.progress.total} label={job.progress.message || "Working"} />}
      {job?.state === "done" && job.result && (
        <p className="report" role="status">
          {job.result.summary}
          {job.result.errors?.length > 0 && (
            <span className="report-errors"> {job.result.errors.map((e: { error: string }) => e.error).join(" ")}</span>
          )}
        </p>
      )}
      {error !== null && <ErrorBox error={errorText(error)} />}
    </div>
  );
}
