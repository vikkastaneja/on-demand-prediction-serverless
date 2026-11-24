import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from botocore.exceptions import ClientError


class TenantNotActive(Exception):
    pass


@contextmanager
def tracked_work(tenants, tenant_id, kind, request_id, target_key):
    operation_id = uuid.uuid4().hex
    names = {
        "#status": "status",
        "#ready": "work_tracking_ready",
        "#work": "inflight_work",
        "#operation": operation_id,
    }
    try:
        tenants.update_item(
            Key={"tenant_id": tenant_id},
            UpdateExpression="SET #work.#operation = :operation",
            ConditionExpression=(
                "#status = :active AND #ready = :ready "
                "AND attribute_not_exists(#work.#operation)"
            ),
            ExpressionAttributeNames=names,
            ExpressionAttributeValues={
                ":active": "ACTIVE",
                ":ready": True,
                ":operation": {
                    "kind": kind,
                    "request_id": request_id,
                    "target_key": target_key,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                },
            },
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        tenant = tenants.get_item(
            Key={"tenant_id": tenant_id}, ConsistentRead=True
        ).get("Item")
        if tenant is None or tenant.get("status") != "ACTIVE":
            raise TenantNotActive(tenant_id) from error
        raise RuntimeError("Tenant work coordination is not ready") from error

    yield

    tenants.update_item(
        Key={"tenant_id": tenant_id},
        UpdateExpression="REMOVE #work.#operation",
        ConditionExpression="attribute_exists(#work.#operation)",
        ExpressionAttributeNames={
            "#work": "inflight_work",
            "#operation": operation_id,
        },
    )
