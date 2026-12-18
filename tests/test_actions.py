import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "packages"))

from actions import ServerActions, error_text  # noqa: E402
from inventory import RedfishError, ServerInventory  # noqa: E402

SYSTEM = "/redfish/v1/Systems/1"
TARGET = SYSTEM + "/Actions/ComputerSystem.Reset"


def _resp(status, body=None):
    text = json.dumps(body) if body is not None else ""
    return SimpleNamespace(status=status, dict=body or {}, text=text)


class FakeClient:
    """GETs come from `tree`; POST/PATCH are recorded and answered with `reply`."""

    def __init__(self, tree, reply=None):
        self.tree = tree
        self.reply = reply or _resp(204)
        self.calls = []

    def get(self, path, _headers):
        if path in self.tree:
            return _resp(200, self.tree[path])
        return _resp(404)

    def post(self, path, body=None, headers=None):
        self.calls.append(("POST", path, body, headers))
        return self.reply

    def patch(self, path, body=None, headers=None):
        self.calls.append(("PATCH", path, body, headers))
        return self.reply


def _actions(system: dict, reply=None, extra=None) -> tuple[ServerActions, FakeClient]:
    tree = {
        "/redfish/v1": {"Vendor": "HPE"},
        "/redfish/v1/Systems": {"Members": [{"@odata.id": SYSTEM}]},
        "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
        SYSTEM: system,
        **(extra or {}),
    }
    client = FakeClient(tree, reply)
    return ServerActions(ServerInventory(client)), client


def _reset_block(**extra):
    return {"Actions": {"#ComputerSystem.Reset": {"target": TARGET, **extra}}}


# --- power -----------------------------------------------------------------

def test_reset_types_from_allowable_values():
    a, _ = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["On", "ForceOff"]}))
    assert a.reset_types() == ["On", "ForceOff"]


def test_reset_types_from_action_info():
    info = SYSTEM + "/ResetActionInfo"
    a, _ = _actions(
        _reset_block(**{"@Redfish.ActionInfo": info}),
        extra={info: {"Parameters": [{"Name": "ResetType", "AllowableValues": ["GracefulRestart"]}]}},
    )
    assert a.reset_types() == ["GracefulRestart"]


def test_reset_posts_to_discovered_target():
    a, client = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["ForceRestart"]}))
    a.reset("ForceRestart")
    assert client.calls == [("POST", TARGET, {"ResetType": "ForceRestart"}, None)]


def test_reset_refuses_unlisted_type():
    a, client = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["On"]}))
    with pytest.raises(RedfishError, match="isn't supported"):
        a.reset("ForceOff")
    assert client.calls == []


def test_reset_missing_action():
    a, _ = _actions({})
    with pytest.raises(RedfishError, match="doesn't offer"):
        a.reset_types()


def test_reset_clears_inventory_cache():
    a, _ = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["On"]}))
    a.inventory._cache["memory"] = ["stale"]
    a.reset("On")
    assert a.inventory._cache == {}


# --- errors ----------------------------------------------------------------

def test_bmc_error_message_is_surfaced():
    body = {"error": {"@Message.ExtendedInfo": [{"Message": "Server is already on."}]}}
    a, _ = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["On"]}), reply=_resp(400, body))
    with pytest.raises(RedfishError, match="400: Server is already on."):
        a.reset("On")


def test_forbidden_has_clear_message():
    a, _ = _actions(_reset_block(**{"ResetType@Redfish.AllowableValues": ["On"]}), reply=_resp(403))
    with pytest.raises(RedfishError, match="permission denied"):
        a.reset("On")


def test_error_text_fallbacks():
    assert error_text(_resp(400, {"error": {"message": "bad"}})) == "bad"
    assert error_text(_resp(400, {"Message": "Invalid ResetType"})) == "Invalid ResetType"
    assert error_text(_resp(500)) == ""


# --- identify LED ----------------------------------------------------------

def test_led_prefers_location_indicator_and_sends_etag():
    a, client = _actions({"LocationIndicatorActive": False, "IndicatorLED": "Off",
                          "@odata.etag": 'W/"abc"'})
    assert a.toggle_indicator() is True
    assert client.calls == [("PATCH", SYSTEM, {"LocationIndicatorActive": True}, {"If-Match": 'W/"abc"'})]


def test_led_falls_back_to_indicator_led():
    a, client = _actions({"IndicatorLED": "Lit"})
    assert a.get_indicator() is True
    assert a.toggle_indicator() is False
    assert client.calls == [("PATCH", SYSTEM, {"IndicatorLED": "Off"}, None)]


def test_led_missing():
    a, _ = _actions({})
    with pytest.raises(RedfishError, match="identify LED"):
        a.get_indicator()
