# inventory.py
import redfish


class RedfishError(Exception):
    pass


class ServerInventory:
    """Reads hardware data through an already logged-in redfish client."""

    def __init__(self, client):
        self.client = client                 # the object from redfish.redfish_client()
        self.system_path = self._first_member("/redfish/v1/Systems")
        self._cache = {}

    @classmethod
    def login(cls, ip, user, password):
        client = redfish.redfish_client(
            base_url=f"https://{ip}", username=user, password=password,
            default_prefix="/redfish/v1/",
        )
        client.login(auth="session")         # raises on bad credentials
        return cls(client)

    def logout(self):
        self.client.logout()

    def refresh(self):
        """Forget cached sections so the next get_* call hits the BMC again."""
        self._cache.clear()

    # helpers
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
    def get_summary(self) -> dict:
        d = self._get(self.system_path)
        return {"brand": d.get("Manufacturer"), "model": d.get("Model"),
                "serial": d.get("SerialNumber"), "service_tag": d.get("SKU")}

    def get_memory(self):
        return self._cached("memory", lambda: self._collection(f"{self.system_path}/Memory"))

    def get_cpus(self):
        return self._cached("cpu", lambda: self._collection(f"{self.system_path}/Processors"))

    def get_drives(self):
        def fetch():
            drives = []
            for ctrl in self._collection(f"{self.system_path}/Storage"):
                drives += [self._get(d["@odata.id"]) for d in ctrl.get("Drives", [])]
            return drives
        return self._cached("drives", fetch)