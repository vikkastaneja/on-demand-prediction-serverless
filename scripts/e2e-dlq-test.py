import json
import time
import uuid

import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from botocore.exceptions import BotoCoreError, ClientError

import math
from urllib.parse import urlencode

from boto3.dynamodb.conditions import Key

BASE_URL = os.environ["EINSTEIN_API_URL"].rstrip("/")
session = boto3.Session(region_name="us-west-2")

import argparse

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

sqs = session.client("sqs")
INVALID_DATA = [{"x": 1, "y": 2}, {"x": 1, "y": 3}]


def require_empty_queue(queue_url):
    result = sqs.get_queue_attributes(
        QueueUrl=queue_url,
        AttributeNames=[
            "ApproximateNumberOfMessages",
            "ApproximateNumberOfMessagesNotVisible",
            "ApproximateNumberOfMessagesDelayed",
        ],
    )
    if any(int(value) != 0 for value in result["Attributes"].values()):
        raise RuntimeError("Queue is not empty; stopping the drill")


def create_failing_job(tenant_id):
    status, body = api_request(
        "POST", "/tenants",
        {"tenant_id": tenant_id, "approved_by": "dlq-drill"},
    )
    expect_status(status, body, 201)

    status, body = api_request(
        "POST", "/train",
        {"tenant_id": tenant_id, "data": INVALID_DATA},
    )
    expect_status(status, body, 202)


def wait_for_dlq_message(queue_url, tenant_id, timeout=1800):
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        result = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=10,
            VisibilityTimeout=30,
        )
        messages = result.get("Messages", [])
        if not messages:
            continue

        message = messages[0]
        try:
            job = json.loads(message["Body"])
            if job["tenant_id"] != tenant_id:
                raise RuntimeError("Found another tenant's message; stopping")

            job_id = job["job_id"]
            if uuid.UUID(job_id).hex != job_id:
                raise RuntimeError("Unexpected job ID")

            expected_key = f"raw/{tenant_id}/{job_id}.json"
            if job["s3_key"] != expected_key:
                raise RuntimeError("Unexpected training data key")
            return job
        finally:
            sqs.change_message_visibility(
                QueueUrl=queue_url,
                ReceiptHandle=message["ReceiptHandle"],
                VisibilityTimeout=0,
            )

    raise TimeoutError("The synthetic job did not reach the DLQ")

def repair_and_redrive(training_queue, dlq, tenant_id, job):
    bucket = os.environ["EINSTEIN_TRAINING_BUCKET"]
    configured = session.client("lambda").get_function_configuration(
        FunctionName="einstein-ingest"
    )["Environment"]["Variables"]["TRAINING_BUCKET"]

    if bucket != configured:
        raise RuntimeError("Bucket does not match the deployed ingest Lambda")

    if job["tenant_id"] != tenant_id:
        raise RuntimeError("Unexpected tenant in job")

    expected_key = f"raw/{tenant_id}/{job['job_id']}.json"
    if not tenant_id.startswith("dlq-drill-") or job["s3_key"] != expected_key:
        raise RuntimeError("Unexpected training data key")

    result = sqs.receive_message(
        QueueUrl=dlq,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=10,
        VisibilityTimeout=300,
    )
    messages = result.get("Messages", [])
    if not messages:
        raise RuntimeError("DLQ message is not currently available")

    message = messages[0]
    deleted = False

    safe_to_release = True
    try:
        if json.loads(message["Body"]) != job:
            raise RuntimeError("Found a different DLQ message; stopping")

        s3 = session.client("s3")
        original = s3.get_object(Bucket=bucket, Key=expected_key)
        if json.loads(original["Body"].read()) != INVALID_DATA:
            raise RuntimeError("Training data changed; investigate before proceeding")

        s3.put_object(
            Bucket=bucket,
            Key=expected_key,
            Body=json.dumps([{"x": 6, "y": 13}, {"x": 14, "y": 25}]).encode("utf-8"),
            ContentType="application/json",
            IfMatch=original["ETag"],
        )

        safe_to_release = False
        try:
            sqs.send_message(QueueUrl=training_queue, MessageBody=message["Body"])
        except (BotoCoreError, ClientError) as error:
            raise RuntimeError(
                "Send failed or is uncertain. Inspect the training queue before retrying."
            ) from error

        try:
            sqs.delete_message(QueueUrl=dlq, ReceiptHandle=message["ReceiptHandle"])
            deleted = True
        except (BotoCoreError, ClientError) as error:
            raise RuntimeError(
                "The job was sent, but DLQ removal failed. Do not send it again."
            ) from error
    finally:
        if not deleted and safe_to_release:
            sqs.change_message_visibility(
                QueueUrl=dlq,
                ReceiptHandle=message["ReceiptHandle"],
                VisibilityTimeout=0,
            )

