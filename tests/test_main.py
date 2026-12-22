import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "packages"))

from screens.server import MAX_CELL_CHARS, _cell  # noqa: E402


def test_cell_is_not_parsed_as_markup():
    # Rich markup in a BMC string used to crash the DataTable (MarkupError).
    assert _cell("Error [/var/log] full").plain == "Error [/var/log] full"
    assert _cell("user [admin] logged in").plain == "user [admin] logged in"
    assert _cell(None).plain == ""


def test_long_cell_is_truncated():
    text = _cell("x" * 1000).plain
    assert len(text) == MAX_CELL_CHARS and text.endswith("…")
