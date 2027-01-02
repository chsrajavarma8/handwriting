# Progress

Work log for turning the backend into a finished local Windows app.

## Stage 1: Secure and commit the backend: done

- The backend was already committed as `ec05f21` ("Backend: handwriting library and rendering engine").
  The brief's message was "Backend engine and library", but I did not rewrite the existing commit.
- `.gitignore` now matches images in any letter case (`*.[pP][nN][gG]` and so on), plus `out/`, `library.db`,
  `*.pdf`, `build/` and `dist/` at any level. The only exceptions are generated assets under `docs/images`,
  `frontend/public`, `frontend/src/assets` and `installer`.
- `git ls-files` shows no images. `git log --all --name-only` shows no images in history.

## Stage 2: PDF export (`engine/export.py`): done

- `export_pdf(pages, path, total=, progress=, cancelled=)` takes an iterator, so only one decoded page is in memory
  at a time. It writes `.<name>.<id>.part` next to the target and uses `os.replace` only on success. Errors are
  `ExportError` with the codes `empty_document`, `unreadable_image`, `unwritable_path` and `cancelled`.
  `iter_pages(plan, gs, s)` renders lazily.
- Pages are A4 (595.28 x 841.89 pt). An image of a different aspect ratio is fitted and centred on white, not
  stretched. A 2480 x 3508 px page is embedded at 300 DPI.
- Each page goes in as JPEG (quality 85, 4:2:0, about 0.85 MB per page), passed to ReportLab **by file path**.
  Passed as an `ImageReader`, ReportLab decodes the whole page to compute a digest and keeps it: I measured
  659 MB peak for 30 pages that way, against 64 MB by path. ASCII85 encoding is off, since it adds 25% to the size.
- Tests (`tests/test_export.py`, 17): single page, order of several pages, A4 size, effective 300 DPI (measured from
  the content stream), aspect fit, landscape, reopening in pypdf, rendered document, path/bytes/PIL inputs, empty
  document, 4 unreadable inputs, keeping a previous PDF after a failure, unwritable paths (missing folder, a folder,
  read-only file), and cancel.
- Slow test: `pytest -m slow -s tests/test_export.py`. `{{SAMPLE_DOCUMENT}}` was not filled in, so the test generates
  the text. Measured result: **300 pages in 1016 s, Python peak 762 MB, process peak 828 MB, PDF 253 MB**. The
  time includes tracemalloc overhead and a PyInstaller build running in parallel. Without tracemalloc, rendering
  takes about 1.5 s per page.

## Stage 3: FastAPI backend (`handwriting_notes/api.py`, `jobs.py`): done

- Endpoints (all under `/api`, all described at `/docs`):
  - **Styles:** `GET/POST /styles`, `GET/PATCH/DELETE /styles/{id}`, `GET /styles/{id}/coverage`
  - **Samples:** `GET /styles/{id}/samples`, `GET /samples/{id}/image`, `POST /samples/{id}/label`,
    `DELETE /samples/{id}`
  - **Sheets:** `GET /styles/{id}/sources`, `GET /styles/{id}/sources/{sid}/boxes` (`sheet.debug_image` as PNG),
    `POST /styles/{id}/sheets` (job), `POST /styles/{id}/scan` (job)
  - **Jobs:** `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `GET /jobs/{id}/result` (PDF download)
  - **Documents:** `POST /missing` (`missing_report`), `POST /plan`, `POST /preview` (PNG, `X-Page-Count`),
    `POST /render` (job)
  - **Settings:** `GET /settings`, `POST /settings/validate` (`RenderSettings.validate`)
  - **App:** `GET /health`, `POST /quit`
- One error format, `{"error": {"code", "message", "details"}}`: 404 unknown, 409 name conflict / not ready,
  413 too large, 422 invalid, 403 wrong Host/Origin, 500 without a trace.
- Style names: empty, more than 60 characters, `<>:"/\|?*`, control characters, a trailing dot, and Windows
  reserved names (CON, NUL, COM1-9, LPT1-9, also with an extension) are rejected. Duplicates are compared without
  regard to letter case.
- Uploads are limited to 25 MB, checked with Pillow `verify()`, limited to PNG/JPEG/WEBP/BMP/TIFF, and refused above
  100 MP. The Host must be 127.0.0.1 or localhost. An Origin header must match the Host exactly. A request with
  `Sec-Fetch-Site: cross-site` is refused.
