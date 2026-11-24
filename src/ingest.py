import json
import os
import uuid

import boto3

from src.work_tracking import TenantNotActive, tracked_work

def response(status, message):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"message": message})
    }

def lambda_handler(event, context):
    try:
        body = json.loads(event.get("body") or {})
    except (TypeError, json.JSONDecodeError):
        return response(400, "Invalid JSON")

    if not isinstance(body, dict):
        return response(400, "Request body must be an object")

    tenant_id = body.get("tenant_id")
    data = body.get("data")

    if not isinstance(tenant_id, str) or not tenant_id.strip():
        return response(400, "tenant_id is required")

    tenant_id = tenant_id.strip()
    if "/" in tenant_id:
        return response(400, "tenant_id cannot contain a slash")

    if not isinstance(data, list) or not data:
        return response(400, "data must be a non-empty list")

    table = boto3.resource("dynamodb").Table(os.environ["TENANTS_TABLE"])
    tenant = table.get_item(
        Key={"tenant_id": tenant_id}, ConsistentRead = True
    ).get("Item")

    if tenant is None:
        return response(404, "Tenant not found")

    if tenant.get("status") != "ACTIVE":
        return response(403, "Tenant is not active")


    job_id = uuid.uuid4().hex
    s3_key = f"raw/{tenant_id}/{job_id}.json"

    try:
        with tracked_work(table, tenant_id, "ingest", context.aws_request_id, s3_key):
            boto3.client("s3").put_object(
                Bucket=os.environ["TRAINING_BUCKET"],
                Key=s3_key,
                Body=json.dumps(data).encode("utf-8"),
                ContentType="application/json",
            )

            boto3.client("sqs").send_message(
                QueueUrl=os.environ["TRAINING_QUEUE_URL"],
                MessageBody=json.dumps({
                    "tenant_id": tenant_id,
                    "s3_key": s3_key,
                    "job_id": job_id,
                })
            )
    except TenantNotActive:
        return response(403, "Tenant is not active")

    return response(202, "Training job queued")