def snapshot_reviewed_markers(tenants, tenant_id, job, reviewed_request_ids):
    tenant = tenants.get_item(
        Key={"tenant_id": tenant_id}, ConsistentRead=True
    ).get("Item")

    if (
        tenant is None
        or tenant.get("status") != "ACTIVE"
        or tenant.get("approved_by") != "dlq-drill"
        or tenant.get("work_tracking_ready") is not True
    ):
        raise RuntimeError("Unexpected drill tenant state")

    work = tenant.get("inflight_work")
    if not isinstance(work, dict) or not work:
        raise RuntimeError("No work markers found for review")

    prefix = f"models/{tenant_id}/"
    suffix = f"-{job['job_id']}.json"
    request_ids = []

    for marker in work.values():
        target = marker.get("target_key")
        request_id = marker.get("request_id")
        if (
            marker.get("kind") != "trainer"
            or not isinstance(target, str)
            or not target.startswith(prefix)
            or not target.endswith(suffix)
            or not target[len(prefix):-len(suffix)].isdigit()
            or not isinstance(request_id, str)
        ):
            raise RuntimeError("Unexpected marker; investigate manually")
        request_ids.append(request_id)

    if (
        len(set(request_ids)) != len(request_ids)
        or set(request_ids) != set(reviewed_request_ids)
    ):
        raise RuntimeError("Markers do not match the reviewed request IDs")

    return work

def wait_for_retraining(tenant_id, timeout=180):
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

    raise TimeoutError("Redriven job did not produce a model")


def wait_for_reviewed_markers_only(tenants, tenant_id, reviewed, timeout=180):
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")
        if tenant is None or tenant.get("status") != "ACTIVE":
            raise RuntimeError("Drill tenant is missing or not ACTIVE")

        work = tenant.get("inflight_work")
        if not isinstance(work, dict):
            raise RuntimeError("Invalid work-marker map")
        if any(work.get(key) != value for key, value in reviewed.items()):
            raise RuntimeError("A reviewed marker changed; investigate")

        if work == reviewed:
            return
        time.sleep(3)

    raise TimeoutError("New training work has not finished; investigate")

def remove_reviewed_markers(tenants, tenant_id, reviewed):
    expected_fields = {"kind", "request_id", "target_key", "started_at"}

    if not reviewed or any(set(marker) != expected_fields for marker in reviewed.values()):
        raise RuntimeError("Unexpected marker fields; investigate manually")

    print("Only remove these markers after confirming their invocations finished:")
    for operation_id, marker in reviewed.items():
        print(f"{operation_id}: {marker['request_id']}")

    confirmation = input(f"Type {tenant_id} to confirm: ").strip()
    if confirmation != tenant_id:
        raise RuntimeError("Not confirmed; no markers removed")

    for operation_id, marker in reviewed.items():
        tenants.update_item(
            Key={"tenant_id": tenant_id},
            UpdateExpression="REMOVE #work.#operation",
            ConditionExpression=(
                "#status = :active AND #approved = :approved AND #ready = :ready "
                "AND #work.#operation.#kind = :kind "
                "AND #work.#operation.#request = :request "
                "AND #work.#operation.#target = :target "
                "AND #work.#operation.#started = :started"
            ),
            ExpressionAttributeNames={
                "#status": "status",
                "#approved": "approved_by",
                "#ready": "work_tracking_ready",
                "#work": "inflight_work",
                "#operation": operation_id,
                "#kind": "kind",
                "#request": "request_id",
                "#target": "target_key",
                "#started": "started_at",
            },
            ExpressionAttributeValues={
                ":active": "ACTIVE",
                ":approved": "dlq-drill",
                ":ready": True,
                ":kind": marker["kind"],
                ":request": marker["request_id"],
                ":target": marker["target_key"],
                ":started": marker["started_at"],
            },
        )
        print(f"Removed reviewed marker: {operation_id}", flush=True)

