import copy
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from src import delete_worker, ingest, offboard


class TenantTable:
    def __init__(self):
        self.lock = threading.Lock()
        self.item = {
            "status": "ACTIVE",
            "work_tracking_ready": True,
            "inflight_work": {},
        }

    def get_item(self, **kwargs):
        with self.lock:
            return {"Item": copy.deepcopy(self.item)}

    def update_item(self, **kwargs):
        with self.lock:
            expression = kwargs["UpdateExpression"]
            values = kwargs.get("ExpressionAttributeValues", {})
            if expression == "SET #work.#operation = :operation":
                if self.item["status"] != "ACTIVE" or not self.item["work_tracking_ready"]:
                    raise ClientError(
                        {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
                    )
                key = kwargs["ExpressionAttributeNames"]["#operation"]
                self.item["inflight_work"][key] = values[":operation"]
            elif expression == "REMOVE #work.#operation":
                key = kwargs["ExpressionAttributeNames"]["#operation"]
                del self.item["inflight_work"][key]
            elif expression == "SET #status = :revoked":
                self.item["status"] = "REVOKED"
            elif expression == "SET #status = :deleted, #deleted_at = :now":
                if self.item["status"] != "REVOKED" or self.item["inflight_work"]:
                    raise ClientError(
                        {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
                    )
                self.item["status"] = "DELETED"
                self.item["deleted_at"] = values[":now"]
            else:
                raise AssertionError(expression)
        return {}


class OffboardingRaceTests(unittest.TestCase):
    def test_revocation_waits_for_inflight_ingest(self):
        tenants = TenantTable()
        models = MagicMock()
        models.query.return_value = {"Items": []}
        s3 = MagicMock()
        s3.get_bucket_versioning.return_value = {}
        s3.list_objects_v2.return_value = {}
        sqs = MagicMock()
        entered = threading.Event()
        release = threading.Event()
        results = []
        errors = []

        def upload(**kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test upload did not resume")

        def run_ingest():
            try:
                results.append(ingest.lambda_handler(
                    {"body": json.dumps({"tenant_id": "tenant-1", "data": [1]})},
                    SimpleNamespace(aws_request_id="request-1"),
                ))
            except Exception as error:
                errors.append(error)

        s3.put_object.side_effect = upload
        tables = {"tenants": tenants, "models": models}
        env = {
            "TENANTS_TABLE": "tenants",
            "MODELS_TABLE": "models",
            "TRAINING_BUCKET": "bucket",
            "TRAINING_QUEUE_URL": "training",
            "DELETION_QUEUE_URL": "deletions",
        }
        with patch.dict("os.environ", env), \
             patch("boto3.resource") as resource, \
             patch("boto3.client") as client:
            resource.return_value.Table.side_effect = tables.get
            client.side_effect = {"s3": s3, "sqs": sqs}.get
            thread = threading.Thread(target=run_ingest)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                result = offboard.lambda_handler(
                    {"pathParameters": {"tenant_id": "tenant-1"}}, None
                )
                self.assertEqual(result["statusCode"], 202)
                deletion = {"Records": [{"body": '{"tenant_id":"tenant-1"}'}]}
                with self.assertRaises(RuntimeError):
                    delete_worker.lambda_handler(deletion, None)
                s3.list_objects_v2.assert_not_called()
            finally:
                release.set()
                thread.join(5)

            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(results[0]["statusCode"], 202)
            delete_worker.lambda_handler(deletion, None)
            self.assertEqual(tenants.item["status"], "DELETED")


if __name__ == "__main__":
    unittest.main()
