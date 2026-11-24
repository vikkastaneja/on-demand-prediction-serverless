import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from urllib.request import Request, urlopen

import argparse
import os
from urllib.parse import urlencode

parser = argparse.ArgumentParser()
parser.add_argument("tenant_id")
parser.add_argument("x", type=float)
args = parser.parse_args()

base_url = os.environ["EINSTEIN_API_URL"].rstrip("/")
query = urlencode({"tenant_id": args.tenant_id, "x": args.x})
url = f"{base_url}/predict?{query}"

credentials = boto3.Session(region_name="us-west-2").get_credentials().get_frozen_credentials()
request = AWSRequest(method="GET", url=url)
SigV4Auth(credentials=credentials, service_name="execute-api", region_name="us-west-2").add_auth(request=request)

with urlopen(Request(url, headers=dict(request.headers), method="GET"), timeout=15) as response:
    print("HTTP", response.status)
    print(response.read().decode())
