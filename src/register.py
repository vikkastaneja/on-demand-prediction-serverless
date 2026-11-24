import logging
import os
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError


logger = logging.getLogger(__name__)

def lambda_handler(event, context):
    dynamodb = boto3.client("dynamodb")
    tenants_table = os.environ["TENANTS_TABLE"]
    models_table = os.environ["MODELS_TABLE"]

    for record in event["Records"]:
        key = unquote_plus(record["s3"]["object"]["key"])

        parts = key.split("/")

        if len(parts) != 3 or parts[0] != "models" or not parts[1]:
            raise ValueError(f"Unexpected model key: {key}")

        if not parts[2].endswith(".json") or parts[2] == ".json":
            raise ValueError(f"Unexpected model filename: {key}")

        tenant_id = parts[1]
        version = parts[2][:-5]

        try:
            dynamodb.transact_write_items(
                TransactItems=[
                    {
                        "ConditionCheck": {
                            "TableName": tenants_table,
                            "Key": {"tenant_id": {"S": tenant_id}},
                            "ConditionExpression": "#status = :active",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {":active": {"S": "ACTIVE"}},
                        }
                    },
                    {
                        "Put": {
                            "TableName": models_table,
                            "Item": {
                                "tenant_id": {"S": tenant_id},
                                "version": {"S": version},
                                "s3_key": {"S": key},
                                "created_at": {"S": record["eventTime"]},
                            },
                        }
                    },
                ]
            )
        except ClientError as error:
            reasons = error.response.get("CancellationReasons", [])
            if (
                error.response["Error"]["Code"] == "TransactionCanceledException"
                and len(reasons) == 2
                and reasons[0].get("Code") == "ConditionalCheckFailed"
                and reasons[1].get("Code") in (None, "None")
            ):
                logger.warning("Skipping registration for a non-active or unknown tenant")
                continue
            raise