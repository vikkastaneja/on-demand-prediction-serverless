import json
import os
import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from src import delete_worker


class DeleteWorkerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "TENANTS_TABLE": "tenants",
            "MODELS_TABLE": "models",
            "TRAINING_BUCKET": "test-bucket",
        })
        env.start()
        self.addCleanup(env.stop)

        self.tenants = MagicMock()
        self.models = MagicMock()
        self.s3 = MagicMock()
        resource = patch("src.delete_worker.boto3.resource")
        resource.start().return_value.Table.side_effect = {
            "tenants": self.tenants,
            "models": self.models,
        }.get
        self.addCleanup(resource.stop)

        client = patch("src.delete_worker.boto3.client", return_value=self.s3)
        client.start()
        self.addCleanup(client.stop)
        self.s3.get_bucket_versioning.return_value = {}
        self.s3.list_objects_v2.return_value = {}
        self.models.query.return_value = {"Items": []}

    def event(self):
        return {"Records": [{"body": json.dumps({"tenant_id": "tenant-1"})}]}

    def test_active_tenant_is_never_deleted(self):
        self.tenants.get_item.return_value = {"Item": {"status": "ACTIVE"}}

        with self.assertRaises(RuntimeError):
            delete_worker.lambda_handler(self.event(), None)

        self.s3.list_objects_v2.assert_not_called()
        self.models.query.assert_not_called()

    def test_inflight_work_blocks_cleanup(self):
        self.tenants.get_item.return_value = {
            "Item": {
                "status": "REVOKED",
                "work_tracking_ready": True,
                "inflight_work": {"op-1": {"kind": "trainer"}},
            }
        }

        with self.assertRaises(RuntimeError):
            delete_worker.lambda_handler(self.event(), None)

        self.s3.list_objects_v2.assert_not_called()
        self.models.query.assert_not_called()

    def test_missing_work_tracking_blocks_cleanup(self):
        self.tenants.get_item.return_value = {"Item": {"status": "REVOKED"}}

        with self.assertRaises(RuntimeError):
            delete_worker.lambda_handler(self.event(), None)

        self.s3.list_objects_v2.assert_not_called()
        self.models.query.assert_not_called()

    def test_completed_cleanup_sets_tombstone(self):
        self.tenants.get_item.return_value = {"Item": {
            "status": "REVOKED", "work_tracking_ready": True, "inflight_work": {}
        }}
        self.s3.list_objects_v2.side_effect = [
            {"Contents": [{"Key": "raw/tenant-1/a.json"}]},
            {},
            {"Contents": [{"Key": "models/tenant-1/v.json"}]},
            {},
        ]
        self.s3.delete_objects.return_value = {}
        self.models.query.side_effect = [
            {"Items": [{"version": "v1"}],
             "LastEvaluatedKey": {"tenant_id": "tenant-1", "version": "v1"}},
            {"Items": [{"version": "v2"}]},
        ]

        delete_worker.lambda_handler(self.event(), None)

        self.assertEqual(self.s3.delete_objects.call_count, 2)
        self.assertEqual(self.models.query.call_count, 2)
        self.assertTrue(self.models.query.call_args.kwargs["ConsistentRead"])
        batch = self.models.batch_writer.return_value.__enter__.return_value
        self.assertEqual(batch.delete_item.call_count, 2)
        update = self.tenants.update_item.call_args.kwargs
        self.assertEqual(update["ExpressionAttributeValues"][":deleted"], "DELETED")
        self.assertIn("size(#work) = :zero", update["ConditionExpression"])

    def test_versioned_bucket_is_not_marked_deleted(self):
        self.tenants.get_item.return_value = {"Item": {
            "status": "REVOKED", "work_tracking_ready": True, "inflight_work": {}
        }}
        self.s3.get_bucket_versioning.return_value = {"Status": "Suspended"}

        with self.assertRaises(RuntimeError):
            delete_worker.lambda_handler(self.event(), None)

        self.s3.list_objects_v2.assert_not_called()
        self.tenants.update_item.assert_not_called()

    def test_partial_s3_failure_is_not_marked_deleted(self):
        self.tenants.get_item.return_value = {"Item": {
            "status": "REVOKED", "work_tracking_ready": True, "inflight_work": {}
        }}
        self.s3.list_objects_v2.return_value = {
            "Contents": [{"Key": "raw/tenant-1/a.json"}]
        }
        self.s3.delete_objects.return_value = {"Errors": [{"Code": "AccessDenied"}]}

        with self.assertRaises(RuntimeError):
            delete_worker.lambda_handler(self.event(), None)

        self.tenants.update_item.assert_not_called()

    def test_duplicate_completion_does_not_fail(self):
        self.tenants.get_item.side_effect = [
            {"Item": {"status": "REVOKED", "work_tracking_ready": True,
                      "inflight_work": {}}},
            {"Item": {"status": "DELETED"}},
        ]
        self.tenants.update_item.side_effect = ClientError({
            "Error": {"Code": "ConditionalCheckFailedException"}
        }, "UpdateItem")

        delete_worker.lambda_handler(self.event(), None)

        self.assertEqual(self.tenants.get_item.call_count, 2)


if __name__ == "__main__":
    unittest.main()