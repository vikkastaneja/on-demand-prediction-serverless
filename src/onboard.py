import json
import os
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError


def response(status, message=None):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"message": message}) if message else "",
    }

def lambda_handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}")
    except (TypeError, json.JSONDecodeError):
        return response(400, "Invalid JSON")

    if not isinstance(body, dict):
        return response(400, "Request body must be an object")

    tenant_id = body.get("tenant_id")
    approved_by = body.get("approved_by")
    if not all(isinstance(value, str) and value.strip()
               for value in (tenant_id, approved_by)):
        return response(400, "tenant_id and approved_by are required")

    tenant_id = tenant_id.strip()
    if "/" in tenant_id:
        return response(400, "tenant_id cannot contain a slash")

    table = boto3.resource("dynamodb").Table(os.environ["TENANTS_TABLE"])

    try:
        table.put_item(
            Item={
                "tenant_id": tenant_id,
                "approved_by": approved_by.strip(),
                "approved_at": datetime.now(timezone.utc).isoformat(),
                "status": "ACTIVE",
                "work_tracking_ready": True,
                "inflight_work": {},
            },
            ConditionExpression="attribute_not_exists(tenant_id)"
        )
        return response(201, "Tenant created")
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


    existing = table.get_item(
        Key={"tenant_id": tenant_id}, ConsistentRead=True
    ).get("Item")

    if existing is None:
        raise RuntimeError("Tenant disappeared after conditional write failed")

    status = existing.get("status")
    if status == "ACTIVE":
        return response(204)
    if status in ("REVOKED", "DELETED"):
        return response(409, "Tenant is not active")
    raise RuntimeError("Tenant has an unexpected status")