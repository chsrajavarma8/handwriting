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

## Differences from the brief

- Memory: only one decoded page is ever held, but ReportLab keeps every page's compressed JPEG until `save()` and
  then builds the whole file in memory. Peak memory is therefore about 2 x the PDF size (about 0.76 GB for 300
  pages). A hand-written streaming PDF writer would remove this, but the brief asks for ReportLab.
- Landscape renders get landscape A4 pages instead of being shrunk onto portrait pages. The engine supports
  `orientation="landscape"`, and forcing portrait would make those pages unreadably small.

- `Library.update_style` (rename) does not check for duplicates itself. SQLite's UNIQUE constraint rejects them,
  and the API maps that to 409.
