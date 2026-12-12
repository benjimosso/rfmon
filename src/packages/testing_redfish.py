import redfish
import argparse
import json
from inventory import ServerInventory

parser = argparse.ArgumentParser(description="current state in testing mode.")
parser.add_argument("-ip", help="iDRAC IP address", required=False)
parser.add_argument("-u", help="iDRAC username", required=False)
parser.add_argument(
    "-p",
    help="iDRAC password. If you do not pass in argument -p, script will prompt to enter user password which will not be echoed to the screen.",
    required=False,
)
args = vars(parser.parse_args())

login_host = args["ip"]
login_account = args["u"]
login_password = args["p"]

server_inventory = ServerInventory.login(login_host, login_account, login_password)

print("Info...")
info = server_inventory.get_summary()
print(json.dumps(info, indent=4, sort_keys=True))
network_adapters = server_inventory.get_network_adapters()
print("Network Adapters...")
print(json.dumps(network_adapters, indent=4, sort_keys=True))


server_inventory.logout()


# REDFISH_OBJ = redfish.redfish_client(base_url=login_host, username=login_account, \
#                       password=login_password, default_prefix='/redfish/v1/')
# REDFISH_OBJ.login(auth="session")
# resp = REDFISH_OBJ.get('/redfish/v1/Systems', None)
# print(json.dumps(resp.dict, indent=4, sort_keys=True))