import { useEffect, useState } from "react";
import { api, type Style } from "../api";
import { Pen, loops } from "./motion";

// The sheet is written by the real engine, so its geometry is known in millimetres:
// the first line sits at top margin + line spacing, the rest follow at line spacing.
const LINE = 15;
const FIRST = 30;
const ROWS = 6;
const LINES = ["Type your notes", "on this computer", "and download them", "in your own", "handwriting"];
const SHEET = {
  paper: "plain",
  size_mm: 4.6,
  line_spacing_mm: LINE,
  margin_top_mm: FIRST - LINE,
  margin_left_mm: 34,
  margin_right_mm: 8,
  paragraph_spacing: 0,
};

/** A ruled sheet that gets written on: in the user's own handwriting once there is a style. */
function HeroSheet({ style }: { style: Style | null }) {
  const [img, setImg] = useState<string | null>(null);
  const id = style && style.glyph_count > 0 ? style.id : null;

  useEffect(() => {
    setImg(null);
    if (id === null) return;
    let live = true;
    let url: string | null = null;
    api
      .preview({ style_id: id, text: LINES.join("\n\n"), settings: SHEET, page: 0, width: 1240 })
      .then((r) => {
        url = r.url;
        if (live) setImg(r.url);
        else URL.revokeObjectURL(r.url);
      })
      .catch(() => {
        /* decoration only: the practice loops stay */
      });
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [id]);

  return (
    <figure className="hero-sheet">
      <svg
        viewBox="0 0 210 122"
        role="img"
        aria-label={img ? `A page written in "${style!.name}"` : "A ruled page with handwriting practice loops"}
      >
        <rect width="210" height="122" fill="#fbfcff" />
        {Array.from({ length: ROWS + 1 }, (_, i) => (
          <line key={i} x1="0" x2="210" y1={FIRST - LINE + i * LINE} y2={FIRST - LINE + i * LINE} className="hero-rule" />
        ))}
        <line x1="28" x2="28" y1="0" y2="122" className="hero-margin" />
        {img ? (
          <g key={img}>
            {LINES.map((_, i) => (
              <g key={i}>
                <clipPath id={`hero-line-${i}`}>
                  <rect
                    className="hero-wipe"
                    x="28"
                    y={FIRST + (i - 0.7) * LINE}
                    width="182"
                    height={LINE}
                    style={{ animationDelay: `${0.2 + i * 0.75}s` }}
                  />
                </clipPath>
                <image href={img} width="210" height="297" className="hero-writing" clipPath={`url(#hero-line-${i})`} />
                <g transform={`translate(32 ${FIRST + i * LINE - 1})`}>
                  <g className="hero-pen" style={{ animationDelay: `${0.2 + i * 0.75}s` }}>
                    <Pen />
                  </g>
                </g>
              </g>
            ))}
          </g>
        ) : (
          [0, 1, 2, 3, 4].map((i) => (
            <path
              key={i}
              className="hero-loops"
              d={loops(34, FIRST - 0.6 + i * LINE, [22, 17, 21, 14, 9][i], 4.2)}
              pathLength={100}
              style={{ animationDelay: `${i * 0.5}s` }}
            />
          ))
        )}
      </svg>
    </figure>
  );
}

export function Home({
  styles,
  selected,
  onChoose,
  onWrite,
}: {
  styles: Style[];
  selected: number | null;
  onChoose: () => void;
  onWrite: () => void;
}) {
  const style = styles.find((s) => s.id === selected) ?? null;
  return (
    <main className="home">
      <section className="hero">
        <div className="hero-copy">
          <h1>Typed notes, written in your hand.</h1>
          <p>
            Show the app a sheet of your handwriting once. After that, anything you type becomes A4 pages that look like
            you wrote them, ready to download as a PDF.
          </p>
          <div className="row">
            <button type="button" className="marker big" onClick={onChoose}>
              Choose handwriting
            </button>
            {style && style.glyph_count > 0 && (
              <button type="button" className="on-ink big" onClick={onWrite}>
                Write with {style.name}
              </button>
            )}
          </div>
        </div>
        <HeroSheet style={style} />
      </section>

      <ol className="steps" aria-label="How it works">
        <li>
          <h2>Add your handwriting</h2>
          <p>Write the alphabet on plain paper, take a photo and drop it in. The app cuts out every letter.</p>
        </li>
        <li>
          <h2>Type or paste your text</h2>
          <p>Pick the paper, ink and size, then preview any page before you make the file.</p>
        </li>
        <li>
          <h2>Download the PDF</h2>
          <p>Pages are written several at a time, and you can watch them pile up.</p>
        </li>
      </ol>
      <p className="home-note">Everything runs on this computer. Your handwriting is never uploaded to the internet.</p>
    </main>
  );
}
