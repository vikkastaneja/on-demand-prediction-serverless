import unittest
from unittest.mock import Mock

import boto3
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from src.work_tracking import TenantNotActive, tracked_work


class WorkTrackingTests(unittest.TestCase):
    def setUp(self):
        self.table = Mock()

    def test_successful_work_acquires_and_releases_same_operation(self):
        with tracked_work(self.table, "tenant-1", "ingest", "req-1", "raw/tenant-1/job"):
            self.assertEqual(self.table.update_item.call_count, 1)

        calls = self.table.update_item.call_args_list
        self.assertEqual(len(calls), 2)
        acquire = calls[0].kwargs
        release = calls[1].kwargs
        self.assertEqual(
            acquire["ExpressionAttributeNames"]["#operation"],
            release["ExpressionAttributeNames"]["#operation"],
        )
        self.assertIn("#status = :active", acquire["ConditionExpression"])
        self.assertIn("#ready = :ready", acquire["ConditionExpression"])
        self.assertIn("attribute_exists", release["ConditionExpression"])
        operation = acquire["ExpressionAttributeValues"][":operation"]
        self.assertEqual(operation["request_id"], "req-1")
        self.assertEqual(operation["target_key"], "raw/tenant-1/job")

    def test_failed_work_keeps_operation_for_manual_recovery(self):
        with self.assertRaises(RuntimeError):
            with tracked_work(self.table, "tenant-1", "trainer", "req-1", "models/tenant-1/v"):
                raise RuntimeError("Uncertain S3 write")
        self.assertEqual(self.table.update_item.call_count, 1)

    def test_revocation_prevents_new_work(self):
        self.table.update_item.side_effect = ClientError({
            "Error": {"Code": "ConditionalCheckFailedException"}
        }, "UpdateItem")
        self.table.get_item.return_value = {"Item": {"status": "REVOKED"}}

        with self.assertRaises(TenantNotActive):
            with tracked_work(self.table, "tenant-1", "ingest", "req-1", "raw/tenant-1/job"):
                self.fail("revoked tenant admitted")
        self.table.get_item.assert_called_once_with(
            Key={"tenant_id": "tenant-1"}, ConsistentRead=True
        )

    def test_unprepared_active_tenant_fails_closed(self):
        self.table.update_item.side_effect = ClientError({
            "Error": {"Code": "ConditionalCheckFailedException"}
        }, "UpdateItem")
        self.table.get_item.return_value = {"Item": {"status": "ACTIVE"}}

        with self.assertRaises(RuntimeError):
            with tracked_work(self.table, "tenant-1", "trainer", "req-1", "models/tenant-1/v"):
                self.fail("unprepared tenant admitted")

    def test_dynamodb_failure_is_surfaced(self):
        self.table.update_item.side_effect = ClientError({
            "Error": {"Code": "AccessDeniedException"}
        }, "UpdateItem")
        with self.assertRaises(ClientError):
            with tracked_work(self.table, "tenant-1", "ingest", "req-1", "raw/tenant-1/job"):
                self.fail("failed operation admitted")

    def test_update_parameters_match_dynamodb_api(self):
        resource = boto3.resource(
            "dynamodb", region_name="us-west-2",
            aws_access_key_id="test", aws_secret_access_key="test",
        )
        table = resource.Table("tenants")
        with Stubber(resource.meta.client) as stubber:
            stubber.add_response("update_item", {})
            stubber.add_response("update_item", {})
            with tracked_work(table, "tenant-1", "ingest", "req-1", "raw/tenant-1/job"):
                pass
            stubber.assert_no_pending_responses()


if __name__ == "__main__":
    unittest.main()