- Sheet processing, folder scans and full renders run as background jobs (thread pool) with progress and cancel.
  Results are kept for the last 50 jobs.
- Tests: `tests/test_api.py`, 45 tests (TestClient), with a success case and failure cases for every endpoint, plus
  a test that the setting ranges shown in the app match what `RenderSettings.validate` clamps to.

## Stage 4: Launcher (`handwriting_notes/__main__.py`): done

- `python -m handwriting_notes` binds a socket on 127.0.0.1, port 0, so the OS chooses the port. On Windows it uses
  `SO_EXCLUSIVEADDRUSE`. The open socket is passed to Uvicorn (`server.run(sockets=[sock])`), so the port can't be
  lost between choosing and binding. The browser opens once `/api/health` answers.
- Start-up failures (data folder unusable, port taken, server failing to start) show a readable message (a Windows
  message box when there is no console) and exit with code 1.
- Exit: Ctrl+C, Ctrl+Break, SIGTERM or `POST /api/quit` lead to a clean shutdown. Uvicorn's own handler re-raises
  the signal after shutting down, which on Windows ended the process with code 3, so a small Server subclass
  replaces it. Lifespan shutdown cancels jobs, deletes the temp folder and closes the database. The socket is
  closed in `finally`.
- `--idle-exit MINUTES` (15 by default in the packaged app) closes the app when no page has called in and no job is
  running. The page sends a heartbeat every 60 s.
- Tests (`tests/test_launcher.py`, 8): OS port selection and exclusivity, port released, data folder that is a file,
  port already in use (exit 1 with message), shutdown cancelling a running render and removing temp files, **two
  copies at once** (separate ports, both healthy, Host check live), **Ctrl+Break**: exit code 0, "has stopped"
  printed, temp folders empty, ports closed. Plus idle exit.

## Stage 5: Frontend (`frontend/`): done

- Vite 8, React 19, TypeScript 7. `{{FRONTEND_FRAMEWORK}}` was not filled in, so I chose React. Inter is bundled
  through `@fontsource-variable/inter`, so nothing loads from the internet.
- **1. Handwriting:** create, rename (inline; Enter saves, Escape cancels) and delete (`<dialog>` confirmation, focus
  on Cancel) styles. Drag-and-drop or file-picker sheet upload with a preview, progress and a summary report. Folder
  scan with progress and cancel. "Show detected boxes" displays `sheet.debug_image`. A coverage grid (2+ / 1 /
  missing, per character, with screen-reader labels such as "capital A: 3 samples"). A sample gallery with remove.
  Labelling for shapes that did not match the order.
- **2. Write & export:** style picker, text area plus "Open .txt file", and missing characters listed before
  rendering (via `/api/missing`). Preset picker and settings validated by the server, with messages beside each
  field. Page preview with Previous/Next. "Make PDF" shows progress and Cancel, then a download link.
- Every screen has loading, empty and error (with retry) states. Every control is a native button, input, select or
  dialog, so all of it works by keyboard. The layout is tested at 1024 px with no horizontal scroll (stage 6
  end-to-end test).
- Checks: `npm run build` (tsc + vite) succeeds. `npm test`: 17 component tests pass. I completed the main flow in a
  real browser (Chrome, through Playwright; see stage 6) and checked screenshots of both screens.

## Stage 6: Integration: done

- FastAPI serves `frontend/dist` (or the bundled copy in the packaged app), so one process runs everything. Unknown
  non-API paths return `index.html`, and `/api/...` paths that don't exist return the JSON 404.
- User data lives in `%LOCALAPPDATA%\HandwritingNotes` (`paths.data_dir`; XDG data folder elsewhere), never in the
  install folder. `{{APP_NAME}}` was not filled in, so I kept the existing folder name `HandwritingNotes`.
- The repository's existing library (`out/data`, 1 style, 257 samples, 731 glyph files) was **copied** to
  `C:\Users\<user>\AppData\Local\HandwritingNotes` with `backend/scripts/migrate_library.py` (SQLite backup API +
  file copy; it refuses to overwrite). The original is left in place. Note: that library's source paths still point
  into the repo (`handwriting/...`), so "Show detected boxes" for those sheets works only while those files exist.
