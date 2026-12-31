import pytest

from handwriting_notes.library.names import parse_name


@pytest.mark.parametrize(
    "path,char,sample",
    [
        ("upper_A.png", "A", 1),
        ("A_upper.png", "A", 1),
        ("cap_a.png", "A", 1),
        ("lower_a.png", "a", 1),
        ("small_A.png", "a", 1),
        ("upper/A_2.png", "A", 2),
        ("upper/a_2.png", "A", 2),  # folder decides case, not the file name
        ("lower/A.png", "a", 1),
        ("comma.png", ",", 1),
        ("comma (2).png", ",", 2),
        ("question_mark.png", "?", 1),
        ("symbols/period_3.png", ".", 3),
        ("digit_5.png", "5", 1),
        ("digit_5_2.png", "5", 2),
        ("digits/7.png", "7", 1),
        ("5.png", "5", 1),
        ("five.png", "5", 1),
        ("lparen.png", "(", 1),
        ("-.png", "-", 1),
    ],
)
def test_known_names(path, char, sample):
    m = parse_name(path)
    assert m.char == char, m
    assert m.sample == sample


@pytest.mark.parametrize("path,suggest", [("a.png", "a"), ("A.png", "A"), ("b_2.png", "b")])
def test_bare_letters_need_confirmation(path, suggest):
    m = parse_name(path)
    assert m.char is None
    assert m.suggestion == suggest


@pytest.mark.parametrize("path", ["sheet.png", "IMG_2041.jpg", "WhatsApp Image 2026.jpeg", "hello.png"])
def test_unknown_names(path):
    m = parse_name(path)
    assert m.char is None and m.suggestion is None
