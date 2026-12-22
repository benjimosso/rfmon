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


# --- Phase 2: sensors, logs, firmware --------------------------------------

SYS, CH, MGR = "/redfish/v1/Systems/1", "/redfish/v1/Chassis/1", "/redfish/v1/Managers/1"


def _p2(vendor="HPE", **extra):
    tree = {"/redfish/v1/Managers": _coll(MGR)}
    tree.update(extra)
    return _inventory(vendor, SYS, CH, tree)


def test_temperatures_skip_absent_and_map_thresholds():
    inv = _p2(**{f"{CH}/Thermal": {"Temperatures": [
        {"Name": "01-Inlet Ambient", "ReadingCelsius": 21, "UpperThresholdNonCritical": 38,
         "UpperThresholdCritical": 42, "Status": {"State": "Enabled", "Health": "OK"}},
        {"Name": "40-Absent", "Status": {"State": "Absent"}},
    ]}})
    [t] = inv.get_temperatures()
    assert (t["Name"], t["Reading"], t["Warning"], t["Critical"], t["Health"]) == \
        ("01-Inlet Ambient", 21, 38, 42, "OK")


def test_temperatures_fall_back_to_sensors():  # Thermal removed (iDRAC 10 / iLO 7)
    inv = _p2(**{
        f"{CH}/Sensors": _coll("/s/t", "/s/f"),
        "/s/t": {"Name": "Inlet", "ReadingType": "Temperature", "Reading": 22,
                 "Thresholds": {"UpperCritical": {"Reading": 47}}},
        "/s/f": {"Name": "Fan1", "ReadingType": "Rotational", "Reading": 5000, "ReadingUnits": "RPM"},
    })
    [t] = inv.get_temperatures()
    assert (t["Name"], t["Reading"], t["Critical"]) == ("Inlet", 22, 47)
    [f] = inv.get_fans()
    assert (f["Name"], f["Reading"], f["Units"]) == ("Fan1", 5000, "RPM")


def test_fans_percent_units():
    inv = _p2(**{f"{CH}/Thermal": {"Fans": [{"Name": "Fan 1", "Reading": 26, "ReadingUnits": "Percent"}]}})
    assert inv.get_fans()[0]["Units"] == "%"


def test_sensors_are_not_cached():
    tree_thermal = {"Temperatures": [{"Name": "CPU", "ReadingCelsius": 40}]}
    inv = _p2(**{f"{CH}/Thermal": tree_thermal})
    assert inv.get_temperatures()[0]["Reading"] == 40
    tree_thermal["Temperatures"][0]["ReadingCelsius"] = 55
    assert inv.get_temperatures()[0]["Reading"] == 55


def test_power_usage_system_then_psus():
    inv = _p2(**{f"{CH}/Power": {
        "PowerControl": [{"PowerConsumedWatts": 150, "PowerCapacityWatts": 1600,
                          "PowerMetrics": {"AverageConsumedWatts": 151, "IntervalInMin": 20}}],
        "PowerSupplies": [
            {"Name": "HpeServerPowerSupply", "LastPowerOutputWatts": 75, "LineInputVoltage": 207},
            {"Name": "PS2 Status", "PowerInputWatts": 160, "LastPowerOutputWatts": 141},
            {"Name": "PS3", "Status": {"State": "Absent"}},
        ],
    }})
    system, psu1, psu2 = inv.get_power_usage()
    assert (system["Name"], system["Now W"], system["Avg W"], system["Interval"]) == ("System", 150, 151, "20 min")
    assert (psu1["Name"], psu1["Now W"]) == ("PSU 1", 75)   # iLO's generic name replaced
    assert (psu2["Name"], psu2["Now W"]) == ("PS2 Status", 160)  # input watts preferred


def test_event_logs_merge_sort_and_message_fallback():
    inv = _p2(**{
        f"{SYS}/LogServices": _coll("/l/iml"),
        f"{MGR}/LogServices": _coll("/l/iel"),
        "/l/iml": {"Id": "IML", "Entries": {"@odata.id": "/l/iml/e"}},
        "/l/iel": {"Id": "IEL", "Entries": {"@odata.id": "/l/iel/e"}},
        "/l/iml/e": {"Members": [
            {"Created": "2025-05-13T14:39:02Z", "Message": "old", "Severity": "OK"},
            {"Created": "2025-05-28T14:52:01Z", "MessageId": "iLOEvents.3.15.iLORestServicesStarted",
             "MessageArgs": ["3.11", "2025-02-25"], "Severity": "OK"},
        ]},
        "/l/iel/e": {"Members": [{"Created": "2025-05-20T08:00:00-06:00", "Message": "mid"}]},
    })
    rows = inv.get_event_logs()
    assert [r["Log"] for r in rows] == ["IML", "IEL", "IML"]  # newest first, across logs
    assert rows[0]["Message"] == "iLORestServicesStarted (3.11, 2025-02-25)"
    assert rows[2]["Message"] == "old"


