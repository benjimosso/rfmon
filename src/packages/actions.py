# actions.py
"""Things that change the server: power and the identify LED.

Kept apart from inventory.py so read-only code can never change a server by
accident. Like inventory.py, this module never imports Textual.

Action URLs and allowed values are read from the server itself (the resource's
"Actions" block), never hardcoded per vendor.
"""
from inventory import RedfishError, ServerInventory

RESET = "#ComputerSystem.Reset"

# ResetType -> menu label. Types the server offers that aren't listed here
# still work; they show their raw Redfish name.
RESET_LABELS = {
    "On": "Power on",
    "ForceOn": "Force on",
    "GracefulShutdown": "Graceful shutdown (asks the OS)",
    "GracefulRestart": "Graceful restart (asks the OS)",
    "ForceOff": "Force off (like pulling the plug)",
    "ForceRestart": "Force restart (no OS shutdown)",
    "PowerCycle": "Power cycle (off, then on)",
    "FullPowerCycle": "Full power cycle (incl. aux power)",
    "PushPowerButton": "Press the power button",
    "Nmi": "NMI (diagnostic interrupt, may crash the OS)",
}

# Types that cut power or interrupt the OS without asking it first.
# The UI asks the user to type the serial number before sending these.
DANGEROUS_RESETS = {"ForceOff", "ForceRestart", "PowerCycle", "FullPowerCycle", "Nmi"}

# The PowerState each type should lead to, so the UI knows what to wait for.
# Restarts end in "On" but usually never show "Off" in between, so they're left out.
EXPECTED_POWER_STATE = {
    "On": "On",
    "ForceOn": "On",
    "GracefulShutdown": "Off",
    "ForceOff": "Off",
}


def reset_label(reset_type: str) -> str:
    return RESET_LABELS.get(reset_type, reset_type)


def error_text(resp) -> str:
    """Best human-readable message from a Redfish error response."""
    try:
        body = resp.dict or {}
    except Exception:
        body = {}
    err = body.get("error", body) if isinstance(body, dict) else {}
    info = err.get("@Message.ExtendedInfo") or []
    if isinstance(info, list) and info and isinstance(info[0], dict):
        msg = info[0].get("Message")
        if msg:
            return msg
    return err.get("message") or err.get("Message") or (resp.text or "").strip()[:200]


class ServerActions:
    """Changes server state through the client of a logged-in ServerInventory."""

    def __init__(self, inventory: ServerInventory):
        self.inventory = inventory
        self.client = inventory.client
        self.system_path = inventory.system_path

    # --- request helpers ---------------------------------------------------
    def _check(self, method, path, resp):
        if resp.status in (200, 201, 202, 204):
            return resp
        if resp.status == 403:
            raise RedfishError(
                f"{method} {path}: permission denied (403). The account can log in "
                "but may lack the privilege to change the server."
            )
        detail = error_text(resp)
        raise RedfishError(f"{method} {path} returned {resp.status}" + (f": {detail}" if detail else ""))

    def _get(self, path) -> dict:
        return self.inventory._get(path)

    def _post(self, path, body):
        return self._check("POST", path, self.client.post(path, body=body))

    def _patch(self, path, body, etag=None):
        # Some BMCs require If-Match on PATCH; sending it when not required is harmless.
        headers = {"If-Match": etag} if etag else None
        return self._check("PATCH", path, self.client.patch(path, body=body, headers=headers))

    def _done(self):
        # Cached sections may describe the old state now.
        self.inventory.refresh()

    # --- power -------------------------------------------------------------
    def _reset_action(self) -> dict:
        action = self._get(self.system_path).get("Actions", {}).get(RESET)
        if not action or not action.get("target"):
            raise RedfishError("This server doesn't offer ComputerSystem.Reset.")
        return action

    def reset_types(self) -> list[str]:
        """ResetType values this server accepts, in the server's own order."""
        action = self._reset_action()
        values = action.get("ResetType@Redfish.AllowableValues")
        if values:
            return list(values)
        # Some firmware lists them in a separate ActionInfo resource instead.
        info_path = action.get("@Redfish.ActionInfo")
        if info_path:
            for param in self._get(info_path).get("Parameters", []):
                if param.get("Name") == "ResetType":
                    return list(param.get("AllowableValues", []))
        return []

    def reset(self, reset_type: str) -> None:
        """Send ComputerSystem.Reset. Refuses types the server didn't list."""
        allowed = self.reset_types()
        if allowed and reset_type not in allowed:
            raise RedfishError(f"{reset_type!r} isn't supported here. Allowed: {', '.join(allowed)}")
        self._post(self._reset_action()["target"], {"ResetType": reset_type})
        self._done()

    # --- identify LED ------------------------------------------------------
    # Newer firmware has the boolean LocationIndicatorActive; older (iLO 5,
    # early iDRAC9) only has IndicatorLED with "Lit" / "Blinking" / "Off".
    # Both live on the system resource.
    def get_indicator(self) -> bool:
        d = self._get(self.system_path)
        if "LocationIndicatorActive" in d:
            return bool(d["LocationIndicatorActive"])
        if "IndicatorLED" in d:
            return d["IndicatorLED"] in ("Lit", "Blinking")
        raise RedfishError("This server doesn't expose an identify LED.")

    def set_indicator(self, on: bool) -> None:
        d = self._get(self.system_path)
        if "LocationIndicatorActive" in d:
            body = {"LocationIndicatorActive": on}
        elif "IndicatorLED" in d:
            body = {"IndicatorLED": "Lit" if on else "Off"}
        else:
            raise RedfishError("This server doesn't expose an identify LED.")
        self._patch(self.system_path, body, etag=d.get("@odata.etag"))

    def toggle_indicator(self) -> bool:
        """Flip the LED and return its new state."""
        new = not self.get_indicator()
        self.set_indicator(new)
        return new
