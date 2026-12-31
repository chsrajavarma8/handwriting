import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("HWN_DATA_DIR", str(d))
    return d


@pytest.fixture
def library(data_dir):
    from handwriting_notes.library.store import Library

    lib = Library(data_dir)
    yield lib
    lib.close()
