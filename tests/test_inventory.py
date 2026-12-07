import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "packages"))

from inventory import DELL, HPE, UNKNOWN, dell_part_number, detect_vendor  # noqa: E402


def test_dell_ppid_with_dashes():
    assert dell_part_number("KR-0C2C58-SSW00-35I-04ER-A00") == "0C2C58"


def test_dell_ppid_without_dashes():
    assert dell_part_number("KR0C2C58SSW0035I04ERA00") == "0C2C58"


def test_dell_already_short_pn():
    assert dell_part_number("03Y64D") == "03Y64D"


def test_dell_non_ppid_and_empty():
    assert dell_part_number("MZ7L3480HCHQ") == "MZ7L3480HCHQ"
    assert dell_part_number(None) is None
    assert dell_part_number("") is None


def test_detect_vendor():
    assert detect_vendor("Dell") == DELL
    assert detect_vendor(None, "Dell Inc.") == DELL
    assert detect_vendor("HPE") == HPE
    assert detect_vendor(None, "Hewlett Packard Enterprise") == HPE
    assert detect_vendor(None, "Supermicro") == UNKNOWN
