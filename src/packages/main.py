import redfish
from redfish.rest.v1 import RestResponse
from redfish.rest.v1 import HttpClient, RestResponse
import requests
import json


def discovery(url):
    print("Starting the discovery on %s..." % url)
    resp = requests.get('http://%s/redfish/v1' % url)
    if resp.status_code != 200:
        print("Error: %s" % resp.status_code)
        return
    discoverydata = resp.json()
    oem = discoverydata.get('Vendor')
    # The one below to get the service tag could also be done with the following line: .get("ServiceIdentification") - prob oem saftey.
    servicetag = discoverydata.get('Oem').get(oem).get('ServiceTag')         
    chassis_get = requests.get('http://%s/redfish/v1/Chassis/System.Embedded.1' % url)
    chasismodel = chassis_get.json()
    print("Chassis Model: %s" % chasismodel.get('Model'))
    print("Oem: %s" % oem)
    print("ServiceTag: %s" % servicetag)
    

        


    # print(json.dumps(resp.json(), indent=2))

def run ():
    base_url = "127.0.0.1:8000"
    username = ""
    password = ""

    # print("Starting the discovery... ")

    # REDFISH_OBJ = redfish.redfish_client(base_url=base_url, username=username, \
    #                   password=password, default_prefix='/redfish/v1/')

    # REDFISH_OBJ.login(auth="session")
    # response = REDFISH_OBJ.get("/redfish/v1/Systems/1/Systems/437XR1138R2")
    # print(response.headers)
    response = requests.get('http://%s/redfish/v1/UpdateService/FirmwareInventory/' % base_url, auth=(username, password))
    test = response.json()
    for i in test['Members']:
        for j in i:
            if j == '@odata.id':
                response = requests.get('http://%s%s' % (base_url, i[j]), auth=(username, password))
                test = response.json()
                print(json.dumps(test, indent=2))
    # print(json.dumps(test, indent=2))

if __name__ == "__main__":
    base_url = "127.0.0.1:8000"
    discovery(base_url)
    # run()