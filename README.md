# Handwriting Notes

Turn typed text into A4 pages written in **your own handwriting**, and download them as a PDF.
Everything runs on your computer. Nothing is uploaded anywhere.

## For users (Windows)

### Install and launch

1. Copy the `Handwriting Notes` folder (from `dist\` after a build, or from `HandwritingNotes-Windows.zip` on the Releases page) anywhere you like,
   for example `C:\Users\<you>\Apps\Handwriting Notes`.
2. Double-click **Handwriting Notes.exe**. The app opens in its own window. (Tip: right-click the exe, then
   *Send to → Desktop (create shortcut)*.)
3. To close the app, click **Quit app** at the top right. Closing the window also closes the app.
   (The window uses WebView2, part of Windows 11. On a PC without it, the app opens in the browser instead.)

### Make a handwriting style

The app opens on **Home**. Click **Choose handwriting** to go to your styles.

1. On **Handwriting**, type a name (for example *My handwriting*) and press **Create**.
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

### Learn from your written pages

A sample sheet gives each letter in isolation. Your ordinary notes show how you really write, in joined-up words.
The app can learn from them too:

1. Under **Learn from your written pages**, choose a photo or scan of a page you wrote (PNG, JPG or a scanned PDF).
2. Type exactly what the page says, **one line of text for each written line**, keeping your own spelling. Type
   `~~` in place of a word you cannot read, a crossed-out word or a doodle. For a PDF, put a line `=== page ===`
   between the text of each page.
3. Click **Learn from this page**. The app levels the page, ignores faint marks showing through from the back,
   lines up your text with the writing and cuts each word into its letters. Only words where every letter fits
   are kept, and samples that don't look like the rest of their letter are dropped.
4. **Show what was found** draws a box around each letter: green was kept, red was skipped.

Add a sample sheet first if you can: the learner compares the letters it cuts with your sheet's letters, and
resizes them and matches the pen thickness to the sheet so mixed samples look even. To learn from many pages,
put each page's text next to it as a `.txt` file with the same name (`notes.jpg` and `notes.txt`) and use
**Or learn from a folder of pages**, or from a command prompt:

```powershell
cd backend
.\.venv\Scripts\python -m handwriting_notes.train "My handwriting" C:\path\to\pages --debug C:\path\to\check
```

Learning again from the same page replaces what it learned before. **Remove everything learned from pages**
takes it all out again; your sheets stay.

### Write and export

1. Open **Write & export**, choose your style, then type, paste or **Open .txt file**.
   `# Heading`, `## Sub-heading`, `- bullet` and `1. numbered` lines are understood.
2. Characters your style has no sample for are listed under the text before you render.
3. Choose a **Preset** (Neat, Natural or Fast) and the paper, ink and size. Invalid values are explained next to
   the field. **Settings in use** shows what the next page will be written with: changed settings are highlighted,
   **All details** lists every value, and **Reset to standard** undoes your changes.
4. Click **Preview first page**, then use **Next** to see more pages.
5. Click **Make PDF**. You can watch the pages being written, with the time left, or **Cancel**. When it's done, you see
   the page count, file size and time taken; click **Download**.
   Documents of 5 pages or more are written by several processes at once (up to half your processor's threads, 6 at most).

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

# Run the app from source (serves frontend/dist, opens the app window)
cd ..\backend
.\.venv\Scripts\python -m handwriting_notes
```

Launcher options: `--port N` (default: a free port chosen by the OS), `--browser` (use the browser, not a window),
`--no-browser` (server only), `--data-dir PATH`, and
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

Tests never use real handwriting. Sheets and written pages are drawn in code (`backend/tests/synth.py`,
`backend/tests/synth_pages.py`). The end-to-end test starts
the real app with a new, empty data folder under `frontend/test-results/`. To run it in Edge instead of Chrome,
set `E2E_CHANNEL=msedge`.

### Build for Windows

On Windows, in PowerShell at the repository root:

```powershell
.\build.ps1
```

This builds the frontend, installs the Python build dependencies, and runs PyInstaller with
`backend/packaging/HandwritingNotes.spec` (no console window). It produces three things in `dist\`:

- `Handwriting Notes\Handwriting Notes.exe`: the one-folder app (fastest start).
- `HandwritingNotes-Portable.exe`: the same app as one file. Nothing to unzip, but each launch takes a few
  extra seconds while it unpacks itself to a temp folder.
- `HandwritingNotes-Windows.zip`: the one-folder app, zipped for sharing.

Ready-made downloads are on the repository's **Releases** page. To run the end-to-end test against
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
  __main__.py  launcher (OS-assigned port, clean shutdown, idle exit)
  window.py    the app's own window (pywebview, WebView2)
backend/packaging/   PyInstaller spec and entry point
frontend/            Vite + React + TypeScript app (bundled fonts, works offline)
build.ps1            one-step Windows build
```
