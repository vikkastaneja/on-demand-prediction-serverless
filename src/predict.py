import json
import math
import os

import boto3
from boto3.dynamodb.conditions import Key

# Retained only when this Lambda execution environment stays warm.
_cached_key = None
_cached_model = None

def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }

def lambda_handler(event, context):
    global _cached_key, _cached_model

    params = event.get("queryStringParameters") or {}
    tenant_id = params.get("tenant_id")
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        return response(400, {"message": "tenant_id is required"})

    tenant_id = tenant_id.strip()

    if "/" in tenant_id:
        return response(400, {"message": f"tenant_id cannot contain a slash: {tenant_id}"})

    try:
        x = float(params["x"])
        if not math.isfinite(x):
            raise ValueError(f"x: {x} must be finite")
    except (KeyError, TypeError, ValueError):
        return response(400, {"message": "x must be a finite number"})

    dynamodb = boto3.resource("dynamodb")
    tenants = dynamodb.Table(os.environ["TENANTS_TABLE"])
    tenant = tenants.get_item(
        Key={"tenant_id": tenant_id}, ConsistentRead=True
    ).get("Item")

    if tenant is None:
        return response(404, {"message": "Tenant not found"})

    tenant_status = tenant.get("status")
    if tenant_status == "REVOKED":
        return response(403, {"message": f"Tenant: {tenant_id} is revoked"})
    if tenant_status != "ACTIVE":
        return response(403, {"message": f"Tenant {tenant_id} has an unexpected status: {tenant_status}"})

    models = dynamodb.Table(os.environ["MODELS_TABLE"])
    result = models.query(
        KeyConditionExpression=Key("tenant_id").eq(tenant_id),
        ScanIndexForward=False,
        Limit=1,
        ConsistentRead=True,
    )

    if not result["Items"]:
        return response(404, {"message": "No model found"})

    latest = result["Items"][0]
    key = latest["s3_key"]

    if key != _cached_key:
        obj = boto3.client("s3").get_object(
            Bucket=os.environ["TRAINING_BUCKET"], Key=key
        )

        _cached_model = json.loads(obj["Body"].read())
        _cached_key = key

    prediction = _cached_model["slope"] * x + _cached_model["intercept"]
    if not math.isfinite(prediction):
        raise ValueError("Prediction is not finite")

    return response(200, {
        "tenant_id": tenant_id,
        "version": latest["version"],
        "prediction": prediction,
    })