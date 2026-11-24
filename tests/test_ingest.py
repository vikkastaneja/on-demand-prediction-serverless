import json
import os
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from botocore.exceptions import ClientError
from src import ingest

class IngestTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "TENANTS_TABLE": "tenants",
            "TRAINING_BUCKET": "test-bucket",
            "TRAINING_QUEUE_URL": "test-queue-url",
        })

        self.addCleanup(env.stop)
        env.start()

        resource = patch("src.ingest.boto3.resource")
        self.addCleanup(resource.stop)
        self.table = resource.start().return_value.Table.return_value

        self.s3 = Mock()
        self.sqs = Mock()

        client = patch("src.ingest.boto3.client")
        self.addCleanup(client.stop)
        self.client = client.start()
        self.client.side_effect = lambda service: {
            "s3": self.s3,
            "sqs": self.sqs,
        }[service]

    def event(self):
        return {"body": json.dumps({
            "tenant_id": "tenant-1",
            "data": [{"x": 1, "y": 2}, {"x": 2, "y": 4}],
        })}

    def test_active_tenant_stores_data_and_queues_job(self):
        self.table.get_item.return_value = {"Item": {"status": "ACTIVE"}}

        result = ingest.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))

        self.assertEqual(result["statusCode"], 202)
        self.table.get_item.assert_called_once_with(
            Key={"tenant_id": "tenant-1"}, ConsistentRead=True
        )

        stored = self.s3.put_object.call_args.kwargs
        message = json.loads(self.sqs.send_message.call_args.kwargs["MessageBody"])
        self.assertEqual(stored["Bucket"], "test-bucket")
        self.assertTrue(stored["Key"].startswith("raw/tenant-1/"))
        self.assertEqual(json.loads(stored["Body"]), json.loads(self.event()["body"])["data"])
        self.assertEqual(message["tenant_id"], "tenant-1")
        self.assertEqual(message["s3_key"], stored["Key"])
        self.assertEqual(self.sqs.send_message.call_args.kwargs["QueueUrl"], "test-queue-url")
        self.assertEqual(self.table.update_item.call_count, 2)

    def test_unknown_and_revoked_tenants_do_not_queue(self):
        for item, expected in ((None, 404), ({"status": "REVOKED"}, 403), ({"status": "DELETED"}, 403),):
            with self.subTest(expected=expected):
                self.table.get_item.return_value = {"Item": item}
                result = ingest.lambda_handler(self.event(), None)
                self.assertEqual(result["statusCode"], expected)
                self.client.assert_not_called()

    def test_invalid_requests_do_not_access_aws(self):
        events = [
            {"body": "not json"},
            {"body": "{}"},
            {"body": json.dumps({"tenant_id": "a/b", "data": [1]})},
            {"body": json.dumps({"tenant_id": "tenant-1", "data": []})},
        ]

        for event in events:
            with self.subTest(event=event):
                self.assertEqual(ingest.lambda_handler(event, None)["statusCode"], 400)

        self.table.get_item.assert_not_called()
        self.client.assert_not_called()

    def test_queue_failure_is_not_reported_as_success(self):
        self.table.get_item.return_value = {"Item": {"status": "ACTIVE"}}
        self.sqs.send_message.side_effect = RuntimeError("Queue unavailable")

        with self.assertRaises(RuntimeError):
            ingest.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))

        self.s3.put_object.assert_called_once()
        self.assertEqual(self.table.update_item.call_count, 1)

    def test_revocation_between_read_and_admission_blocks_write(self):
        self.table.get_item.side_effect = [
            {"Item": {"status": "ACTIVE"}},
            {"Item": {"status": "REVOKED"}},
        ]
        self.table.update_item.side_effect = ClientError({
            "Error": {"Code": "ConditionalCheckFailedException"}
        }, "UpdateItem")

        result = ingest.lambda_handler(
            self.event(), SimpleNamespace(aws_request_id="test")
        )

        self.assertEqual(result["statusCode"], 403)
        self.client.assert_not_called()

if __name__ == "__main_":
    unittest.main()