def verify_deleted(tenant_id, timeout=420):
    bucket = os.environ["EINSTEIN_TRAINING_BUCKET"]
    dynamodb = session.resource("dynamodb")
    tenants = dynamodb.Table("tenants")
    models = dynamodb.Table("models")
    s3 = session.client("s3")
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")

        if tenant is None:
            raise RuntimeError("Tenant tombstone is missing")

        if tenant.get("status") == "DELETED":
            if tenant.get("approved_by") != "dlq-drill" or not tenant.get("deleted_at"):
                raise RuntimeError("Tombstone is missing its audit details")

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

    raise TimeoutError("Deletion did not finish; inspect the tenant and queue")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", help="Resume an existing drill tenant")
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--reviewed-request-id", action="append", default=[])
    args = parser.parse_args()

    if args.recover and (not args.resume or not args.reviewed_request_id):
        parser.error("--recover requires --resume and reviewed request IDs")
    if args.reviewed_request_id and not args.recover:
        parser.error("Reviewed request IDs require --recover")

    account = session.client("sts").get_caller_identity()["Account"]
    if account != "852168652094":
        raise RuntimeError(f"Unexpected AWS account: {account}")

    training_queue = sqs.get_queue_url(QueueName="training-jobs")["QueueUrl"]
    dlq = sqs.get_queue_url(QueueName="training-jobs-dlq")["QueueUrl"]
    dynamodb = session.resource("dynamodb")
    tenants = dynamodb.Table("tenants")
    models = dynamodb.Table("models")

    if args.resume:
        tenant_id = args.resume
        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")
        if (
            not tenant_id.startswith("dlq-drill-")
            or tenant is None
            or tenant.get("approved_by") != "dlq-drill"
            or tenant.get("status") != "ACTIVE"
        ):
            raise RuntimeError("Not an active DLQ drill tenant")
        print(f"Resuming drill tenant: {tenant_id}", flush=True)
    else:
        require_empty_queue(training_queue)
        require_empty_queue(dlq)
        tenant_id = f"dlq-drill-{uuid.uuid4().hex}"
        print(f"Drill tenant: {tenant_id}", flush=True)
        create_failing_job(tenant_id)

    print("Waiting for the job to reach the DLQ...", flush=True)
    job = wait_for_dlq_message(dlq, tenant_id)
    print(f"Job reached the DLQ: {job['job_id']}", flush=True)
    print(f"Training key: {job['s3_key']}", flush=True)

    tenant = tenants.get_item(
        Key={"tenant_id": tenant_id}, ConsistentRead=True
    )["Item"]
    work = tenant.get("inflight_work")
    if tenant.get("status") != "ACTIVE" or not isinstance(work, dict) or not work:
        raise RuntimeError("Unexpected tenant or work-marker state")

    for operation_id, marker in work.items():
        if marker.get("kind") != "trainer":
            raise RuntimeError("Unexpected work marker; investigate before recovery")
        print(f"Marker: {operation_id}; request: {marker['request_id']}")

    if not args.recover:
        print("Failure phase complete. Leave the DLQ message and markers in place.")
        return

    reviewed = snapshot_reviewed_markers(
        tenants, tenant_id, job, args.reviewed_request_id
    )
    require_empty_queue(training_queue)

    bucket = os.environ["EINSTEIN_TRAINING_BUCKET"]
    s3 = session.client("s3")
    configured = session.client("lambda").get_function_configuration(
        FunctionName="einstein-ingest"
    )["Environment"]["Variables"]["TRAINING_BUCKET"]
    if bucket != configured:
        raise RuntimeError("Bucket does not match the deployed ingest Lambda")

    put_inputs = s3.meta.service_model.operation_model("PutObject").input_shape.members
    if "IfMatch" not in put_inputs:
        raise RuntimeError("Installed Boto3 does not support conditional S3 writes")

    existing = s3.list_objects_v2(
        Bucket=bucket, Prefix=f"models/{tenant_id}/", MaxKeys=1
    )
    rows = models.query(
        KeyConditionExpression=Key("tenant_id").eq(tenant_id),
        ConsistentRead=True,
    )
    if existing.get("KeyCount", 0) or rows["Count"]:
        raise RuntimeError("Unexpected existing model; investigate before recovery")

    print("Repairing and redriving the synthetic job...", flush=True)
    repair_and_redrive(training_queue, dlq, tenant_id, job)

    print("Waiting for retraining...", flush=True)
    wait_for_retraining(tenant_id)
    wait_for_reviewed_markers_only(tenants, tenant_id, reviewed)

    remove_reviewed_markers(tenants, tenant_id, reviewed)

    status, body = api_request("DELETE", f"/tenants/{tenant_id}")
    expect_status(status, body, 202)
    verify_deleted(tenant_id)
    print("Recovery and deletion passed; the tombstone remains.", flush=True)
    
if __name__ == "__main__":
    main()