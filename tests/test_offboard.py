import json
import os
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError
from src import offboard


class OffboardTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "TENANTS_TABLE": "tenants",
            "DELETION_QUEUE_URL": "test-queue",
        })
        env.start()
        self.addCleanup(env.stop)

        resource = patch("src.offboard.boto3.resource")
        self.table = resource.start().return_value.Table.return_value
        self.addCleanup(resource.stop)

        client = patch("src.offboard.boto3.client")
        self.sqs = client.start().return_value
        self.addCleanup(client.stop)

    def event(self):
        return {"pathParameters": {"tenant_id": "tenant-1"}}

    def test_revokes_and_queues_deletion(self):
        result = offboard.lambda_handler(self.event(), None)

        self.assertEqual(result["statusCode"], 202)
        update = self.table.update_item.call_args.kwargs
        self.assertEqual(update["Key"], {"tenant_id": "tenant-1"})
        self.assertEqual(update["ConditionExpression"], "#status IN (:active, :revoked)")
        self.assertEqual(update["ExpressionAttributeValues"][":active"], "ACTIVE")
        self.assertEqual(update["ExpressionAttributeValues"][":revoked"], "REVOKED")
        message = json.loads(self.sqs.send_message.call_args.kwargs["MessageBody"])
        self.assertEqual(message, {"tenant_id": "tenant-1"})

    def test_unknown_tenant_is_not_queued(self):
        self.table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
        )
        self.table.get_item.return_value = {}

        result = offboard.lambda_handler(self.event(), None)

        self.assertEqual(result["statusCode"], 404)
        self.sqs.send_message.assert_not_called()

    def test_deleted_tenant_stays_deleted(self):
        self.table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
        )
        self.table.get_item.return_value = {"Item": {"status": "DELETED"}}

        result = offboard.lambda_handler(self.event(), None)

        self.assertEqual(result["statusCode"], 204)
        self.assertEqual(result["body"], "")
        self.table.get_item.assert_called_once_with(
            Key={"tenant_id": "tenant-1"}, ConsistentRead=True
        )
        self.sqs.send_message.assert_not_called()

    def test_unexpected_status_is_surfaced(self):
        self.table.update_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem"
        )
        self.table.get_item.return_value = {"Item": {"status": "PENDING"}}

        with self.assertRaises(RuntimeError):
            offboard.lambda_handler(self.event(), None)
        self.sqs.send_message.assert_not_called()

    def test_queue_failure_is_surfaced(self):
        self.sqs.send_message.side_effect = RuntimeError("Queue unavailable")

        with self.assertRaises(RuntimeError):
            offboard.lambda_handler(self.event(), None)
        self.table.update_item.assert_called_once()

    def test_invalid_tenant_is_rejected(self):
        result = offboard.lambda_handler(
            {"pathParameters": {"tenant_id": "a/b"}}, None
        )

        self.assertEqual(result["statusCode"], 400)
        self.table.update_item.assert_not_called()
        self.sqs.send_message.assert_not_called()