- End-to-end (`frontend/e2e/main-flow.spec.ts`, Playwright in the installed Chrome): `e2e/server.mjs` deletes and
  recreates the data folder, draws a synthetic sheet in code (`backend/tests/make_sheet_cli.py`) and starts the real
  app. The test creates a style, uploads the sheet (186 samples, 62 characters), loads the detected-box image,
  checks missing characters, previews a page (1240 px PNG), and exports and downloads a PDF (it checks `%PDF-`). Two
  more tests cover the 1024 px layout and Origin rejection. Result: `npx playwright test`: 3 passed.

## Stage 7: Windows packaging: done (verified on this Windows 11 machine)

- `backend/packaging/HandwritingNotes.spec` is committed: one-folder, `console=False`, the frontend bundled as
  `frontend/`, the Uvicorn submodules collected, and the icon drawn in code at build time (`build/app.ico`), so there
  are no image files in the repo. `build.ps1` builds the frontend (`npm ci` + `npm run build`), installs
  `.[build]`, and runs PyInstaller into `dist\Handwriting Notes\` (203 MB).
- Bundled files: `frontend_dir()` checks `HWN_STATIC_DIR`, then `sys._MEIPASS/frontend` when frozen, then
  `frontend/dist` in the repo. No console: when `sys.stdout`/`stderr` are None, logging and stray prints go to
  `<data>\logs\app.log`, and start-up errors show a message box.
- Visible ways to quit: the **Quit app** button (with confirmation) calls `/api/quit`. Closing the tab also works,
  because the packaged app exits after 15 idle minutes.
- Verified: `.\build.ps1` exited 0. `HWN_APP_EXE=...\Handwriting Notes.exe npx playwright test` passed all 3 tests
  against the packaged exe. Started without a console (`Start-Process`), the exe answered `/api/health`, served
  the page, wrote `logs\app.log`, and exited with code 0 after `POST /api/quit`.
- I fixed two build problems found here. `pyproject.toml`'s `readme = "../README.md"` is rejected by setuptools
  (outside the project folder), so I removed it. And PowerShell 5.1 treated pip's stderr warnings as fatal, so
  `build.ps1` now checks exit codes instead.

## Stage 8: Final verification: done

From a fresh `git clone` of this repository (at `2ea2989`) on Windows 11 with Python 3.12.10 and Node 26:
- `pip install -e ".[dev]"`, then `ruff check .`: all checks passed.
- `pytest` (everything, including slow): **134 passed in 1031 s**. The 300-page export took 949.7 s with tracemalloc
  on; Python peak 761 MB, process peak 848 MB, PDF 253 MB.
- `npm ci`, then `npm run build`: built. `npx vitest run`: 17 passed. `npx playwright test`: 3 passed.
- No test was skipped or weakened. The only conditional skip is the read-only-file test, which runs only on
  Windows (where it ran and passed).
- `README.md` covers install, launch, writing a good sheet, tests, the Windows build and where data is stored.

## Upgrade: learning from written pages: done

The style can now be trained on ordinary handwritten notes plus their transcript, not only on sample sheets.
- `library/learn.py` (new): levels the page (best row profile between -8 and 8 degrees), turns sideways photos,
  drops show-through (ink below 78 % of full strength), follows each sloping line from left to right, matches
  written lines to transcript lines (dynamic programming over width and word gaps, with a page-wide spacing
  scale), then cuts each line into its characters in one dynamic programme. Cuts lie in gaps or at thin joining
  strokes; each piece is scored on size, height above and below the writing line, and shape against the style's
  samples. `~~` in a transcript skips one written word.
- Only words where every letter fits are kept; without samples to compare shapes with, size must fit closely.
  Learned letters are resized line by line to the sheet's letter sizes, thinned to the sheet's pen width, cleaned
  of neighbours' dots, and compared across all pages (outliers and size misfits dropped, at most 16 new samples
  per character, spread over the range).
- Training runs two passes: the second cuts again using the letters learned in the first.
- `library/training.py` (new): images, scanned PDFs (largest image of each page, via pypdf, now a runtime
  dependency) and folders with `.txt` transcripts. `python -m handwriting_notes.train` is the command line.
- Library: page sources (`kind='page'`), `save_learned`, `forget_pages`, `reference_samples`, `keep_page_file`,
  `signature`, and a 10 s SQLite busy timeout so the command line and the app can write at the same time.
- API: `POST /api/styles/{id}/learn` (file + transcript, a job), `POST /api/styles/{id}/learn-folder`,
  `DELETE /api/styles/{id}/learned`, `GET /api/jobs/{id}/pictures/{name}` (alignment pictures). The sample
  cache now checks the library's signature, so changes made outside the app show up at once (this fixed a real
  staleness bug, demonstrated by `test_api_sees_changes_made_outside_the_app`).
- UI: a **Learn from your written pages** panel with progress, cancel, a per-page report and the alignment
  pictures, plus folder learning and removal.
- Tests: `tests/test_learn.py` (19, synthetic pages with known character positions: no wrong label is allowed),
  2 component tests, 1 end-to-end test. Checks run: `ruff check .` clean; `pytest -m "not slow"`: 152 passed;
  `vitest`: 19 passed; `playwright`: 4 passed.
- On the owner's own pages (8 PDF pages and 2 photos, transcribed by hand; stored only in the ignored
  `training/` folder) the style learned 385 samples on top of its sheet, checked by eye on contact sheets and a
  rendered page. Two pages give nothing: one is mostly show-through, the other mostly a chart.

## Upgrade: new interface and faster PDFs

- UI: a Home page (`#/home`) whose **Choose handwriting** button opens the handwriting page (`#/handwriting`); pages
  live in the address, so Back works. The sheet on Home is a real preview in the selected style, not a font.
  Animations: sheet upload (drop tray, highlighter scan), loading, PDF progress (`motion.tsx`: a pen draws the bar,
  pages pile up) and download. All of them stop for people who ask for reduced motion. Works down to 390 px wide.
