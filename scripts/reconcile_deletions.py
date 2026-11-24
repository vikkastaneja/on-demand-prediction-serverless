import argparse
import json

import boto3


def main():
    parser = argparse.ArgumentParser(
        description="Inspect a pending deletion or requeue it after work is reconciled."
    )
    parser.add_argument("tenant_id")
    parser.add_argument("--region", required=True)
    parser.add_argument("--table", default="tenants")
    parser.add_argument("--queue-url", help="Requeue deletion to this SQS URL")
    args = parser.parse_args()

    table = boto3.resource("dynamodb", region_name=args.region).Table(args.table)
    tenant = table.get_item(
        Key={"tenant_id": args.tenant_id}, ConsistentRead=True
    ).get("Item")
    if tenant is None:
        raise SystemExit("Tenant not found")

    work = tenant.get("inflight_work")
    print(json.dumps({
        "tenant_id": args.tenant_id,
        "status": tenant.get("status"),
        "work_tracking_ready": tenant.get("work_tracking_ready"),
        "inflight_work": work,
    }, indent=2))

    if not args.queue_url:
        return
    if tenant.get("status") != "REVOKED":
        raise SystemExit("Only revoked tenants can be requeued")
    if tenant.get("work_tracking_ready") is not True or not isinstance(work, dict) or work:
        raise SystemExit("Work coordination is not ready or outstanding work remains")

    boto3.client("sqs", region_name=args.region).send_message(
        QueueUrl=args.queue_url,
        MessageBody=json.dumps({"tenant_id": args.tenant_id}),
    )
    print("Deletion requeued")


if __name__ == "__main__":
    main()