def test_event_logs_system_without_logservices_and_broken_next_link():
    # iDRAC: no system LogServices; the mockup's nextLink 404s.
    inv = _p2("Dell", **{
        f"{MGR}/LogServices": _coll("/l/sel", "/l/empty"),
        "/l/sel": {"Id": "Sel", "Entries": {"@odata.id": "/l/sel/e"}},
        "/l/sel/e": {"Members": [{"Created": "2025-02-21T17:53:49-06:00", "Message": "a"}],
                     "Members@odata.nextLink": "/l/sel/e_$skip=1"},
        "/l/empty": {"Id": "FaultList", "Entries": {"@odata.id": "/l/empty/e"}},
        "/l/empty/e": {"Members": []},
    })
    rows = inv.get_event_logs()
    assert [(r["Log"], r["Message"]) for r in rows] == [("Sel", "a")]


def test_log_entries_follow_pages_and_cap(monkeypatch):
    import inventory
    monkeypatch.setattr(inventory, "MAX_LOG_ENTRIES", 3)
    inv = _p2(**{
        "/e": {"Members": [{"Id": "1"}, {"Id": "2"}], "Members@odata.nextLink": "/e?$skip=2"},
        "/e?$skip=2": {"Members": [{"Id": "3"}, {"Id": "4"}], "Members@odata.nextLink": "/e?$skip=4"},
    })
    entries = inv._log_entries({"Entries": {"@odata.id": "/e"}})
    assert [e["Id"] for e in entries] == ["1", "2", "3", "4"]  # stops after the page that hit the cap


def test_firmware_skips_previous_and_cleans_names():
    inv = _p2("Dell", **{
        "/redfish/v1/UpdateService/FirmwareInventory": _coll("/f/1", "/f/2", "/f/3"),
        "/f/1": {"Id": "Installed-159-1.2.4__BIOS", "Name": "BIOS Firmware Inventory", "Version": "1.2.4",
                 "Updateable": True, "Status": {"Health": "OK"}},
        "/f/2": {"Id": "Previous-113033-0.00.00.00__BMC", "Name": "BMC Firmware Inventory"},
        "/f/3": {"Id": "1", "Name": "iLO 5", "Version": "3.11",
                 "Oem": {"Hpe": {"DeviceContext": "System Board"}}},
    })
    rows = inv.get_firmware()
    assert [(r["Name"], r["Version"], r["Location"]) for r in rows] == \
        [("BIOS", "1.2.4", "BIOS"), ("iLO 5", "3.11", "System Board")]


def test_paged_oldest_first_log_jumps_to_newest(monkeypatch):
    # iLO lists oldest first; with paging the first pages are the oldest.
    import inventory
    monkeypatch.setattr(inventory, "MAX_LOG_ENTRIES", 2)
    e = lambda i: {"Id": str(i), "Created": f"2025-01-0{i}T00:00:00Z"}
    inv = _p2(**{
        "/e": {"Members": [e(1), e(2)], "Members@odata.count": 5, "Members@odata.nextLink": "/e?$skip=2"},
        "/e?$skip=3": {"Members": [e(4), e(5)]},
    })
    entries = inv._log_entries({"Entries": {"@odata.id": "/e"}})
    assert [x["Id"] for x in entries] == ["4", "5"]


def test_paged_oldest_first_without_skip_support_falls_back(monkeypatch):
    import inventory
    monkeypatch.setattr(inventory, "MAX_LOG_ENTRIES", 2)
    e = lambda i: {"Id": str(i), "Created": f"2025-01-0{i}T00:00:00Z"}
    inv = _p2(**{
        "/e": {"Members": [e(1), e(2)], "Members@odata.count": 5, "Members@odata.nextLink": "/e?$skip=2"},
    })
    assert [x["Id"] for x in inv._log_entries({"Entries": {"@odata.id": "/e"}})] == ["1", "2"]
