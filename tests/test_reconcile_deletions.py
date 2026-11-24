import contextlib
import io
import sys
import unittest
from unittest.mock import Mock, patch

from scripts import reconcile_deletions


class ReconcileDeletionTests(unittest.TestCase):
    def setUp(self):
        self.table = Mock()
        self.queue = Mock()
        resource = patch("scripts.reconcile_deletions.boto3.resource")
        resource.start().return_value.Table.return_value = self.table
        self.addCleanup(resource.stop)
        client = patch("scripts.reconcile_deletions.boto3.client", return_value=self.queue)
        client.start()
        self.addCleanup(client.stop)

    def run_script(self, *args):
        with patch.object(sys, "argv", ["reconcile_deletions.py", "tenant-1",
                                        "--region", "us-west-2", *args]):
            with contextlib.redirect_stdout(io.StringIO()):
                reconcile_deletions.main()

    def test_quiescent_revoked_tenant_can_be_requeued(self):
        self.table.get_item.return_value = {"Item": {
            "status": "REVOKED", "work_tracking_ready": True, "inflight_work": {}
        }}
        self.run_script("--queue-url", "test-queue")
        self.queue.send_message.assert_called_once_with(
            QueueUrl="test-queue", MessageBody='{"tenant_id": "tenant-1"}'
        )

    def test_outstanding_work_cannot_be_requeued(self):
        self.table.get_item.return_value = {"Item": {
            "status": "REVOKED", "work_tracking_ready": True,
            "inflight_work": {"op-1": {"kind": "trainer"}},
        }}
        with self.assertRaises(SystemExit):
            self.run_script("--queue-url", "test-queue")
        self.queue.send_message.assert_not_called()

    def test_inspection_does_not_send_messages(self):
        self.table.get_item.return_value = {"Item": {"status": "REVOKED"}}
        self.run_script()
        self.queue.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
