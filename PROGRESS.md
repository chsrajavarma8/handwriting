# Progress

Work log for turning the backend into a finished local Windows app.

## Stage 1: Secure and commit the backend: done

- The backend was already committed as `ec05f21` ("Backend: handwriting library and rendering engine").
  The brief's message was "Backend engine and library", but I did not rewrite the existing commit.
- `.gitignore` now matches images in any letter case (`*.[pP][nN][gG]` and so on), plus `out/`, `library.db`,
  `*.pdf`, `build/` and `dist/` at any level. The only exceptions are generated assets under `docs/images`,
  `frontend/public`, `frontend/src/assets` and `installer`.
- `git ls-files` shows no images. `git log --all --name-only` shows no images in history.

## Differences from the brief

- `Library.update_style` (rename) does not check for duplicates itself. SQLite's UNIQUE constraint rejects them,
  and the API maps that to 409.
