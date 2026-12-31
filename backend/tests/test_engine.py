import numpy as np
import pytest
from synth import char_shape

from handwriting_notes.engine.glyphset import GlyphSet, Sample
from handwriting_notes.engine.layout import missing_report, plan_document
from handwriting_notes.engine.render import compose, render_coverage, render_page
from handwriting_notes.engine.settings import MM, RenderSettings, apply_preset
from handwriting_notes.engine.text import normalize, parse

CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:"


def synthetic_set(samples: int = 3, chars: str = CHARS) -> GlyphSet:
    rng = np.random.default_rng(5)
    d = {}
    for ch in chars:
        d[ch] = []
        for _ in range(samples if ch not in "Z" else 1):  # Z has a single sample
            cov, base = char_shape(ch, 64, rng)
            if ch in ".-:":
                cov = cov[: max(8, cov.shape[0] // 3), : max(8, cov.shape[1] // 3)]
                base = cov.shape[0] if ch != "-" else cov.shape[0] + 20
            d[ch].append(Sample(cov, float(base)))
    return GlyphSet(
        d, {"x_height": 64.0, "cap_height": 96.0, "ascender": 96.0, "descender": 32.0, "stroke": 7.0}, key="synthetic"
    )


GS = synthetic_set()
TEXT = """# Heading One

First paragraph with Mixed Case Words and digits 2026. It wraps over several lines because it is long
enough to need wrapping across the page width at the default size.

## Sub heading
- bullet one
- bullet two that is quite a bit longer than the first one and wraps
1. first numbered
2. second numbered
"""


def words(plan):
    return [w for p in plan.pages for ln in p.lines for w in ln.words]


def test_parse_blocks():
    kinds = [b.kind for b in parse(TEXT)]
    assert kinds[:4] == ["h1", "blank", "para", "blank"]
    assert "bullet" in kinds and "number" in kinds


def test_normalize_typographic():
    assert normalize("\u201cHi\u201d \u2014 it\u2019s\u2026") == '"Hi" - it\'s...'


def test_same_seed_identical_and_different_seed_differs():
    s = RenderSettings(seed=42)
    p = plan_document(TEXT, GS, s)
    a = render_coverage(p, 0, GS, s)
    b = render_coverage(plan_document(TEXT, GS, RenderSettings(seed=42)), 0, GS, RenderSettings(seed=42))
    assert np.array_equal(a, b)
    c = render_coverage(p, 0, GS, RenderSettings(seed=43))
    assert not np.array_equal(a, c)


def test_regenerate_page_changes_only_that_page_and_never_moves_text():
    long = "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(8))
    s = RenderSettings(seed=3)
    p1 = plan_document(long, GS, s)
    assert p1.page_count >= 3
    s2 = RenderSettings(seed=3, page_seeds={"1": 999})
    p2 = plan_document(long, GS, s2)
    assert [[ln.text for ln in pg.lines] for pg in p1.pages] == [[ln.text for ln in pg.lines] for pg in p2.pages]
    assert np.array_equal(render_coverage(p1, 0, GS, s), render_coverage(p2, 0, GS, s2))
    assert not np.array_equal(render_coverage(p1, 1, GS, s), render_coverage(p2, 1, GS, s2))


@pytest.mark.parametrize("orientation", ["portrait", "landscape"])
@pytest.mark.parametrize("paper", ["plain", "ruled", "margin", "grid"])
def test_no_ink_outside_margins(paper, orientation):
    s = apply_preset(RenderSettings(paper=paper, orientation=orientation, seed=11, page_numbers=True), "fast")
    s.align = "justify"
    text = TEXT + "\n" + "Supercalifragilisticexpialidocious" * 6 + "\n" + "word " * 400
    p = plan_document(text, GS, s)
    g = p.geom
    w, h = (2480, 3508) if orientation == "portrait" else (3508, 2480)
    assert (g.width, g.height) == (w, h)
    for i in range(p.page_count):
        cov = render_coverage(p, i, GS, s)
        ys, xs = np.nonzero(cov > 0.02)
        assert xs.min() >= g.left - 0.5 and xs.max() <= g.right + 0.5, (i, xs.min(), xs.max(), g.left, g.right)
        assert ys.min() >= g.top - 0.5 and ys.max() <= g.bottom + 0.5, (i, ys.min(), ys.max(), g.top, g.bottom)


def test_no_text_lost_between_pages():
    text = "\n\n".join(f"Para{i} " + " ".join(f"w{i}x{j}" for j in range(70)) for i in range(20))
    p = plan_document(text, GS, RenderSettings())
    expected = [w for b in parse(text) for ln in b.lines for w in ln.split()]
    assert words(p) == expected
    assert p.page_count > 2


def test_very_long_word_is_broken_not_clipped():
    word = "a" * 400
    p = plan_document(word, GS, RenderSettings())
    parts = words(p)
    assert len(parts) > 1
    assert "".join(x.rstrip("-") for x in parts) == word
    assert all(x.endswith("-") for x in parts[:-1])


def test_empty_text_gives_one_blank_page():
    p = plan_document("", GS, RenderSettings())
    assert p.page_count == 1
    cov = render_coverage(p, 0, GS, RenderSettings())
    assert cov.max() == 0


def test_missing_characters_reported_and_left_as_gap():
    text = "Hello, world! What?"
    rep = missing_report(text, GS)
    assert rep == {",": 1, "!": 1, "?": 1}
    s = RenderSettings()
    p = plan_document(text, GS, s)
    assert dict(p.missing) == rep
    img = render_page(p, 0, GS, s)
    assert img.shape == (3508, 2480, 3)


def test_missing_character_replacement():
    s = RenderSettings(missing="replace", replacements={",": "."})
    p = plan_document("a,b", GS, s)
    assert dict(p.missing) == {}


def test_case_is_kept():
    # Upper and lower case come from different sample lists.
    s = RenderSettings(seed=1)
    a = render_coverage(plan_document("AAAA", GS, s), 0, GS, s)
    b = render_coverage(plan_document("aaaa", GS, s), 0, GS, s)
    assert not np.array_equal(a, b)


def test_single_sample_repeats_differ():
    s = RenderSettings(seed=1)
    p = plan_document("Z Z Z Z", GS, s)
    cov = render_coverage(p, 0, GS, s)
    ys, xs = np.nonzero(cov > 0.1)
    cols = np.nonzero((cov > 0.1).any(axis=0))[0]
    # Split into the four letters by empty columns.
    groups = np.split(cols, np.nonzero(np.diff(cols) > 5)[0] + 1)
    crops = [cov[ys.min() : ys.max() + 1, g[0] : g[-1] + 1] for g in groups]
    assert len(crops) == 4
    sizes = {c.shape for c in crops}
    sums = {round(float(c.sum()), 1) for c in crops}
    assert len(sizes) > 1 or len(sums) > 1


def test_multi_sample_never_repeats_in_a_row(monkeypatch):
    from handwriting_notes.engine import render as R

    seen = []
    orig = R.LineWriter._choose

    def spy(self, ch):
        i = orig(self, ch)
        if ch == "a":
            seen.append(i)
        return i

    monkeypatch.setattr(R.LineWriter, "_choose", spy)
    s = RenderSettings()
    render_coverage(plan_document("a" * 40, GS, s), 0, GS, s)
    assert len(seen) == 40 and all(x != y for x, y in zip(seen, seen[1:]))


def test_letters_do_not_overlap():
    """Neighbouring letters keep a gap between their ink outlines."""
    from handwriting_notes.engine import render as R
    from handwriting_notes.engine.layout import Measurer
    from handwriting_notes.engine.noise import rng_for

    s = RenderSettings()
    m = Measurer(GS, s)
    lw = R.LineWriter(GS, s, m, rng_for(1), 1000.0, 1.0, {}, False)
    lw.write_words(["abcdefgh"], 100.0)
    H, W = 2000, 2000
    owners = np.zeros((H, W), np.int32)
    for k, p in enumerate(lw.placed, start=1):
        ink = p.patch > 0.5
        region = owners[p.y : p.y + ink.shape[0], p.x : p.x + ink.shape[1]]
        assert not (region[ink] != 0).any(), f"letter {k} overlaps an earlier one"
        region[ink] = k


def test_ink_multiplies_onto_paper():
    s = RenderSettings(paper="ruled")
    p = plan_document("", GS, s)
    cov = np.zeros((p.geom.height, p.geom.width), np.float32)
    plain = compose(cov, p, s)
    cov[:] = 1.0
    full = compose(cov, p, s)
    # Where the paper has a ruled line, full ink is darker than on bare paper.
    y = int(round(p.geom.first_baseline))
    assert full[y, 1000].sum() < full[y - 20, 1000].sum()
    assert plain[y, 1000].sum() < plain[y - 20, 1000].sum()


def test_ruled_lines_follow_line_spacing():
    s = RenderSettings(line_spacing_mm=10)
    p = plan_document("x", GS, s)
    assert p.geom.line_px == pytest.approx(10 * MM)


def test_headings_kept_with_text_and_no_lone_lines():
    body = " ".join(["word"] * 60)
    text = "\n\n".join(f"# Heading {i}\n\n{body}" for i in range(30))
    p = plan_document(text, GS, RenderSettings())
    for pg in p.pages[:-1]:
        content = [ln for ln in pg.lines if ln.kind != "blank"]
        assert content[-1].kind not in ("h1", "h2"), "heading left at the bottom of a page"
        last = content[-1]
        if last.block_len > 1:
            assert last.index_in_block != 0 or last.block_len == 1, "lone first line at page bottom"
    for pg in p.pages[1:]:
        first = next(ln for ln in pg.lines if ln.kind != "blank")
        if first.block_len > 1 and first.index_in_block == first.block_len - 1:
            raise AssertionError("lone last line at page top")


def test_identical_after_restart(tmp_path):
    """Two separate Python processes produce byte-identical pages for one seed."""
    import subprocess
    import sys
    from pathlib import Path

    here = str(Path(__file__).parent)
    code = (
        f"import sys, hashlib; sys.path.insert(0, r'{here}');"
        "from test_engine import GS, TEXT;"
        "from handwriting_notes.engine.layout import plan_document;"
        "from handwriting_notes.engine.render import render_page;"
        "from handwriting_notes.engine.settings import RenderSettings;"
        "s = RenderSettings(seed=1234); p = plan_document(TEXT, GS, s);"
        "print(hashlib.sha256(render_page(p, 0, GS, s).tobytes()).hexdigest())"
    )
    runs = {
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={**__import__("os").environ, "PYTHONHASHSEED": str(seed)},
        ).stdout.strip()
        for seed in (1, 2)
    }
    assert len(runs) == 1 and len(next(iter(runs))) == 64
