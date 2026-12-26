import asyncio
import json
import tempfile
import threading
import time
import unittest
from datetime import timezone
from pathlib import Path
from unittest import mock

from google_health_mcp import collector, db, server, sync_request
from google_health_mcp.config import Config


class SyncRequestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "health.db"
        self.con = db.connect(self.path)
        self.addCleanup(self.con.close)
        self.writer = sync_request.connect(self.path)
        self.addCleanup(self.writer.close)

    def mark_all_synced(self):
        for data_type in sync_request.TYPES:
            db.mark_success(self.con, data_type, db.now_utc())

    def test_pending_request_is_shared(self):
        first = sync_request.submit(self.writer)
        self.assertEqual(sync_request.submit(self.writer), first)
        self.assertEqual(sync_request.pending(self.con), [first])

    def test_no_request_right_after_a_sync(self):
        self.mark_all_synced()
        self.assertIsNone(sync_request.submit(self.writer))

    def test_failed_request_is_not_repeated_at_once(self):
        sync_request.finish(self.con, [sync_request.submit(self.writer)], False)
        self.assertIsNone(sync_request.submit(self.writer))

    def test_collector_serves_only_requested_types(self):
        sync_request.submit(self.writer)
        with mock.patch.object(collector, "run_sync", return_value=True) as run_sync:
            collector.serve_requests(None, self.con, timezone.utc)
            collector.serve_requests(None, self.con, timezone.utc)
        run_sync.assert_called_once_with(None, self.con, timezone.utc, sync_request.TYPES)
        self.assertEqual(sync_request.pending(self.con), [])

    def call_sync_now(self):
        config = Config(self.path.parent, self.path, timezone.utc, 60, self.path.parent / "goals.json")
        result = asyncio.run(server.build_server(config).call_tool("sync_now", {}))
        return json.loads(result.content[0].text)

    def test_tool_waits_for_the_collector(self):
        def serve():
            con = db.connect(self.path)
            try:
                while not sync_request.pending(con):
                    time.sleep(0.05)
                self.assertEqual(len(sync_request.pending(con)), 1)
                for data_type in sync_request.TYPES:
                    db.mark_success(con, data_type, db.now_utc())
                sync_request.finish(con, sync_request.pending(con), True)
            finally:
                con.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        result = self.call_sync_now()
        thread.join(5)
        self.assertEqual(result["status"], "完了")
        self.assertIsNone(result["today"]["intake_kcal"])

    def test_tool_reports_when_the_collector_does_not_answer(self):
        with mock.patch.object(server, "SYNC_WAIT_SECONDS", 0):
            self.assertEqual(self.call_sync_now()["status"], "未完了")


if __name__ == "__main__":
    unittest.main()
