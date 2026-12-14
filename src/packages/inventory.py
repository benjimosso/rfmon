# inventory.py
import json
import re

import redfish

DELL = "dell"
HPE = "hpe"
UNKNOWN = "unknown"


class RedfishError(Exception):
    pass


def detect_vendor(*names) -> str:
    """Map a Redfish Vendor / Manufacturer string to DELL, HPE or UNKNOWN."""
    for name in names:
        n = (name or "").lower()
        if "dell" in n:
            return DELL
        if "hpe" in n or "hewlett" in n:
            return HPE
    return UNKNOWN


_DELL_PN = re.compile(r"^[A-Z0-9]{6}$")


def dell_part_number(value: str | None) -> str | None:
    """Pull Dell's 6-character part number out of a PPID.

    A Dell PPID is CC-PPPPPP-MMMMM-DDD-SSSS-RRR (country, part number,
    manufacturer, date, sequence, revision), e.g.
    "KR-0C2C58-SSW00-35I-04ER-A00" -> "0C2C58". Some components (NICs)
    already report just the 6-character part number, which is returned as is.
    """
    if not value:
        return None
    v = value.strip().upper()
    if _DELL_PN.match(v):
        return v
    parts = v.split("-")
    if len(parts) >= 2 and _DELL_PN.match(parts[1]):
        return parts[1]
    compact = v.replace("-", "")
    if len(compact) >= 20 and _DELL_PN.match(compact[2:8]):  # PPID without dashes
        return compact[2:8]
    return value  # not a PPID: leave it untouched


