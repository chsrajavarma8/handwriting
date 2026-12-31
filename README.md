# Handwriting Notes

Turn typed text into A4 pages written in **your own handwriting**, and download them as a PDF.
Everything runs on your computer. Nothing is uploaded anywhere.

## For users (Windows)

### Install and launch

1. Copy the `Handwriting Notes` folder (from `dist\` after a build, or from the zip you were given) anywhere you like,
   for example `C:\Users\<you>\Apps\Handwriting Notes`.
2. Double-click **Handwriting Notes.exe**. Your browser opens the app. (Tip: right-click the exe, then
   *Send to → Desktop (create shortcut)*.)
3. To close the app, click **Quit app** at the top right. If you just close the browser tab, the app closes
   itself after 15 minutes.

### Make a handwriting style

1. On **1. Handwriting**, type a name (for example *My handwriting*) and press **Create**.
2. Write a sample sheet (see below), photograph or scan it, and drop the picture on **Add handwriting**.
3. Check the **Character coverage** grid. Green means 2 or more samples, amber means 1, red means missing.
   Use **Show detected boxes** to see how the sheet was split into characters.
4. If the shapes did not match the expected order, label them under **Label these characters**.

### Writing a good sheet

- Use plain white paper and a dark pen (blue or black ballpoint).
- Write the characters **in this order**: `a b c … z`, then `A B C … Z`, then `1 2 3 4 5 6 7 8 9 0`.
- Write each character **3 to 5 times in a row**, for example `aaaa  bbbb  cccc`. Keep small gaps between repeats
  and a **wider gap** between different characters. Several characters per line is fine.
- Don't let letters touch or cross the lines of the next row.
- Photograph straight on, in even daylight, without shadows. Fill the frame with the sheet. A flatbed scan is best.
- For punctuation (`. , ! ? - :` …), add single-character pictures named `comma.png`, `question_mark.png`,
  `period.png` and so on with **Scan a folder**, or label them after uploading a page.

### Write and export

1. Open **2. Write & export**, choose your style, then type, paste or **Open .txt file**.
   `# Heading`, `## Sub-heading`, `- bullet` and `1. numbered` lines are understood.
2. Characters your style has no sample for are listed under the text before you render.
3. Choose a **Preset** (Neat, Natural or Fast) and the paper, ink and size. Invalid values are explained next to
   the field.
4. Click **Preview first page**, then use **Next →** to see more pages.
5. Click **Make PDF**. You can watch the progress or **Cancel**. When it's done, click **Download**.

### Where your data is stored

`%LOCALAPPDATA%\HandwritingNotes` (for example `C:\Users\<you>\AppData\Local\HandwritingNotes`):

- `library.db`: your styles and samples
- `styles\<id>\glyphs\`: the processed character images
- `styles\<id>\uploads\`: the pictures you uploaded
- `logs\app.log`: the log of the packaged app (it has no console window)

This folder is never inside the install folder, so you can update or delete the app without losing your styles.
Your handwriting images are personal. Anyone who has them could imitate your writing, so don't share this folder.

## For developers

Requirements: Python 3.12, Node.js 20+ and npm. Windows is the main target; the source also runs on macOS and Linux.

```powershell
# Backend
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev,build]"

# Frontend
cd ..\frontend
npm ci
npm run build          # type-check, then build into frontend/dist

# Run the app from source (serves frontend/dist, opens the browser)
cd ..\backend
.\.venv\Scripts\python -m handwriting_notes
```

Launcher options: `--port N` (default: a free port chosen by the OS), `--no-browser`, `--data-dir PATH`, and
`--idle-exit MINUTES`. The server only listens on 127.0.0.1. It rejects requests whose Host or Origin header is not
the app's own, so other websites open in your browser can't use it.

For frontend development with hot reload, run the backend with `--port 8765 --no-browser`, then run `npm run dev`
in `frontend/`. Vite forwards `/api` requests to the backend.

The API is documented at `http://127.0.0.1:<port>/docs` while the app runs.

### Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest -m "not slow"   # quick: engine, library, export, API, launcher
.\.venv\Scripts\python -m pytest -m slow -s      # 300-page PDF export; prints time and peak memory
.\.venv\Scripts\python -m ruff check .

cd ..\frontend
npm test                # component tests (Vitest + Testing Library)
npm run build
npx playwright test     # end-to-end in your installed Chrome: create style, upload, preview, PDF
```

Tests never use real handwriting. Sheets are drawn in code (`backend/tests/synth.py`). The end-to-end test starts
the real app with a new, empty data folder under `frontend/test-results/`. To run it in Edge instead of Chrome,
set `E2E_CHANNEL=msedge`.

### Build for Windows

On Windows, in PowerShell at the repository root:

```powershell
.\build.ps1
```

This builds the frontend, installs the Python build dependencies, and runs PyInstaller with
`backend/packaging/HandwritingNotes.spec` (one-folder, no console window). The result is
`dist\Handwriting Notes\Handwriting Notes.exe`. Zip that folder to share it. To run the end-to-end test against
the packaged app:

```powershell
cd frontend
$env:HWN_APP_EXE = "$PWD\..\dist\Handwriting Notes\Handwriting Notes.exe"; npx playwright test
```

PyInstaller can't build a Windows `.exe` on macOS or Linux. Run the build on Windows.

### Moving an existing library

If you built a library somewhere else (for example `out/data` with `scripts/build_dev_library.py`), copy it into
the app's data folder. The original stays where it is, and an existing library is never overwritten:

```powershell
cd backend
.\.venv\Scripts\python scripts\migrate_library.py ..\out\data
```

### Layout

```
backend/handwriting_notes/
  engine/      text parsing, layout, rendering, paper, settings, PDF export (export.py)
  library/     sheet splitting, cleaning, glyph extraction, SQLite store
  api.py       FastAPI app (thin endpoints, one error format, host/origin guard)
  jobs.py      background jobs (sheet processing, full renders) with progress and cancel
  __main__.py  launcher (OS-assigned port, browser, clean shutdown, idle exit)
backend/packaging/   PyInstaller spec and entry point
frontend/            Vite + React + TypeScript app (bundled fonts, works offline)
build.ps1            one-step Windows build
```
