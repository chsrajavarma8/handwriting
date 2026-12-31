import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { apiError, coverage, fakeApi, settingsInfo } from "../test/fakeApi";
import { CoverageGrid } from "./CoverageGrid";
import { Editor } from "./Editor";
import { RenderPanel } from "./RenderPanel";
import { SheetUpload } from "./SheetUpload";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const style = { id: 1, name: "Mine", glyph_count: 12, folder: null, sheet_order: "", created: 0 };

function styleRoutes(extra: Record<string, any> = {}) {
  return {
    "GET /api/styles": [style],
    "GET /api/styles/1": { ...style, coverage: coverage({ a: 3, b: 1 }) },
    "GET /api/styles/1/sources": [],
    "GET /api/styles/1/samples": [],
    ...extra,
  };
}

describe("style manager", () => {
  it("shows an empty state when there are no styles", async () => {
    fakeApi({ "GET /api/styles": [] });
    render(<App />);
    expect(await screen.findByText("No handwriting styles yet")).toBeInTheDocument();
  });

  it("shows a loading state, then the styles", async () => {
    fakeApi(styleRoutes());
    render(<App />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading styles");
    expect(await screen.findByRole("heading", { name: "Mine" })).toBeInTheDocument();
  });

  it("shows an error state with retry", async () => {
    let fail = true;
    fakeApi({
      "GET /api/styles": () => (fail ? apiError(500, "internal", "Something went wrong.") : { body: [] }),
    });
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No handwriting styles yet")).toBeInTheDocument();
  });

  it("creates a style and shows the server's validation message", async () => {
    const calls = fakeApi({
      "GET /api/styles": [],
      "POST /api/styles": ({ body }) =>
        body.name === "CON" ? apiError(422, "invalid_name", '"CON" is reserved by Windows.') : { status: 201, body: style },
    });
    render(<App />);
    const input = await screen.findByLabelText("New style name");
    await userEvent.type(input, "CON{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("reserved by Windows");
    expect(input).toHaveAttribute("aria-invalid", "true");
    await userEvent.clear(input);
    await userEvent.type(input, "Mine{Enter}");
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2));
  });

  it("renames a style by keyboard", async () => {
    const calls = fakeApi({ ...styleRoutes(), "PATCH /api/styles/1": { ...style, name: "Neat" } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Rename" }));
    const box = screen.getByLabelText("New name for Mine");
    await userEvent.clear(box);
    await userEvent.type(box, "Neat{Enter}");
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.body.name === "Neat")).toBe(true));
  });

  it("asks before deleting, and cancel keeps the style", async () => {
    const calls = fakeApi({ ...styleRoutes(), "DELETE /api/styles/1": { status: 204 } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent('"Mine" and all 12 of its samples');
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete style" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/styles/1")).toBe(true));
  });

  it("shows samples and detected boxes for a sheet", async () => {
    fakeApi(
      styleRoutes({
        "GET /api/styles/1/sources": [{ id: 7, name: "sheet.png", path: "x", kind: "sheet", status: "ok", message: "" }],
        "GET /api/styles/1/samples": [{ id: 3, char: "a", suggestion: null, state: "ok", width: 9, height: 9, source_id: 7 }],
      }),
    );
    render(<App />);
    expect(await screen.findByAltText("Sample of a")).toHaveAttribute("src", "/api/samples/3/image");
    await userEvent.click(screen.getByRole("button", { name: "Show detected boxes" }));
    expect(screen.getByAltText(/box around each detected character/)).toHaveAttribute(
      "src",
      "/api/styles/1/sources/7/boxes",
    );
  });
});

describe("folder scan", () => {
  it("scans a folder and shows the report, or the server's error", async () => {
    const done = {
      id: "s1", kind: "scan", state: "done", progress: { done: 2, total: 2, message: "done" },
      result: { summary: "12 character samples added from 2 file(s)." }, error: null, download: null,
    };
    fakeApi(
      styleRoutes({
        "POST /api/styles/1/scan": ({ body }: any) =>
          body.folder === "C:\\nope"
            ? apiError(422, "folder_not_found", "The folder C:\\nope does not exist.")
            : { status: 202, body: done },
      }),
    );
    render(<App />);
    await userEvent.click(await screen.findByText("Or scan a folder of pictures"));
    const box = screen.getByLabelText("Folder");
    await userEvent.type(box, "C:\\nope{Enter}");
    expect(await screen.findByText(/does not exist/)).toBeInTheDocument();
    await userEvent.clear(box);
    await userEvent.type(box, "C:\\hw{Enter}");
    expect(await screen.findByText("12 character samples added from 2 file(s).")).toBeInTheDocument();
  });
});

describe("coverage grid", () => {
  it("marks characters with several, one or no samples", () => {
    render(<CoverageGrid coverage={coverage({ a: 3, b: 1 })} />);
    expect(screen.getByLabelText("a: 3 samples")).toHaveClass("ok");
    expect(screen.getByLabelText("b: 1 sample")).toHaveClass("single");
    expect(screen.getByLabelText("c: missing")).toHaveClass("missing");
    expect(screen.getByText(/2 characters, 4 samples/)).toBeInTheDocument();
  });
});

