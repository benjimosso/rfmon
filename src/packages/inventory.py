# inventory.py
import json
import re
from datetime import datetime, timezone

import redfish

DELL = "dell"
HPE = "hpe"
UNKNOWN = "unknown"

# Newest entries kept per log service. iDRAC's Lifecycle log can hold 500k
# records; paging through all of them would take minutes.
MAX_LOG_ENTRIES = 200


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

    def _manager_path(self) -> str:
        if not hasattr(self, "_manager"):
            self._manager = self._first_member("/redfish/v1/Managers")
        return self._manager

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
        # The system is what ComputerSystem.Reset acts on, so read it first;
        # the chassis is only a fallback (some emulators never update it).
        return (self._get(self.system_path).get("PowerState")
                or self._get(self.chassis_path).get("PowerState"))

    def get_bmc_ip(self) -> str | None:
        """Return the BMC's first usable IPv4 address, or None if there isn't one."""
        try:
            interfaces = self._collection(f"{self._manager_path()}/EthernetInterfaces")
        except (RedfishError, KeyError, IndexError):  # no usable Managers entry
            return None

        for nic in interfaces:
            for ipv4 in nic.get("IPv4Addresses") or []:
                address = ipv4.get("Address")
                if address and address != "0.0.0.0":
                    return address
        return None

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
            "ip": self.get_bmc_ip(),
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


    def get_pcie_devices(self) -> list:
        """Return a list of PCIe devices.

        iDRAC lists them on the System resource as an array of links
        (Systems/<id>.PCIeDevices = [{"@odata.id": ...}, ...]). iLO has no
        such array; Chassis/1.PCIeDevices is a single link to a collection
        (/redfish/v1/Chassis/1/PCIeDevices) whose Members are the devices.

        Each device gets a "Location" key (see _dell_pcie_location and
        _hpe_pcie_locations for where each vendor keeps it).
        """
        def fetch_dell():
            links = self._get(self.system_path).get("PCIeDevices") or []
            devices = [self._get(l["@odata.id"]) for l in links if l.get("@odata.id")]
            for d in devices:
                d["Location"] = self._dell_pcie_location(d)
            return devices

        def fetch_hpe():
            link = (self._get(self.chassis_path).get("PCIeDevices") or {}).get("@odata.id")
            devices = self._collection(link) if link else []
            locations = self._hpe_pcie_locations()
            for d in devices:
                found = locations.get(self._clean(d.get("Name")) or "") or []
                d["Location"] = found.pop(0) if found else None
            return devices

        def clean(devices):
            for d in devices:
                for key in ("Name", "Model", "PartNumber", "SerialNumber", "Manufacturer", "FirmwareVersion"):
                    d[key] = self._clean(d.get(key))
            return devices

        if self.vendor == DELL:
            return self._cached("pcie_devices", lambda: clean(fetch_dell()))
        if self.vendor == HPE:
            return self._cached("pcie_devices", lambda: clean(fetch_hpe()))
        return []

    def _dell_pcie_location(self, device: dict) -> str | None:
        """Slot of a Dell PCIe device, e.g. "Slot 2" or "Integrated RAID 1".

        Uses the standard Slot.Location label when iDRAC fills it. Otherwise
        reads the device's FQDD (Oem.Dell.DellPCIeFunction.Id on its first
        PCIe function), e.g. NIC.Slot.2-1 -> "Slot 2",
        RAID.Integrated.1-1 -> "Integrated RAID 1".
        """
        slot = device.get("Slot") or {}
        label = self._clean(
            ((slot.get("Location") or {}).get("PartLocation") or {}).get("ServiceLabel")
        )
        if label:
            return label

        link = (device.get("PCIeFunctions") or {}).get("@odata.id")
        try:
            functions = self._get(link).get("Members", []) if link else []
            func = self._get(functions[0]["@odata.id"]) if functions else {}
        except RedfishError:
            return None
        fqdd = self._clean(
            ((func.get("Oem") or {}).get("Dell") or {}).get("DellPCIeFunction", {}).get("Id")
        )
        match = re.match(r"([^.]+)\.(Slot|Integrated|Embedded)\.(\d+)", fqdd or "")
        if not match:
            return fqdd
        kind, where, number = match.groups()
        return f"Slot {number}" if where == "Slot" else f"{where} {kind} {number}"

    def _hpe_pcie_locations(self) -> dict[str, list[str]]:
        """Map device name -> its slots, from iLO's Systems/1/PCIDevices.

        iLO's Chassis PCIeDevices carry no slot, and nothing links them to
        the HPE PCIDevices resource that does (LocationString: "Slot 1",
        "Embedded LOM 1"...), so we match by Name. PCIDevices has one entry
        per function, so repeats of a location are dropped; two identical
        cards give two locations, handed out in order.
        """
        try:
            entries = self._collection(f"{self.system_path}/PCIDevices")
        except RedfishError:
            return {}
        locations = {}
        for e in entries:
            name, where = self._clean(e.get("Name")), self._clean(e.get("LocationString"))
            if name and where and where not in locations.setdefault(name, []):
                locations[name].append(where)
        return locations

    # --- Phase 2: health, logs, firmware (read-only) -------------------------
    # Sensor readings change all the time, so they are never cached: each call
    # (and each live-refresh tick) reads the BMC again.

    def _sensors(self, reading_type: str) -> list[dict]:
        """Chassis/<id>/Sensors members of one ReadingType (newer BMCs).

        Used when the deprecated Thermal / Power resources are gone (iDRAC
        10, iLO 7). Returns [] when there is no Sensors collection either.
        """
        try:
            sensors = self._collection(f"{self.chassis_path}/Sensors")
        except RedfishError:
            return []
        return [s for s in sensors if s.get("ReadingType") == reading_type]

    @staticmethod
    def _present(item: dict) -> bool:
        """iLO lists every possible sensor; missing ones are State Absent."""
        return (item.get("Status") or {}).get("State") != "Absent"

    def get_temperatures(self) -> list[dict]:
        try:
            temps = self._get(f"{self.chassis_path}/Thermal").get("Temperatures") or []
        except RedfishError:
            return [{
                "Name": s.get("Name"), "Context": s.get("PhysicalContext"),
                "Reading": s.get("Reading"),
                "Warning": ((s.get("Thresholds") or {}).get("UpperCaution") or {}).get("Reading"),
                "Critical": ((s.get("Thresholds") or {}).get("UpperCritical") or {}).get("Reading"),
                "Health": (s.get("Status") or {}).get("Health"),
            } for s in self._sensors("Temperature") if self._present(s)]
        return [{
            "Name": self._clean(t.get("Name")), "Context": t.get("PhysicalContext"),
            "Reading": t.get("ReadingCelsius"),
            "Warning": t.get("UpperThresholdNonCritical"),
            "Critical": t.get("UpperThresholdCritical"),
            "Health": (t.get("Status") or {}).get("Health"),
        } for t in temps if self._present(t)]

    def get_fans(self) -> list[dict]:
        """Fan speeds. Dell reports RPM, HPE reports percent of max."""
        try:
            fans = self._get(f"{self.chassis_path}/Thermal").get("Fans") or []
        except RedfishError:
            return [{
                "Name": s.get("Name"), "Reading": s.get("Reading"),
                "Units": s.get("ReadingUnits"),
                "Health": (s.get("Status") or {}).get("Health"),
            } for s in self._sensors("Rotational") if self._present(s)]
        return [{
            "Name": self._clean(f.get("Name") or f.get("FanName")),
            "Reading": f.get("Reading"),
            "Units": "%" if f.get("ReadingUnits") == "Percent" else f.get("ReadingUnits"),
            "Health": (f.get("Status") or {}).get("Health"),
        } for f in fans if self._present(f)]

    def get_power_usage(self) -> list[dict]:
        """Whole-system draw first, then one row per power supply.

        PowerControl gives the system's consumption plus min/avg/max over
        IntervalInMin. Each PSU gives its input watts (Dell), or only its
        LastPowerOutputWatts (HPE).
        """
        try:
            power = self._get(f"{self.chassis_path}/Power")
        except RedfishError:
            return [{"Name": s.get("Name"), "Now W": s.get("Reading")}
                    for s in self._sensors("Power") if self._present(s)]
        rows = []
        for pc in power.get("PowerControl") or []:
            m = pc.get("PowerMetrics") or {}
            interval = m.get("IntervalInMin")
            rows.append({
                "Name": self._clean(pc.get("Name")) or "System",
                "Now W": pc.get("PowerConsumedWatts"),
                "Avg W": m.get("AverageConsumedWatts"),
                "Min W": m.get("MinConsumedWatts"),
                "Max W": m.get("MaxConsumedWatts"),
                "Interval": f"{interval} min" if interval else None,
                "Capacity W": pc.get("PowerCapacityWatts") or None,
                "Health": (pc.get("Status") or {}).get("Health"),
            })
        for i, psu in enumerate(power.get("PowerSupplies") or [], 1):
            if not self._present(psu):
                continue
            name = self._clean(psu.get("Name"))
            if not name or name == "HpeServerPowerSupply":  # iLO names every PSU this
                name = f"PSU {i}"
            rows.append({
                "Name": name,
                "Now W": psu.get("PowerInputWatts") or psu.get("LastPowerOutputWatts"),
                "Line V": psu.get("LineInputVoltage"),
                "Capacity W": psu.get("PowerCapacityWatts"),
                "Health": (psu.get("Status") or {}).get("Health"),
            })
        return rows

    def get_log_services(self) -> list[dict]:
        """Every LogService on the system and the manager.

        Dell keeps its SEL and Lifecycle log under the manager (the system
        has none); HPE has IML, Security log and Event under the system and
        the iLO event log (IEL) under the manager.
        """
        def fetch():
            services = []
            for parent in (self.system_path, self._manager_path()):
                try:
                    services += self._collection(f"{parent}/LogServices")
                except RedfishError:
                    continue
            return services

        return self._cached("log_services", fetch)

    def _log_entries(self, service: dict) -> list[dict]:
        """About MAX_LOG_ENTRIES of the newest entries, following nextLink pages.

        A page that fails or comes back empty ends the walk: some BMCs (and
        mockups) hand out nextLinks that don't resolve. When a log is paged
        and lists oldest first (iLO), the first pages hold the *oldest*
        entries, so we jump ahead with $skip to the last MAX_LOG_ENTRIES.
        """
        link = (service.get("Entries") or {}).get("@odata.id")
        if not link:
            return []
        first = self._get(link)
        members = first.get("Members") or []
        total = first.get("Members@odata.count") or 0
        if (first.get("Members@odata.nextLink") and total > MAX_LOG_ENTRIES
                and len(members) >= 2 and _oldest_first(members)):
            sep = "&" if "?" in link else "?"
            try:
                return self._walk_pages(f"{link}{sep}$skip={total - MAX_LOG_ENTRIES}", [])
            except RedfishError:
                pass  # BMC doesn't take $skip: fall back to the first pages
        return self._walk_pages(first.get("Members@odata.nextLink"), list(members))

    def _walk_pages(self, link, entries: list[dict]) -> list[dict]:
        while link and len(entries) < MAX_LOG_ENTRIES:
            try:
                page = self._get(link)
            except RedfishError:
                if not entries:
                    raise
                break
            members = page.get("Members") or []
            if not members:
                break
            entries += members
            link = page.get("Members@odata.nextLink")
        return entries

    def get_event_logs(self) -> list[dict]:
        """All log services merged, newest first, one row per entry."""
        def fetch():
            rows = []
            for svc in self.get_log_services():
                log = self._clean(svc.get("Id")) or self._clean(svc.get("Name"))
                try:
                    entries = self._log_entries(svc)
                except RedfishError:
                    continue
                # Some BMCs list oldest first (iLO), others newest first (iDRAC).
                entries.sort(key=lambda e: _timestamp(e.get("Created")), reverse=True)
                for e in entries[:MAX_LOG_ENTRIES]:
                    rows.append({
                        "Log": log,
                        "Created": e.get("Created"),
                        "Severity": e.get("Severity"),
                        "Message": self._log_message(e),
                        "MessageId": e.get("MessageId"),
                        "Raw": e,
                    })
            rows.sort(key=lambda r: _timestamp(r["Created"]), reverse=True)
            return rows

        return self._cached("event_logs", fetch)

    def _log_message(self, entry: dict) -> str | None:
        """The entry's Message, or its MessageId and args when there's none.

        iLO's Event log gives only e.g. "iLOEvents.3.15.iLORestServicesStarted"
        with MessageArgs ["3.11", "2025-02-25"].
        """
        msg = self._clean(entry.get("Message"))
        if msg:
            return msg
        msg_id = self._clean(entry.get("MessageId"))
        if not msg_id:
            return None
        args = entry.get("MessageArgs") or []
        name = msg_id.rsplit(".", 1)[-1]
        return f"{name} ({', '.join(map(str, args))})" if args else name

    def get_firmware(self) -> list[dict]:
        """Installed firmware from UpdateService/FirmwareInventory.

        iDRAC also lists the rollback images ("Previous-..." ids) and an
        "Available-..." staging area; only installed versions are kept.
        """
        def fetch():
            items = self._collection("/redfish/v1/UpdateService/FirmwareInventory")
            rows = []
            for f in items:
                fid = f.get("Id") or ""
                if fid.startswith(("Previous", "Available")):
                    continue
                oem_hpe = (f.get("Oem") or {}).get("Hpe") or {}
                name = self._clean(f.get("Name")) or ""
                rows.append({
                    "Name": name.removesuffix(" Firmware Inventory") or None,  # iDRAC suffix
                    "Version": self._clean(f.get("Version")),
                    "Location": self._clean(oem_hpe.get("DeviceContext")) or self._dell_fw_location(fid),
                    "Updateable": f.get("Updateable"),
                    "Health": (f.get("Status") or {}).get("Health"),
                })
            return rows  # server order: iLO lists iLO and the System ROM first

        return self._cached("firmware", fetch)

    @staticmethod
    def _dell_fw_location(fid: str) -> str | None:
        """Component from an iDRAC id, e.g. "Installed-0-26.32.20.04__NIC.Slot" -> "NIC.Slot"."""
        return fid.split("__", 1)[1] if "__" in fid else None


def _oldest_first(entries: list[dict]) -> bool:
    return _timestamp(entries[0].get("Created")) <= _timestamp(entries[-1].get("Created"))


def _timestamp(value) -> datetime:
    """Parse a Redfish timestamp for sorting; unparseable ones sort last."""
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