- Settings are grouped, with sliders and paper/ink swatches. **Settings in use** lists every value and marks changes.
- Speed: the sheet of paper is drawn once per document, ink is blended only where there is ink, and smooth noise
  has a fast path for single positions. Rendered pages are byte-identical to before. From 5 pages up,
  `iter_encoded_pages` writes pages in several processes; if they cannot start, the export continues in one.
  On the development laptop an 11-page export went from 16.2 s to about 4-5 s.

## Upgrade: the app's own window (1.2.0)

- `window.py` shows the app in its own window (pywebview with WebView2) instead of the browser. Closing the window or
  **Quit app** ends the app; closing while a job runs asks first. Without WebView2 it falls back to the browser.
  Downloads open the Windows Save As box.
- The exe's details name the publisher and website (`PUBLISHER`, `WEBSITE` in `__init__.py`); the page footer shows both.
- The exe is not code-signed, so SmartScreen still says "Unknown publisher". That needs a code-signing certificate.

## Unverified / open

- The packaged app was built and tested on this machine only, not on a clean Windows PC without Python or Node.
  It doesn't depend on either, but that's untested.
- There is no installer (Start menu entry or uninstaller). The app is a folder to copy or zip. The brief only asked
  for PyInstaller.
- Starlette warns that using `httpx` with its TestClient is deprecated (it suggests `httpx2`). Tests are unaffected.
- Learning needs a transcript; there is no handwriting recognition. A typo that swaps a letter for one of the same
  size can slip through a single page; the cross-page comparison catches it when the style has sheet samples.
- Punctuation is learned only for `. - _` and a few marks; commas, colons and quotes are too easily confused with
  specks, so they still come from sheets or single-character pictures.
- The library's own name rules (`a.png` = character "a" waiting for case confirmation) are unchanged. In the UI,
  those samples appear under "Label these characters".

## Differences from the brief

- Memory: only one decoded page is ever held, but ReportLab keeps every page's compressed JPEG until `save()` and
  then builds the whole file in memory. Peak memory is therefore about 2 x the PDF size (about 0.76 GB for 300
  pages). A hand-written streaming PDF writer would remove this, but the brief asks for ReportLab.
- Landscape renders get landscape A4 pages instead of being shrunk onto portrait pages. The engine supports
  `orientation="landscape"`, and forcing portrait would make those pages unreadably small.

- `RenderSettings.validate` silently clamps. The API first checks each field against ranges that mirror the clamps
  (a test keeps them in step), so the UI can show a message beside the field. It then calls `validate()` and
  reports any adjustments (for example, size reduced to fit the line spacing) as notes.
- The library decides "sheet" or "single character" from the file name (`a.png` means one sample of "a"). The
  upload endpoint has a `kind` field: `sheet` (the default, used by the UI) stores the file as
  `sheet-upload-<name>` so it is always split as a sheet, and `auto` keeps the library's naming rules.
- Library functions that already existed are called unchanged. The engine code was not modified.
- `Library.update_style` (rename) does not check for duplicates itself. SQLite's UNIQUE constraint rejects them,
  and the API maps that to 409.
