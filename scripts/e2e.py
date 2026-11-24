import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

import math
import time
import uuid
from urllib.parse import urlencode

from boto3.dynamodb.conditions import Key

BASE_URL = os.environ["EINSTEIN_API_URL"].rstrip("/")
session = boto3.Session(region_name="us-west-2")

def api_request(method, path, payload=None):
    url = BASE_URL + path
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    credentials = session.get_credentials()
    if credentials is None:
        raise RuntimeError("AWS credentials are not configured")

    signed = AWSRequest(method=method, url=url, data=body, headers=headers)
    SigV4Auth(credentials.get_frozen_credentials(), "execute-api", "us-west-2").add_auth(signed)
    request = Request(url, data=body, headers=dict(signed.headers), method=method)

    try:
        with urlopen(request, timeout=15) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as error:
        return error.code, error.read().decode("utf-8")


def expect_status(status, body, expected):
    if status != expected:
        raise RuntimeError(f"Expected HTTP {expected}, got {status}: {body}")


def wait_for_prediction(tenant_id, timeout=180):
    query = urlencode({"tenant_id": tenant_id, "x": 5})
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        status, body = api_request("GET", f"/predict?{query}")
        if status == 200:
            prediction = json.loads(body)["prediction"]
            if not math.isclose(prediction, 11.5, rel_tol=1e-9, abs_tol=1e-9):
                raise RuntimeError(f"Unexpected prediction: {prediction}")
            return
        
        if status != 404 or json.loads(body).get("message") != "No model found":
            raise RuntimeError(f"Prediction failed: HTTP {status}: {body}")

        time.sleep(3)

    raise TimeoutError("Training did not produce a model in time")


def wait_for_quiescent_tenant(tenant_id, timeout=180):
    tenants = session.resource("dynamodb").Table("tenants")
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        tenant = tenants.get_item(Key={"tenant_id": tenant_id}, ConsistentRead=True).get("Item")
        if tenant is None or tenant.get("status") != "ACTIVE":
            raise RuntimeError(f"Tenant is missing or not ACTIVE: {tenant_id}")
        work = tenant.get("inflight_work")
        if tenant.get("work_tracking_ready") is not True or not isinstance(work, dict):
            raise RuntimeError("Tenant work tracking is not ready")
        if not work:
            return

        time.sleep(3)

    raise TimeoutError("Tracked work did not finish in time")


def verify_deleted(tenant_id, timeout=420):
    bucket = os.environ["EINSTEIN_TRAINING_BUCKET"]
    dynamodb = session.resource("dynamodb")
    tenants = dynamodb.Table("tenants")
    models = dynamodb.Table("models")
    s3 = session.client("s3")
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id},
            ConsistentRead=True,
        ).get("Item")

        if tenant is None:
            raise RuntimeError("Tenant tombstone is missing")

        if tenant.get("status") == "DELETED":
            for prefix in (f"raw/{tenant_id}/", f"models/{tenant_id}/"):
                result = s3.list_objects_v2(
                    Bucket=bucket, Prefix=prefix, MaxKeys=1
                )
                if result.get("KeyCount", 0):
                    raise RuntimeError(f"Objects remain under {prefix}")

            rows = models.query(
                KeyConditionExpression=Key("tenant_id").eq(tenant_id),
                ConsistentRead=True,
            )
            if rows["Count"]:
                raise RuntimeError("Model registry rows remain")
            return

        if tenant.get("status") != "REVOKED":
            raise RuntimeError(f"Unexpected tenant status: {tenant.get('status')}")
        time.sleep(3)

    raise TimeoutError(
        "Tenant did not reach DELETED; inspect its work markers and deletion queue"
    )

def main():
    bucket = os.environ["EINSTEIN_TRAINING_BUCKET"]
    s3 = session.client("s3")
    s3.head_bucket(Bucket=bucket)

    tenant_id = f"e2e-{uuid.uuid4().hex}"
    print(f"Test tenant: {tenant_id}", flush=True)

    status, body = api_request(
        "POST", "/tenants",
        {"tenant_id": tenant_id, "approved_by": "e2e-test"},
    )
    expect_status(status, body, 201)

    training = {
        "tenant_id": tenant_id,
        "data": [{"x": 6, "y": 13}, {"x": 14, "y": 25}],
    }
    status, body = api_request("POST", "/train", training)
    expect_status(status, body, 202)

    wait_for_prediction(tenant_id)
    wait_for_quiescent_tenant(tenant_id)
    print("Training and prediction passed", flush=True)

    for prefix in (f"raw/{tenant_id}/", f"models/{tenant_id}/"):
        result = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1)
        if not result.get("KeyCount", 0):
            raise RuntimeError(f"No test objects found under {prefix}")

    models = session.resource("dynamodb").Table("models")
    rows = models.query(
        KeyConditionExpression=Key("tenant_id").eq(tenant_id),
        ConsistentRead=True,
    )
    if not rows["Count"]:
        raise RuntimeError("No test model registry row found")

    status, body = api_request("DELETE", f"/tenants/{tenant_id}")
    expect_status(status, body, 202)

    status, body = api_request("POST", "/train", training)
    expect_status(status, body, 403)

    query = urlencode({"tenant_id": tenant_id, "x": 5})
    status, body = api_request("GET", f"/predict?{query}")
    expect_status(status, body, 403)

    verify_deleted(tenant_id)
    print("Deletion passed; the test tombstone is retained", flush=True)


if __name__ == "__main__":
    main()