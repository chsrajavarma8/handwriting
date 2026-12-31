// Typed client for the local API. Every error from the server has the shape
// {"error": {"code", "message", "details"}}; it is thrown as ApiError.

export interface Style {
  id: number;
  name: string;
  glyph_count: number;
  folder: string | null;
  sheet_order: string;
  created: number;
}

export interface Coverage {
  characters: number;
  samples: number;
  per_char: Record<string, number>;
  missing: string[];
  missing_groups: Record<string, string[]>;
  single_sample: string[];
  unlabeled: number;
}

export interface StyleDetail extends Style {
  coverage: Coverage;
}

export interface Sample {
  id: number;
  char: string | null;
  suggestion: string | null;
  state: string;
  width: number;
  height: number;
  source_id: number | null;
}

export interface Source {
  id: number;
  name: string;
  path: string;
  kind: string;
  status: string;
  message: string;
}

export interface LearnPageReport {
  key: string;
  name: string;
  lines_found: number;
  lines_matched: number;
  words_total: number;
  words_accepted: number;
  kept: number;
  message: string;
  per_char: Record<string, number>;
  picture: string | null;
}

export interface LearnResult {
  style_id: number;
  pages: LearnPageReport[];
  candidates: number;
  kept: number;
  dropped: number;
  skipped: { file: string; reason: string }[];
  cancelled: boolean;
  per_char: Record<string, number>;
  summary: string;
  coverage: { characters: number; samples: number; missing: string[]; unlabeled: number };
}

export type JobState = "queued" | "running" | "done" | "failed" | "cancelled";

export interface Job {
  id: string;
  kind: string;
  state: JobState;
  progress: { done: number; total: number | null; message: string };
  result: any;
  error: { code: string; message: string; details: unknown } | null;
  download: string | null;
}

export interface SettingField {
  name: string;
  label: string;
  type: "number" | "integer" | "choice" | "boolean" | "color";
  min?: number;
  max?: number;
  step?: number;
  choices?: string[];
}

export type Settings = Record<string, unknown>;

export interface SettingsInfo {
  defaults: Settings;
  presets: Record<string, Settings>;
  fields: SettingField[];
}

export interface SettingsCheck {
  valid: boolean;
  settings: Settings;
  errors: Record<string, string>;
  notes: Record<string, string>;
}

export interface MissingReport {
  needed: string[];
  missing: { char: string; count: number }[];
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: unknown = null,
  ) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError(0, "offline", "The app is not responding. Is it still running?");
  }
  if (!res.ok) {
    let code = "http_error";
    let message = `The request failed (${res.status}).`;
    let details: unknown = null;
    try {
      const body = await res.json();
      if (body && body.error) {
        code = body.error.code;
        message = body.error.message;
        details = body.error.details;
      }
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, code, message, details);
  }
  return res;
}

async function json<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await request(path, init);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function send(method: string, body?: unknown): RequestInit {
  return body === undefined
    ? { method }
    : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export interface DocumentRequest {
  style_id: number;
  text: string;
  settings: Settings;
}

export const api = {
  styles: () => json<Style[]>("/api/styles"),
  style: (id: number) => json<StyleDetail>(`/api/styles/${id}`),
  createStyle: (name: string) => json<Style>("/api/styles", send("POST", { name })),
  renameStyle: (id: number, name: string) => json<Style>(`/api/styles/${id}`, send("PATCH", { name })),
  deleteStyle: (id: number) => json<void>(`/api/styles/${id}`, send("DELETE")),
  samples: (id: number, state = "ok") => json<Sample[]>(`/api/styles/${id}/samples?state=${state}`),
  sampleImage: (id: number) => `/api/samples/${id}/image`,
  labelSample: (id: number, char: string) => json<Sample>(`/api/samples/${id}/label`, send("POST", { char })),
  deleteSample: (id: number) => json<void>(`/api/samples/${id}`, send("DELETE")),
  sources: (id: number) => json<Source[]>(`/api/styles/${id}/sources`),
  boxesImage: (styleId: number, sourceId: number) => `/api/styles/${styleId}/sources/${sourceId}/boxes`,
  uploadSheet: (id: number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "sheet");
    return json<Job>(`/api/styles/${id}/sheets`, { method: "POST", body: form });
  },
  scanFolder: (id: number, folder: string) => json<Job>(`/api/styles/${id}/scan`, send("POST", { folder })),
  learnPage: (id: number, file: File, transcript: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("transcript", transcript);
    return json<Job>(`/api/styles/${id}/learn`, { method: "POST", body: form });
  },
  learnFolder: (id: number, folder: string) => json<Job>(`/api/styles/${id}/learn-folder`, send("POST", { folder })),
  forgetLearned: (id: number) => json<{ removed: number }>(`/api/styles/${id}/learned`, send("DELETE")),
  job: (id: string) => json<Job>(`/api/jobs/${id}`),
  cancelJob: (id: string) => json<Job>(`/api/jobs/${id}/cancel`, send("POST")),
  missing: (doc: Omit<DocumentRequest, "settings">) => json<MissingReport>("/api/missing", send("POST", doc)),
  plan: (doc: DocumentRequest) => json<{ pages: number; missing: Record<string, number> }>("/api/plan", send("POST", doc)),
  preview: async (doc: DocumentRequest & { page: number; width?: number }) => {
    const res = await request("/api/preview", send("POST", doc));
    const blob = await res.blob();
    return { url: URL.createObjectURL(blob), pages: Number(res.headers.get("X-Page-Count") || "1") };
  },
  render: (doc: DocumentRequest & { filename: string }) => json<Job>("/api/render", send("POST", doc)),
  settings: () => json<SettingsInfo>("/api/settings"),
  validateSettings: (settings: Settings) => json<SettingsCheck>("/api/settings/validate", send("POST", { settings })),
  quit: () => json<{ ok: boolean }>("/api/quit", send("POST")),
};

/** Poll a job until it finishes. Calls onUpdate on every change. */
export async function followJob(
  job: Job,
  onUpdate: (j: Job) => void,
  { interval = 400, signal }: { interval?: number; signal?: AbortSignal } = {},
): Promise<Job> {
  let current = job;
  onUpdate(current);
  while (current.state === "queued" || current.state === "running") {
    await new Promise((r) => setTimeout(r, interval));
    if (signal?.aborted) return current;
    current = await api.job(current.id);
    onUpdate(current);
  }
  return current;
}
