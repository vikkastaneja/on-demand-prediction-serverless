import unittest
import io
import json
import os
from unittest.mock import patch
from types import SimpleNamespace

from botocore.exceptions import ClientError
from src import trainer
from src.trainer import fit_model

class TrainerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "TRAINING_BUCKET": "test-bucket",
            "TENANTS_TABLE": "tenants",
        })
        self.addCleanup(env.stop)
        env.start()

        client = patch("src.trainer.boto3.client")
        self.addCleanup(client.stop)
        self.s3 = client.start().return_value

        resource = patch("src.trainer.boto3.resource")
        self.addCleanup(resource.stop)
        self.tenants = resource.start().return_value.Table.return_value

        data = [{"x": 1, "y": 2}, {"x": 2, "y": 4}]
        self.s3.get_object.side_effect = lambda **kwargs: {
            "Body": io.BytesIO(json.dumps(data).encode("utf-8"))
        }

    def event(self):
        return {
            "Records": [{
                "body": json.dumps({
                    "tenant_id": "tenant-1",
                    "job_id": "job-1",
                    "s3_key": "raw/tenant-1/job-1.json",
                }),
                "attributes": {"SentTimestamp": "1700000000000"},
            }]
        }
    
    def test_fits_a_line(self):
        model = fit_model([{"x": 1, "y": 2}, {"x": 2, "y": 4}])
        self.assertAlmostEqual(model["slope"], 2)
        self.assertAlmostEqual(model["intercept"], 0)

    def test_rejects_identical_x_values(self):
        with self.assertRaises(ValueError):
            fit_model([{"x": 1, "y": 2}, {"x": 1, "y": 4}])

    def test_rejects_invalid_points(self):
        with self.assertRaises(ValueError):
            fit_model([{"x": 1, "y": 2}, {"x": "bad", "y": 4}])

    def test_reads_data_and_saves_model(self):
        trainer.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))

        self.s3.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="raw/tenant-1/job-1.json"
        )
        self.s3.put_object.assert_called_once()
        saved = self.s3.put_object.call_args.kwargs
        self.assertEqual(saved["Bucket"], "test-bucket")
        self.assertEqual(saved["Key"], "models/tenant-1/1700000000000-job-1.json")
        model = json.loads(saved["Body"])
        self.assertAlmostEqual(model["slope"], 2)
        self.assertAlmostEqual(model["intercept"], 0)

    def test_retry_uses_the_same_model_key(self):
        trainer.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))
        trainer.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))

        calls = self.s3.put_object.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].kwargs["Key"], calls[1].kwargs["Key"])

    def test_invalid_training_data_does_not_save_model(self):
        self.s3.get_object.side_effect = None
        self.s3.get_object.return_value = {
            "Body": io.BytesIO(b'[{"x": 1, "y": 2}]')
        }

        with self.assertRaises(ValueError):
            trainer.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))
        self.s3.put_object.assert_not_called()
        self.assertEqual(self.tenants.update_item.call_count, 1)

    def test_revoked_tenant_job_does_not_read_or_write_s3(self):
        self.tenants.update_item.side_effect = ClientError({
            "Error": {"Code": "ConditionalCheckFailedException"}
        }, "UpdateItem")
        self.tenants.get_item.return_value = {"Item": {"status": "REVOKED"}}

        with self.assertLogs("src.trainer", level="WARNING"):
            trainer.lambda_handler(self.event(), SimpleNamespace(aws_request_id="test"))

        self.s3.get_object.assert_not_called()
        self.s3.put_object.assert_not_called()

