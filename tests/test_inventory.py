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


# --- get_network_adapters, against a fake Redfish client -------------------

from types import SimpleNamespace  # noqa: E402

from inventory import ServerInventory  # noqa: E402


class FakeClient:
    def __init__(self, tree):
        self.tree = tree

    def get(self, path, _headers):
        if path in self.tree:
            return SimpleNamespace(status=200, dict=self.tree[path])
        return SimpleNamespace(status=404, dict={})


def _coll(*paths):
    return {"Members": [{"@odata.id": p} for p in paths]}


def _inventory(vendor, system, chassis, extra):
    tree = {
        "/redfish/v1": {"Vendor": vendor},
        "/redfish/v1/Systems": _coll(system),
        "/redfish/v1/Chassis": _coll(chassis),
        system: {"Manufacturer": vendor},
    }
    tree.update(extra)
    return ServerInventory(FakeClient(tree))


MLNX_CHASSIS = {
    "Model": "Ethernet 10/25Gb 2-port SFP28 MCX512F-ACHT Adapter",
    "PartNumber": "P13186-001", "SerialNumber": "HRN4522538166",
    "Controllers": [{"FirmwarePackageVersion": "16.35.4030"}],
    "Status": {"Health": "OK"},
}
MLNX_BASE = {
    "Name": "Ethernet 10/25Gb 2-port SFP28 MCX512F-ACHT Adapter",
    "Location": "PCI-E Slot 1", "PartNumber": "P16004-001",
    "SerialNumber": "ILC220027S     ",
    "Firmware": {"Current": {"VersionString": "16.35.4030"}},
}
LOM_BASE = {
    "Name": "HPE Ethernet 1Gb 4-port 331i Adapter - NIC", "Location": "Embedded LOM",
    "SerialNumber": "N/A", "Firmware": {"Current": {"VersionString": "20.33.41"}},
    "Status": {"Health": "OK"},
}


def test_hpe_merges_chassis_and_base():
    inv = _inventory("HPE", "/redfish/v1/Systems/1", "/redfish/v1/Chassis/1", {
        "/redfish/v1/Chassis/1/NetworkAdapters": _coll("/c/mlnx"),
        "/c/mlnx": MLNX_CHASSIS,
        "/redfish/v1/Systems/1/BaseNetworkAdapters": _coll("/b/mlnx", "/b/lom"),
        "/b/mlnx": MLNX_BASE,
        "/b/lom": LOM_BASE,
    })
    mlnx, lom = inv.get_network_adapters()
    assert (mlnx["Source"], mlnx["PartNumber"], mlnx["AltPartNumber"]) == \
        ("Chassis+Base", "P13186-001", "P16004-001")
    assert mlnx["Location"] == "PCI-E Slot 1"  # filled in from Base
    assert (lom["Source"], lom["Location"], lom["SerialNumber"]) == ("Base", "Embedded LOM", None)


def test_hpe_without_base_path():  # iLO 6 v1.10+ dropped BaseNetworkAdapters
    inv = _inventory("HPE", "/redfish/v1/Systems/1", "/redfish/v1/Chassis/1", {
        "/redfish/v1/Chassis/1/NetworkAdapters": _coll("/c/mlnx"),
        "/c/mlnx": MLNX_CHASSIS,
    })
    [only] = inv.get_network_adapters()
    assert only["Source"] == "Chassis"


def test_dell_uses_chassis_and_short_pn():
    inv = _inventory("Dell", "/redfish/v1/Systems/System.Embedded.1",
                     "/redfish/v1/Chassis/System.Embedded.1", {
        "/redfish/v1/Chassis/System.Embedded.1/NetworkAdapters": _coll("/c/nic"),
        "/c/nic": {"Id": "NIC.Slot.1", "Model": "BRCM 2P 25G", "PartNumber": "KR-03Y64D-SSW00-35I-04ER-A00"},
    })
    [nic] = inv.get_network_adapters()
    assert (nic["PartNumber"], nic["Location"]) == ("03Y64D", "NIC.Slot.1")


# --- _normalize_memory ------------------------------------------------------

def _mem_inventory(vendor, dimm):
    system = "/redfish/v1/Systems/1"
    return _inventory(vendor, system, "/redfish/v1/Chassis/1", {
        f"{system}/Memory": _coll("/m/1"),
        "/m/1": dimm,
    })


def test_hpe_memory_uses_oem_part_number():
    inv = _mem_inventory("HPE", {"PartNumber": "M393A2K43DB3-CWE", "Manufacturer": "Samsung",
                                 "Oem": {"Hpe": {"PartNumber": "P11443-091"}}})
    [m] = inv.get_memory()
    assert (m["VendorPartNumber"], m["PartNumber"]) == ("P11443-091", "M393A2K43DB3-CWE")


def test_hpe_memory_unknown_oem_pn_and_padding():
    inv = _mem_inventory("HPE", {"PartNumber": "HMA41GR7MFR8N-TF   ", "Manufacturer": None,
                                 "Oem": {"Hpe": {"PartNumber": "Unknown", "VendorName": "SK Hynix"}}})
    [m] = inv.get_memory()
    assert m["VendorPartNumber"] is None
    assert (m["PartNumber"], m["Manufacturer"]) == ("HMA41GR7MFR8N-TF", "SK Hynix")


def test_dell_memory_maker_pn_untouched_ppid_shortened():
    [m] = _mem_inventory("Dell", {"PartNumber": "M393A4K40DB3-CWE"}).get_memory()
    assert m["VendorPartNumber"] == "M393A4K40DB3-CWE"
    [m] = _mem_inventory("Dell", {"PartNumber": "CN-0PWR9X-SSW00-35I-04ER-A00"}).get_memory()
    assert m["VendorPartNumber"] == "0PWR9X"


def test_memory_skips_empty_slots():
    system = "/redfish/v1/Systems/1"
    inv = _inventory("HPE", system, "/redfish/v1/Chassis/1", {
        f"{system}/Memory": _coll("/m/1", "/m/2", "/m/3"),
        "/m/1": {"DeviceLocator": "PROC 1 DIMM 1", "CapacityMiB": 16384, "Status": {"State": "Enabled"}},
        "/m/2": {"DeviceLocator": "PROC 1 DIMM 2", "CapacityMiB": 0, "Status": {"State": "Absent"}},
        "/m/3": {"DeviceLocator": "PROC 1 DIMM 3", "CapacityMiB": 0},
    })
    assert [m["DeviceLocator"] for m in inv.get_memory()] == ["PROC 1 DIMM 1"]
