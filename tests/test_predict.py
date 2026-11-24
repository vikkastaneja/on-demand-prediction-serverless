import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from src import predict


class PredictTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "TENANTS_TABLE": "tenants",
            "MODELS_TABLE": "models",
            "TRAINING_BUCKET": "test-bucket",
        })
        env.start()
        self.addCleanup(env.stop)

        # Start each test with an empty model cache.
        for name in ("_cached_key", "_cached_model"):
            cache = patch.object(predict, name, None)
            cache.start()
            self.addCleanup(cache.stop)

        self.tenants = Mock()
        self.models = Mock()
        self.s3 = Mock()

        resource = patch("src.predict.boto3.resource")
        self.addCleanup(resource.stop)
        resource.start().return_value.Table.side_effect = {
            "tenants": self.tenants,
            "models": self.models,
        }.get

        client = patch("src.predict.boto3.client", return_value=self.s3)
        client.start()
        self.addCleanup(client.stop)

        self.tenants.get_item.return_value = {"Item": {"status": "ACTIVE"}}
        self.models.query.return_value = {"Items": [{
            "version": "version-1",
            "s3_key": "models/tenant-1/version-1.json",
        }]}
        self.s3.get_object.side_effect = lambda **kwargs: {
            "Body": io.BytesIO(b'{"slope": 1.0, "intercept": 1.0}')
        }

    def event(self, x="5"):
        return {"queryStringParameters": {"tenant_id": "tenant-1", "x": x}}

    def test_active_tenant_gets_prediction(self):
        result = predict.lambda_handler(self.event(), None)

        self.assertEqual(result["statusCode"], 200)
        body = json.loads(result["body"])
        self.assertEqual(body["prediction"], 6.0)
        self.assertEqual(body["version"], "version-1")
        self.s3.get_object.assert_called_once_with(
            Bucket="test-bucket", Key="models/tenant-1/version-1.json"
        )
        self.assertFalse(self.models.query.call_args.kwargs["ScanIndexForward"])
        self.assertEqual(self.models.query.call_args.kwargs["Limit"], 1)

    def test_non_active_or_unknown_tenant_is_rejected(self):
        for item, status in (
            (None, 404),
            ({"status": "REVOKED"}, 403),
            ({"status": "PENDING"}, 403),
        ):
            with self.subTest(item=item):
                self.tenants.get_item.return_value = {"Item": item}
                result = predict.lambda_handler(self.event(), None)
                self.assertEqual(result["statusCode"], status)

        self.models.query.assert_not_called()
        self.s3.get_object.assert_not_called()

    def test_no_model_returns_404(self):
        self.models.query.return_value = {"Items": []}

        result = predict.lambda_handler(self.event(), None)

        self.assertEqual(result["statusCode"], 404)
        self.s3.get_object.assert_not_called()

    def test_invalid_x_is_rejected(self):
        for x in ("bad", "NaN", None):
            with self.subTest(x=x):
                self.assertEqual(
                    predict.lambda_handler(self.event(x), None)["statusCode"], 400
                )

        self.tenants.get_item.assert_not_called()

    def test_warm_cache_is_used_but_tenant_is_checked_again(self):
        predict.lambda_handler(self.event(), None)
        predict.lambda_handler(self.event("10"), None)

        self.assertEqual(self.tenants.get_item.call_count, 2)
        self.assertEqual(self.models.query.call_count, 2)
        self.s3.get_object.assert_called_once()


if __name__ == "__main__":
    unittest.main()