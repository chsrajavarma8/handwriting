import { vi } from "vitest";

type Handler = (req: { method: string; path: string; body: any }) => { status?: number; body?: any; headers?: Record<string, string> };

/** Replace fetch with a router of fake API responses. Returns the call log. */
export function fakeApi(routes: Record<string, Handler | object>) {
  const calls: { method: string; path: string; body: any }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = typeof input === "string" ? input : input.toString();
    const path = url.replace(/^https?:\/\/[^/]+/, "");
    const method = (init.method ?? "GET").toUpperCase();
    let body: any = init.body;
    if (typeof body === "string") {
      try {
        body = JSON.parse(body);
      } catch {
        /* keep string */
      }
    }
    calls.push({ method, path, body });
    const key = `${method} ${path.split("?")[0]}`;
    const route = routes[key] ?? routes[`${method} ${path}`];
    if (route === undefined) {
      return new Response(JSON.stringify({ error: { code: "not_found", message: `No fake for ${key}`, details: null } }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      });
    }
    const out = typeof route === "function" ? (route as Handler)({ method, path, body }) : { body: route };
    const status = out.status ?? 200;
    if (status === 204) return new Response(null, { status });
    if (out.body instanceof Blob) return new Response(out.body, { status, headers: out.headers });
    return new Response(JSON.stringify(out.body ?? {}), {
      status,
      headers: { "Content-Type": "application/json", ...(out.headers ?? {}) },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export const apiError = (status: number, code: string, message: string, details: unknown = null) => ({
  status,
  body: { error: { code, message, details } },
});

export const coverage = (per_char: Record<string, number> = {}) => ({
  characters: Object.keys(per_char).length,
  samples: Object.values(per_char).reduce((a, b) => a + b, 0),
  per_char,
  missing: "abcdefghijklmnopqrstuvwxyz".split("").filter((c) => !per_char[c]),
  missing_groups: {},
  single_sample: Object.keys(per_char).filter((c) => per_char[c] === 1),
  unlabeled: 0,
});

export const settingsInfo = {
  defaults: { size_mm: 2.7, line_spacing_mm: 8.5, paper: "ruled", ink: "blue", preset: "natural", missing: "gap", align: "left", page_numbers: false, seed: 1 },
  presets: { neat: { randomness: 0.55 }, natural: { randomness: 1.0 }, fast: { randomness: 1.6 } },
  fields: [
    { name: "size_mm", label: "Handwriting size (mm)", type: "number", min: 1.2, max: 8, step: 0.1 },
    { name: "line_spacing_mm", label: "Line spacing (mm)", type: "number", min: 4, max: 25, step: 0.5 },
    { name: "paper", label: "Paper", type: "choice", choices: ["plain", "ruled"] },
    { name: "ink", label: "Ink colour", type: "color", choices: ["blue", "black"] },
    { name: "align", label: "Alignment", type: "choice", choices: ["left", "justify"] },
    { name: "page_numbers", label: "Page numbers", type: "boolean" },
    { name: "missing", label: "Missing characters", type: "choice", choices: ["gap", "replace"] },
    { name: "randomness", label: "Natural variation", type: "number", min: 0, max: 2.5, step: 0.05 },
    { name: "preset", label: "Preset", type: "choice", choices: ["neat", "natural", "fast"] },
    { name: "seed", label: "Variation seed", type: "integer", min: 0, max: 2147483647, step: 1 },
  ],
};
