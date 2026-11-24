import json
import os
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError


def lambda_handler(event, context):
    s3 = boto3.client("s3")
    bucket = os.environ["TRAINING_BUCKET"]
    dynamodb = boto3.resource("dynamodb")
    table = dynamodb.Table(os.environ["MODELS_TABLE"])
    tenants = dynamodb.Table(os.environ["TENANTS_TABLE"])

    for record in event["Records"]:
        tenant_id = json.loads(record["body"])["tenant_id"]
        if (
            not isinstance(tenant_id, str)
            or not tenant_id
            or tenant_id != tenant_id.strip()
            or "/" in tenant_id
        ):
            raise ValueError("Invalid tenant_id in deletion job")

        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")
        if tenant is not None and tenant.get("status") == "DELETED":
            continue
        if tenant is None or tenant.get("status") != "REVOKED":
            raise RuntimeError("Deletion requires a revoked tenant")
        if tenant.get("work_tracking_ready") is not True:
            raise RuntimeError("Work coordination is not enabled for this tenant")
        inflight_work = tenant.get("inflight_work")
        if not isinstance(inflight_work, dict) or inflight_work:
            raise RuntimeError("In-flight work must be reconciled before deletion")

        if s3.get_bucket_versioning(Bucket=bucket).get("Status") in (
            "Enabled", "Suspended"
        ):
            raise RuntimeError("Versioned buckets require version-aware deletion")

        for prefix in (f"raw/{tenant_id}/", f"models/{tenant_id}/"):
            while True:
                result = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
                objects = result.get("Contents", [])
                if not objects:
                    break

                deleted = s3.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": [{"Key": obj["Key"]} for obj in objects]},
                )
                if deleted.get("Errors"):
                    raise RuntimeError(f"S3 deletion failed: {deleted['Errors']}")

        query = {
            "KeyConditionExpression": Key("tenant_id").eq(tenant_id),
            "ConsistentRead": True,
        }
        while True:
            result = table.query(**query)
            with table.batch_writer() as batch:
                for item in result["Items"]:
                    batch.delete_item(Key={
                        "tenant_id": tenant_id,
                        "version": item["version"],
                    })

            if "LastEvaluatedKey" not in result:
                break
            query["ExclusiveStartKey"] = result["LastEvaluatedKey"]

        try:
            tenants.update_item(
                Key={"tenant_id": tenant_id},
                UpdateExpression="SET #status = :deleted, #deleted_at = :now",
                ConditionExpression=(
                    "#status = :revoked AND #ready = :ready "
                    "AND attribute_type(#work, :map_type) AND size(#work) = :zero"
                ),
                ExpressionAttributeNames={
                    "#status": "status",
                    "#ready": "work_tracking_ready",
                    "#work": "inflight_work",
                    "#deleted_at": "deleted_at",
                },
                ExpressionAttributeValues={
                    ":deleted": "DELETED",
                    ":revoked": "REVOKED",
                    ":ready": True,
                    ":map_type": "M",
                    ":zero": 0,
                    ":now": datetime.now(timezone.utc).isoformat(),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            current = tenants.get_item(
                Key={"tenant_id": tenant_id}, ConsistentRead=True
            ).get("Item")
            if current is None or current.get("status") != "DELETED":
                raise