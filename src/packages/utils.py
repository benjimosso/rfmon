import requests
import json

CHASSIS_PATHS = {
    "Dell": "/redfish/v1/Chassis/System.Embedded.1",
    "HPE": "/redfish/v1/Chassis/1",
}


def get_model(oem: str, ip_add: str, username: str, password: str) -> str:
    path = CHASSIS_PATHS.get(oem)
    if path is None:
        return "Not specified"
    resp = requests.get(
        "https://%s%s" % (ip_add, path),
        verify=False,
        auth=(username, password),
    )
    return resp.json().get("Model", "Not specified")


def discovery(ip_add, username_server, password_server) -> dict:
    resp = requests.get(
        "https://%s/redfish/v1" % ip_add,
        verify=False,
        auth=(username_server, password_server),
        timeout=10,
    )
    resp.raise_for_status()          # raises on 401, 404, etc.
    oem = resp.json().get("Vendor")
    model = get_model(oem, ip_add, username_server, password_server)
    return {"ip": ip_add, "oem": oem, "model": model}