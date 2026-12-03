import redfish
from redfish.rest.v1 import RestResponse
from redfish.rest.v1 import HttpClient, RestResponse
import requests
import json
import argparse

parser = argparse.ArgumentParser(description="current state in testing mode.")
parser.add_argument("-ip", help="iDRAC IP address", required=False)
parser.add_argument("-u", help="iDRAC username", required=False)
parser.add_argument(
    "-p",
    help="iDRAC password. If you do not pass in argument -p, script will prompt to enter user password which will not be echoed to the screen.",
    required=False,
)
args = vars(parser.parse_args())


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


def discovery(ip_add, username_server, password_server):
    print("Starting the discovery on %s..." % ip_add)
    resp = requests.get(
        "https://%s/redfish/v1" % ip_add,
        verify=False,
        auth=(username_server, password_server),
    )
    if resp.status_code != 200:
        print("Error: %s" % resp.status_code)
        print(resp.reason)
        return
    discoverydata = resp.json()
    oem = discoverydata.get("Vendor")
    chassis = get_model(oem, ip_add, username_server, password_server)
    print("Chassis Model: %s" % chassis)
    print("Oem: %s" % oem)
    # print("ServiceTag: %s" % servicetag)

    # print(json.dumps(resp.json(), indent=2))


def run():
    base_url = "127.0.0.1:8000"
    username = ""
    password = ""

    # print("Starting the discovery... ")

    # REDFISH_OBJ = redfish.redfish_client(base_url=base_url, username=username, \
    #                   password=password, default_prefix='/redfish/v1/')

    # REDFISH_OBJ.login(auth="session")
    # response = REDFISH_OBJ.get("/redfish/v1/Systems/1/Systems/437XR1138R2")
    # print(response.headers)
    response = requests.get(
        "http://%s/redfish/v1/UpdateService/FirmwareInventory/" % base_url,
        auth=(username, password),
    )
    test = response.json()
    for i in test["Members"]:
        for j in i:
            if j == "@odata.id":
                response = requests.get(
                    "http://%s%s" % (base_url, i[j]), auth=(username, password)
                )
                test = response.json()
                print(json.dumps(test, indent=2))
    # print(json.dumps(test, indent=2))


if __name__ == "__main__":
    base_url = "127.0.0.1:8000"
    ip_add = args["ip"]
    username_server = args["u"]
    password_server = args["p"]
    discovery(ip_add, username_server, password_server)
    # run()
