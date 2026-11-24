import math

import json
import logging
import os
import boto3

from src.work_tracking import TenantNotActive, tracked_work

logger = logging.getLogger(__name__)

def fit_model(data):
    """Fit y = slope * x + intercept to the training points."""
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("At least two data points are required")


    points = []
    for point in data:
        if not isinstance(point, dict):
            raise ValueError("Each point must be a dictionary object")

        x, y = point.get("x"), point.get("y")
        if (
            isinstance(x, bool) or not isinstance(x, (int, float))
            or isinstance(y, bool) or not isinstance(y, (int, float))
            or not math.isfinite(x) or not math.isfinite(y)
        ):
            raise ValueError("Each point needs finite numeric x and y values")

        points.append((x, y))

    mean_x = sum(x for x, _ in points) / len(points)
    mean_y = sum(y for _, y in points) / len(points)
    variation = sum((x - mean_x) ** 2 for x, _ in points)

    if variation == 0:
        raise ValueError("Training x values must vary")

    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / variation
    intercept = mean_y - slope * mean_x
    return {"slope": slope, "intercept": intercept}

def lambda_handler(event, context):
    s3 = boto3.client("s3")
    bucket = os.environ["TRAINING_BUCKET"]
    tenants = boto3.resource("dynamodb").Table(os.environ["TENANTS_TABLE"])

    for record in event["Records"]:
        job = json.loads(record["body"])
        tenant_id = job["tenant_id"]
        job_id = job["job_id"]
        sent_ms = int(record["attributes"]["SentTimestamp"])
        version = f"{sent_ms:013d}-{job_id}"
        model_key = f"models/{tenant_id}/{version}.json"

        try:
            with tracked_work(tenants, tenant_id, "trainer", context.aws_request_id, model_key):
                raw = s3.get_object(Bucket=bucket, Key=job["s3_key"])
                data = json.loads(raw["Body"].read())
                model = fit_model(data)

                s3.put_object(
                    Bucket=bucket,
                    Key=model_key,
                    Body=json.dumps(model).encode("utf-8"),
                    ContentType="application/json",
                )
        except TenantNotActive:
            logger.warning("Skipping training for a non-active or unknown tenant")
            continue