import json
import os
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError
from src import onboard


class OnboardTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"TENANTS_TABLE": "tenants"})
        self.addCleanup(env.stop)
        env.start()

        resource = patch("src.onboard.boto3.resource")
        self.addCleanup(resource.stop)
        self.table = resource.start().return_value.Table.return_value

    def event(self):
        return {"body": json.dumps({
            "tenant_id": "tenant-1",
            "approved_by": "Adam",
        })}

    def existing_tenant(self, status):
        self.table.put_item.side_effect = ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}},
            "PutItem",
        )
        self.table.get_item.return_value = {"Item": {"status": status}}

    def test_new_tenant(self):
        self.assertEqual(onboard.lambda_handler(self.event(), None)["statusCode"], 201)
        self.table.put_item.assert_called_once()
        item = self.table.put_item.call_args.kwargs["Item"]
        self.assertIs(item["work_tracking_ready"], True)
        self.assertEqual(item["inflight_work"], {})

    def test_existing_active_tenant(self):
        self.existing_tenant("ACTIVE")
        self.assertEqual(onboard.lambda_handler(self.event(), None)["statusCode"], 204)

    def test_revoked_tenant(self):
        self.existing_tenant("REVOKED")
        self.assertEqual(onboard.lambda_handler(self.event(), None)["statusCode"], 409)

    def test_invalid_request(self):
        self.assertEqual(onboard.lambda_handler({"body": "{}"}, None)["statusCode"], 400)
        self.table.put_item.assert_not_called()

    def test_unexpected_dynamodb_error_is_not_hidden(self):
        self.table.put_item.side_effect = ClientError(
            {"Error": {"Code": "AccessDeniedException"}},
            "PutItem",
        )
        with self.assertRaises(ClientError):
            onboard.lambda_handler(self.event(), None)

    def test_tenant_id_with_slash_is_rejected(self):
        event = {"body": json.dumps({
            "tenant_id": "a/b",
            "approved_by": "Adam",
        })}
        self.assertEqual(onboard.lambda_handler(event, None)["statusCode"], 400)
        self.table.put_item.assert_not_called()

    def test_deleted_tenant_cannot_reonboard(self):
        self.existing_tenant("DELETED")
        result = onboard.lambda_handler(self.event(), None)
        self.assertEqual(result["statusCode"], 409)

if __name__ == "__main__":
    unittest.main()