class ServerInventory:
    """Reads hardware data through an already logged-in redfish client."""

    def __init__(self, client):
        self.client = client  # the object from redfish.redfish_client()
        self.system_path = self._first_member("/redfish/v1/Systems")
        self.chassis_path = self._first_member("/redfish/v1/Chassis")
        self.vendor = detect_vendor(
            self._get("/redfish/v1").get("Vendor"),
            self._get(self.system_path).get("Manufacturer"),
        )
        self._cache = {}

    @classmethod
    def login(cls, ip, user, password):
        client = redfish.redfish_client(
            base_url=f"https://{ip}",
            username=user,
            password=password,
            default_prefix="/redfish/v1/",
        )
        # auth must be a keyword: login()'s first positional arg is username.
        try:
            client.login(auth="session")
        except redfish.rest.v1.InvalidCredentialsError:
            # Some emulators demand Basic auth even to create a session;
            # fall back to Basic. Raises again if the credentials are bad.
            client.login(auth="basic")
        return cls(client)

    def logout(self):
        self.client.logout()

    def refresh(self):
        """Forget cached sections so the next get_* call hits the BMC again."""
        self._cache.clear()

    # helpers
    def _get_system_generation(self) -> str:
        vendor = self.vendor
        if vendor == DELL:
            return (
                self._get(self.system_path)
                .get("Oem", {})
                .get("Dell", {})
                .get("DellSystem", {})
                .get("SystemGeneration")
            )
        # We will wait for HPE to implement this in the future, but for now we can return None
        return ""

    def _get(self, path) -> dict:
        resp = self.client.get(path, None)
        if resp.status != 200:
            raise RedfishError(f"GET {path} returned {resp.status}")
        return resp.dict

    def _first_member(self, path) -> str:
        return self._get(path)["Members"][0]["@odata.id"]

    def _collection(self, path) -> list[dict]:
        return [self._get(m["@odata.id"]) for m in self._get(path).get("Members", [])]

    def _cached(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    # components
    def get_power_state(self):
        return self._get(self.chassis_path).get("PowerState")

    def get_summary(self) -> dict:
        d = self._get(self.system_path)
        vendor = self.vendor
        if vendor == DELL:
            serial = d.get("SKU")
        elif vendor == HPE:
            serial = d.get("SerialNumber")
        else:
            serial = "No SN"
        return {
            "brand": d.get("Manufacturer"),
            "model": d.get("Model"),
            "serial": serial,
            "vendor": self.vendor,
            "power_state": self.get_power_state(),
        }

    def get_memory(self):
        return self._cached(
            "memory",
            lambda: [self._normalize_memory(m)
                     for m in self._collection(f"{self.system_path}/Memory")
                     if not self._is_empty_slot(m)],
        )

    @staticmethod
    def _is_empty_slot(m: dict) -> bool:
        """iLO lists every DIMM slot; empty ones are Absent with 0 MiB."""
        return (m.get("Status") or {}).get("State") == "Absent" or m.get("CapacityMiB") == 0

    def get_cpus(self):
        return self._cached(
            "cpu", lambda: self._collection(f"{self.system_path}/Processors")
        )

    def get_drives(self):
        def fetch():
            drives = []
            for ctrl in self._collection(f"{self.system_path}/Storage"):
                drives += [self._get(d["@odata.id"]) for d in ctrl.get("Drives", [])]
            return [
                self._normalize_drive(self._normalize_drive_capacity(d)) for d in drives
            ]

        return self._cached("drives", fetch)

    # vendor normalization: each adds rfmon-derived keys and keeps the raw ones
    def _normalize_drive(self, d: dict) -> dict:
        raw = d.get("PartNumber")
        d["VendorPartNumber"] = dell_part_number(raw) if self.vendor == DELL else raw
        return d

    def _normalize_memory(self, m: dict) -> dict:
        """Add VendorPartNumber (the server maker's PN) and tidy the raw keys.

        PartNumber is the DIMM maker's number (e.g. Samsung M393A2K43DB3-CWE).
        HPE puts its own number in Oem.Hpe.PartNumber (e.g. P11443-091), or
        "Unknown" for DIMMs that are not HPE-branded. Dell's Redfish only gives
        the maker's number on most iDRACs; dell_part_number() leaves those
        untouched and extracts the 6-character Dell PN when a PPID shows up.
        """
        oem_hpe = (m.get("Oem") or {}).get("Hpe") or {}
        m["PartNumber"] = self._clean(m.get("PartNumber"))  # iLO pads with spaces
        m["Manufacturer"] = self._clean(m.get("Manufacturer")) or self._clean(oem_hpe.get("VendorName"))
        if self.vendor == HPE:
            hpe_pn = self._clean(oem_hpe.get("PartNumber"))
            m["VendorPartNumber"] = None if hpe_pn == "Unknown" else hpe_pn
        elif self.vendor == DELL:
            m["VendorPartNumber"] = dell_part_number(m["PartNumber"])
        else:
            m["VendorPartNumber"] = m["PartNumber"]
        return m

    # convert CapacityBytes to GB or TB for display purposes
    def _normalize_drive_capacity(self, d: dict) -> dict:
        capacity_bytes = d.get("CapacityBytes")
        if capacity_bytes is not None:
            if capacity_bytes >= 1_000_000_000_000:
                d["Capacity"] = f"{capacity_bytes / 1_000_000_000_000:.2f} TB"
            else:
                d["Capacity"] = f"{capacity_bytes / 1_000_000_000:.2f} GB"
        return d

    def get_network_adapters(self):
        """Network adapters from both places Redfish lists them.

        Chassis/<id>/NetworkAdapters is the DMTF standard (Dell, and HPE iLO 6+).
        On HPE iLO 5 it only lists cards whose firmware supports that model, so
        e.g. the 331i LOM and the Intel I350 OCP card are missing there; HPE's
        OEM Systems/<id>/BaseNetworkAdapters has them. That path was deprecated
        in iLO 6 v1.10, so it may 404. We read both and merge, matching a Base
        card to a Chassis card by name (serials differ between the two).
        """
        def fetch():
            try:
                adapters = [self._from_chassis_adapter(a) for a in
                            self._collection(f"{self.chassis_path}/NetworkAdapters")]
            except RedfishError:
                if self.vendor != HPE:
                    raise
                adapters = []
            if self.vendor == HPE:
                try:
                    base = self._collection(f"{self.system_path}/BaseNetworkAdapters")
                except RedfishError:
                    base = []  # removed on newer iLO 6 / iLO 7
                by_model = {a["Model"]: a for a in adapters if a["Model"]}
                for raw in base:
                    b = self._from_base_adapter(raw)
                    match = by_model.get(b["Model"])
                    if match is None:
                        adapters.append(b)
                        continue
                    for key in ("Location", "Firmware", "Health"):
                        match[key] = match[key] or b[key]
                    match["AltPartNumber"] = b["PartNumber"]
                    match["Source"] = "Chassis+Base"
            return adapters

        return self._cached("network_adapters", fetch)

    @staticmethod
    def _clean(value):
        """Strip padding and turn placeholder strings into None."""
        if isinstance(value, str):
            value = value.strip()
            if value in ("", "N/A"):
                return None
        return value

    def _from_chassis_adapter(self, a: dict) -> dict:
        ctrl = (a.get("Controllers") or [{}])[0]
        location = ((ctrl.get("Location") or {}).get("PartLocation") or {}).get("ServiceLabel")
        part = self._clean(a.get("PartNumber"))
        if self.vendor == DELL:
            part = dell_part_number(part)
            location = location or a.get("Id")  # e.g. "NIC.Slot.1"
        return {
            "Model": self._clean(a.get("Model")) or self._clean(a.get("Name")),
            "Location": self._clean(location),
            "PartNumber": part,
            "AltPartNumber": None,
            "SerialNumber": self._clean(a.get("SerialNumber")),
            "Firmware": self._clean(ctrl.get("FirmwarePackageVersion")),
            "Health": (a.get("Status") or {}).get("Health"),
            "Source": "Chassis",
            "Raw": a,
        }

    def _from_base_adapter(self, a: dict) -> dict:
        return {
            "Model": self._clean(a.get("Name")),  # Base has no Model; Name holds it
            "Location": self._clean(a.get("Location")),
            "PartNumber": self._clean(a.get("PartNumber")),
            "AltPartNumber": None,
            "SerialNumber": self._clean(a.get("SerialNumber")),
            "Firmware": self._clean(((a.get("Firmware") or {}).get("Current") or {}).get("VersionString")),
            "Health": (a.get("Status") or {}).get("Health"),
            "Source": "Base",
            "Raw": a,
        }

    def get_power_supplies(self):
        def fetch():
            power_path = self._first_member("/redfish/v1/Chassis")
            powers = []
            for psu in self._get(f"{power_path}/Power#/PowerSupplies").get(
                "PowerSupplies", []
            ):
                powers.append(psu)
            return powers

        return self._cached("power_supplies", fetch)

    def get_raid_controllers(self):
        """One entry per storage controller.

        Both iLO and iDRAC list the controllers under
        Storage/<id>/Controllers/<n>; the Storage/<id> resource itself only
        has the name. HPE puts Model, PartNumber, SerialNumber... directly on
        the controller. Dell leaves PartNumber/SerialNumber off the controller
        and keeps them in its Assembly resource, so for Dell we merge that in.
        Falls back to the Storage resource when the link is missing or fails.
        """
        def fetch():
            storages = self._collection(f"{self.system_path}/Storage")
            controllers = []
            for storage in storages:
                link = (storage.get("Controllers") or {}).get("@odata.id")
                try:
                    found = self._collection(link) if link else []
                except RedfishError:
                    found = []
                if self.vendor == DELL:
                    found = [self._with_dell_assembly(c) for c in found]
                controllers += found or [storage]
            return controllers

        return self._cached("raid_controllers", fetch)

    def _with_dell_assembly(self, ctrl: dict) -> dict:
        """Fill PartNumber, SerialNumber etc. from the controller's Assembly.

        iDRAC's Assembly holds a list of Assemblies (normally one, the FRU);
        the serial (a PPID like CNFCP0081N038W) is only in
        Oem.Dell.DellAssembly.SerialNumber. Keys already set on the
        controller win; Storage controllers without an Assembly (e.g. some
        BOSS/AHCI) are returned unchanged.
        """
        link = (ctrl.get("Assembly") or {}).get("@odata.id")
        if not link:
            return ctrl
        try:
            assemblies = self._get(link).get("Assemblies") or []
        except RedfishError:
            return ctrl
        if not assemblies:
            return ctrl
        a = assemblies[0]
        dell = ((a.get("Oem") or {}).get("Dell") or {}).get("DellAssembly") or {}
        found = {
            "PartNumber": dell_part_number(self._clean(a.get("PartNumber"))),
            "SerialNumber": self._clean(a.get("SerialNumber")) or self._clean(dell.get("SerialNumber")),
            "EngineeringChangeLevel": self._clean(a.get("EngineeringChangeLevel")),
            "ProductionDate": self._clean(a.get("ProductionDate")),
            "AssemblyModel": self._clean(a.get("Model")),
        }
        for key, value in found.items():
            if value and not self._clean(ctrl.get(key)):
                ctrl[key] = value
        return ctrl
