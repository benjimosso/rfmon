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
            "memory", lambda: self._collection(f"{self.system_path}/Memory")
        )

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

    # convert CapacityBytes to GB or TB for display purposes
    def _normalize_drive_capacity(self, d: dict) -> dict:
        capacity_bytes = d.get("CapacityBytes")
        if capacity_bytes is not None:
            if capacity_bytes >= 1_000_000_000_000:
                d["Capacity"] = f"{capacity_bytes / 1_000_000_000_000:.2f} TB"
            else:
                d["Capacity"] = f"{capacity_bytes / 1_000_000_000:.2f} GB"
        return d

    # I may have to also check on HP and handle Dell >= 14 differently, but for now this is a start
    def get_network_interfaces(self):
        system_generation = self._get_system_generation()
        if (
            self.vendor == DELL
            and system_generation
            and system_generation.startswith("14")
        ):
            # For Dell Generation 14 systems, the NetworkAdapters endpoint is under the system path
            return self._cached(
                "network_interfaces",
                lambda: self._collection(f"{self.system_path}/NetworkAdapters"),
            )
        else:
            # For other systems, the NetworkAdapters endpoint may be under the chassis path
            chassis_path = self._first_member("/redfish/v1/Chassis")
            return self._cached(
                "network_interfaces",
                lambda: self._collection(f"{chassis_path}/NetworkAdapters"),
            )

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
        return self._cached(
            "raid_controllers", lambda: self._collection(f"{self.system_path}/Storage")
        )