describe("sheet upload", () => {
  it("rejects a non-image and uploads a picture with progress", async () => {
    let polls = 0;
    const calls = fakeApi({
      "POST /api/styles/1/sheets": {
        id: "j1",
        kind: "sheet",
        state: "running",
        progress: { done: 0, total: 1, message: "Reading sheet.png" },
        result: null,
        error: null,
        download: null,
      },
      "GET /api/jobs/j1": () => {
        polls++;
        return {
          body: {
            id: "j1",
            kind: "sheet",
            state: "done",
            progress: { done: 1, total: 1, message: "Done" },
            result: { summary: "186 character samples added from 1 file(s).", errors: [] },
            error: null,
            download: null,
          },
        };
      },
    });
    const onDone = vi.fn();
    render(<SheetUpload styleId={1} onDone={onDone} />);
    const input = screen.getByTestId("sheet-file");
    await userEvent.upload(input, new File(["x"], "notes.txt", { type: "text/plain" }), { applyAccept: false });
    expect(screen.getByRole("alert")).toHaveTextContent("is not a picture");
    await userEvent.upload(input, new File(["png"], "sheet.png", { type: "image/png" }));
    expect(screen.getByAltText("Preview of sheet.png")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add this sheet" }));
    expect(await screen.findByText(/186 character samples added/)).toBeInTheDocument();
    expect(onDone).toHaveBeenCalled();
    expect(polls).toBeGreaterThan(0);
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toBeInstanceOf(FormData);
    expect((post.body as FormData).get("kind")).toBe("sheet");
  });
});

describe("editor", () => {
  it("lists characters the style lacks", async () => {
    fakeApi({ "POST /api/missing": { needed: ["a", "!"], missing: [{ char: "!", count: 2 }] } });
    render(<Editor styleId={1} text="a!!" onText={() => {}} missingMode="gap" />);
    const warn = await screen.findByText(/no handwriting sample/);
    expect(warn).toHaveTextContent("left as gaps");
    expect(screen.getByText("!")).toBeInTheDocument();
    expect(screen.getByText(/×2/)).toBeInTheDocument();
  });

  it("opens a .txt file", async () => {
    fakeApi({ "POST /api/missing": { needed: [], missing: [] } });
    const onText = vi.fn();
    render(<Editor styleId={1} text="" onText={onText} missingMode="gap" />);
    await userEvent.upload(screen.getByTestId("txt-file"), new File(["Hello from file"], "n.txt", { type: "text/plain" }));
    await waitFor(() => expect(onText).toHaveBeenCalledWith("Hello from file"));
  });
});

describe("render panel", () => {
  function routes(extra: Record<string, any> = {}) {
    return {
      "GET /api/settings": settingsInfo,
      "POST /api/settings/validate": ({ body }: any) => ({
        body: {
          valid: !(body.settings.size_mm > 8),
          settings: body.settings,
          errors: body.settings.size_mm > 8 ? { size_mm: "Use a value from 1.2 to 8.0." } : {},
          notes: {},
        },
      }),
      ...extra,
    };
  }

  function Harness(props: { text?: string; styleId?: number | null }) {
    const [s, setS] = useState({});
    return <RenderPanel styleId={props.styleId ?? 1} text={props.text ?? "hello"} settings={s} onSettings={setS} />;
  }

  it("shows a validation message beside the field and blocks export", async () => {
    fakeApi(routes());
    render(<Harness />);
    const size = await screen.findByLabelText("Handwriting size (mm)");
    await userEvent.clear(size);
    await userEvent.type(size, "12");
    expect(await screen.findByText("Use a value from 1.2 to 8.0.")).toBeInTheDocument();
    expect(size).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Make PDF" })).toBeDisabled();
  });

  it("applies a preset", async () => {
    const calls = fakeApi(routes());
    render(<Harness />);
    await userEvent.selectOptions(await screen.findByLabelText("Preset"), "fast");
    await waitFor(() =>
      expect(calls.some((c) => c.path === "/api/settings/validate" && c.body.settings.randomness === 1.6)).toBe(true),
    );
  });

  it("previews a page and exports a PDF with progress and cancel", async () => {
    let state = "running";
    const job = (s: string) => ({
      id: "r1",
      kind: "render",
      state: s,
      progress: { done: 1, total: 3, message: "Writing page 2 of 3" },
      result: s === "done" ? { pages: 3, filename: "notes.pdf" } : null,
      error: null,
      download: s === "done" ? "/api/jobs/r1/result" : null,
    });
    const calls = fakeApi(
      routes({
        "POST /api/preview": () => ({ body: new Blob(["png"], { type: "image/png" }), headers: { "X-Page-Count": "3" } }),
        "POST /api/render": job("running"),
        "GET /api/jobs/r1": () => ({ body: job(state) }),
        "POST /api/jobs/r1/cancel": () => {
          state = "cancelled";
          return { body: job("cancelled") };
        },
      }),
    );
    render(<Harness />);
    const btn = await screen.findByRole("button", { name: "Preview first page" });
    await waitFor(() => expect(btn).toBeEnabled());
    await userEvent.click(btn);
    expect(await screen.findByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getByAltText("Preview of page 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next →" }));
    expect(await screen.findByText("Page 2 of 3")).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/api/preview").map((c) => c.body.page)).toEqual([0, 1]);

    await userEvent.click(screen.getByRole("button", { name: "Make PDF" }));
    expect(await screen.findByText(/Writing page 2 of 3/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("The export was cancelled.")).toBeInTheDocument();

    state = "done";
    await userEvent.click(screen.getByRole("button", { name: "Make PDF" }));
    const link = await screen.findByRole("link", { name: "Download notes.pdf" });
    expect(link).toHaveAttribute("href", "/api/jobs/r1/result");
  });

  it("says what is needed before a preview is possible", async () => {
    fakeApi(routes());
    render(<Harness text="" />);
    expect(await screen.findByText("Type some text to preview.")).toBeInTheDocument();
  });
});

describe("quit", () => {
  it("asks, then tells the user the app has closed", async () => {
    const calls = fakeApi({ "GET /api/styles": [], "POST /api/quit": { ok: true } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Quit app" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Quit" }));
    expect(await screen.findByText("Handwriting Notes has closed")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/quit")).toBe(true);
  });
});
