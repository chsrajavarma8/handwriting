import { useState } from "react";
import { api, ApiError, type Style } from "../api";
import { ConfirmDialog, Empty, ErrorBox, Loading, errorText } from "./common";
import { StyleDetailView } from "./StyleDetailView";

/** List, create, rename and delete handwriting styles; show the selected one. */
export function StyleManager({
  styles,
  loading,
  loadError,
  selected,
  onSelect,
  reload,
  onWrite,
}: {
  styles: Style[];
  loading: boolean;
  loadError: unknown;
  selected: number | null;
  onSelect: (id: number | null) => void;
  reload: () => Promise<void>;
  onWrite: () => void;
}) {
  const [name, setName] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<number | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renameError, setRenameError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<Style | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setCreateError(null);
    try {
      const s = await api.createStyle(name);
      setName("");
      await reload();
      onSelect(s.id);
    } catch (err) {
      setCreateError(errorText(err));
    }
  }

  async function rename(id: number) {
    setRenameError(null);
    try {
      await api.renameStyle(id, renameValue);
      setRenaming(null);
      await reload();
    } catch (err) {
      setRenameError(err instanceof ApiError ? err.message : errorText(err));
    }
  }

  async function remove(s: Style) {
    setToDelete(null);
    try {
      await api.deleteStyle(s.id);
      if (selected === s.id) onSelect(null);
      await reload();
    } catch (err) {
      setActionError(err);
    }
  }

  return (
    <div className="two-col">
      <aside className="sidebar" aria-label="Handwriting styles">
        <h1>Choose handwriting</h1>
        <form className="create" onSubmit={create}>
          <label htmlFor="new-style">New style name</label>
          <div className="row">
            <input
              id="new-style"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. My handwriting"
              aria-invalid={createError ? true : undefined}
              aria-describedby={createError ? "new-style-error" : undefined}
            />
            <button type="submit" className="primary">
              Create
            </button>
          </div>
          {createError && (
            <p id="new-style-error" className="field-error" role="alert">
              {createError}
            </p>
          )}
        </form>
        {actionError !== null && <ErrorBox error={actionError} />}
        {loading ? (
          <Loading label="Loading styles…" />
        ) : loadError ? (
          <ErrorBox error={loadError} onRetry={reload} />
        ) : styles.length === 0 ? (
          <Empty title="No handwriting styles yet">
            <p>Create one above, then add a picture of your handwriting.</p>
          </Empty>
        ) : (
          <ul className="style-list">
            {styles.map((s) => (
              <li key={s.id} className={s.id === selected ? "active" : undefined}>
                {renaming === s.id ? (
                  <form
                    className="rename"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void rename(s.id);
                    }}
                  >
                    <input
                      aria-label={`New name for ${s.name}`}
                      value={renameValue}
                      autoFocus
                      onChange={(e) => setRenameValue(e.target.value)}
                      onKeyDown={(e) => e.key === "Escape" && setRenaming(null)}
                      aria-invalid={renameError ? true : undefined}
                    />
                    <button type="submit">Save</button>
                    <button type="button" onClick={() => setRenaming(null)}>
                      Cancel
                    </button>
                    {renameError && (
                      <p className="field-error" role="alert">
                        {renameError}
                      </p>
                    )}
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      className="style-name"
                      aria-current={s.id === selected ? "true" : undefined}
                      onClick={() => onSelect(s.id)}
                    >
                      <strong>{s.name}</strong>
                      <span className="hint">{s.glyph_count} samples</span>
                    </button>
                    <span className="style-actions">
                      <button
                        type="button"
                        className="link"
                        onClick={() => {
                          setRenaming(s.id);
                          setRenameValue(s.name);
                          setRenameError(null);
                        }}
                      >
                        Rename
                      </button>
                      <button type="button" className="link danger" onClick={() => setToDelete(s)}>
                        Delete
                      </button>
                    </span>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </aside>
      <main className="content">
        {selected !== null && styles.some((s) => s.id === selected) ? (
          <StyleDetailView styleId={selected} onChanged={() => void reload()} onWrite={onWrite} />
        ) : (
          !loading &&
          styles.length > 0 && (
            <Empty title="Choose a style">
              <p>Select a handwriting style on the left to see its samples.</p>
            </Empty>
          )
        )}
      </main>
      <ConfirmDialog
        open={toDelete !== null}
        title="Delete this handwriting style?"
        confirmLabel="Delete style"
        danger
        onCancel={() => setToDelete(null)}
        onConfirm={() => toDelete && void remove(toDelete)}
      >
        <p>
          "{toDelete?.name}" and all {toDelete?.glyph_count} of its samples will be removed from the app. Your original
          pictures are not touched.
        </p>
      </ConfirmDialog>
    </div>
  );
}
