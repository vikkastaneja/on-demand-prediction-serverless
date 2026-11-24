import json
import os

import boto3
from botocore.exceptions import ClientError


def response(status, message):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"message": message}) if status != 204 else "",
    }


def lambda_handler(event, context):
    params = event.get("pathParameters") or {}
    tenant_id = params.get("tenant_id")

    if not isinstance(tenant_id, str) or not tenant_id.strip():
        return response(400, "tenant_id is required")

    tenant_id = tenant_id.strip()
    if "/" in tenant_id:
        return response(400, "tenant_id cannot contain a slash")

    table = boto3.resource("dynamodb").Table(os.environ["TENANTS_TABLE"])

    try:
        table.update_item(
            Key={"tenant_id": tenant_id},
            UpdateExpression="SET #status = :revoked",
            ConditionExpression="#status IN (:active, :revoked)",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":active": "ACTIVE", ":revoked": "REVOKED"},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        existing = table.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")
        if existing is None:
            return response(404, "Tenant not found")
        if existing.get("status") == "DELETED":
            return response(204, "")
        raise RuntimeError("Tenant has an unexpected or changing status")

    boto3.client("sqs").send_message(
        QueueUrl=os.environ["DELETION_QUEUE_URL"],
        MessageBody=json.dumps({"tenant_id": tenant_id}),
    )
    return response(202, "Deletion queued")