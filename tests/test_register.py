import os
import unittest
from unittest.mock import patch

import botocore.session
from botocore.exceptions import ClientError
from botocore.stub import ANY, Stubber
from src import register


class RegisterTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "MODELS_TABLE": "models",
            "TENANTS_TABLE": "tenants",
        })
        self.addCleanup(env.stop)
        env.start()

        client = patch("src.register.boto3.client")
        self.addCleanup(client.stop)
        self.client = client.start().return_value

    def event(self, key):
        return {"Records": [{
            "eventTime": "2026-11-22T18:00:00Z",
            "s3": {"object": {"key": key}},
        }]}

    def test_registers_model_and_decodes_key(self):
        register.lambda_handler(
            self.event("models/tenant+1/1700000000000-job.json"), None
        )

        self.client.transact_write_items.assert_called_once_with(TransactItems=[
            {"ConditionCheck": {
                "TableName": "tenants",
                "Key": {"tenant_id": {"S": "tenant 1"}},
                "ConditionExpression": "#status = :active",
                "ExpressionAttributeNames": {"#status": "status"},
                "ExpressionAttributeValues": {":active": {"S": "ACTIVE"}},
            }},
            {"Put": {
                "TableName": "models",
                "Item": {
                    "tenant_id": {"S": "tenant 1"},
                    "version": {"S": "1700000000000-job"},
                    "s3_key": {"S": "models/tenant 1/1700000000000-job.json"},
                    "created_at": {"S": "2026-11-22T18:00:00Z"},
                },
            }},
        ])

    def test_rejects_unexpected_key(self):
        with self.assertRaises(ValueError):
            register.lambda_handler(self.event("raw/tenant-1/data.json"), None)
        self.client.transact_write_items.assert_not_called()

    def test_inactive_tenant_is_not_registered(self):
        self.client.transact_write_items.side_effect = ClientError({
            "Error": {"Code": "TransactionCanceledException"},
            "CancellationReasons": [
                {"Code": "ConditionalCheckFailed"}, {"Code": "None"}
            ],
        }, "TransactWriteItems")
        with self.assertLogs("src.register", level="WARNING"):
            register.lambda_handler(self.event("models/tenant-1/version.json"), None)

    def test_inactive_record_does_not_skip_other_records(self):
        error = ClientError({
            "Error": {"Code": "TransactionCanceledException"},
            "CancellationReasons": [
                {"Code": "ConditionalCheckFailed"}, {"Code": "None"}
            ],
        }, "TransactWriteItems")
        self.client.transact_write_items.side_effect = [error, {}]
        event = self.event("models/tenant-1/version.json")
        event["Records"].extend(self.event("models/tenant-2/version.json")["Records"])

        with self.assertLogs("src.register", level="WARNING"):
            register.lambda_handler(event, None)

        self.assertEqual(self.client.transact_write_items.call_count, 2)

    def test_transaction_parameters_match_dynamodb_api(self):
        client = botocore.session.get_session().create_client(
            "dynamodb",
            region_name="us-west-2",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        with Stubber(client) as stubber:
            stubber.add_response(
                "transact_write_items", {}, {"TransactItems": ANY}
            )
            with patch("src.register.boto3.client", return_value=client):
                register.lambda_handler(self.event("models/tenant-1/version.json"), None)
            stubber.assert_no_pending_responses()

    def test_other_transaction_errors_are_not_hidden(self):
        for reasons in (
            [],
            [{"Code": "TransactionConflict"}, {"Code": "None"}],
            [{"Code": "ConditionalCheckFailed"}, {"Code": "ValidationError"}],
        ):
            with self.subTest(reasons=reasons):
                self.client.transact_write_items.side_effect = ClientError({
                    "Error": {"Code": "TransactionCanceledException"},
                    "CancellationReasons": reasons,
                }, "TransactWriteItems")
                with self.assertRaises(ClientError):
                    register.lambda_handler(self.event("models/tenant-1/version.json"), None)


if __name__ == "__main__":
    unittest.main()