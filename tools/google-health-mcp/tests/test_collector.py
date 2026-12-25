import tempfile
import unittest
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from google_health_mcp import collector, db, sources
from google_health_mcp.api import ApiError

TZ = ZoneInfo("Asia/Tokyo")


class FakeClient:
    def __init__(self, rollups=None, points=None, error=None):
        self.rollups, self.points, self.error = rollups or {}, points or [], error

    def rollup(self, data_type, method, body):
        if self.error:
            raise self.error
        yield from self.rollups.get(method, [])

    def reconcile_or_list(self, data_type, method, filter_text, page_size):
        if self.error:
            raise self.error
        yield from self.points


class CollectorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = db.connect(Path(tmp.name) / "health.db")
        self.addCleanup(self.con.close)

    def rows(self, sql):
        return self.con.execute(sql).fetchall()

    def test_rollup_replaces_only_the_window(self):
        self.con.execute("INSERT INTO daily VALUES ('steps','2026-01-01',1), ('steps','2026-01-10',2)")
        client = FakeClient(rollups={
            "rollUp": [{"startTime": "2026-01-09T15:00:00Z", "steps": {"countSum": "5"}}],
            "dailyRollUp": [],
        })
        sources.sync_rollup(client, self.con, TZ, "steps", date(2026, 1, 10), date(2026, 1, 11))
        self.assertEqual(self.rows("SELECT * FROM daily"), [("steps", "2026-01-01", 1.0)])
        self.assertEqual(self.rows("SELECT * FROM hourly"), [("steps", "2026-01-09T15:00:00Z", 5.0)])

    def test_rollup_value_names_match_metric_list(self):
        samples = {
            "active-zone-minutes": {"sumInFatBurnHeartZone": "1", "sumInCardioHeartZone": "2",
                                    "sumInPeakHeartZone": "3"},
            "heart-rate": {"beatsPerMinuteAvg": 1, "beatsPerMinuteMin": 1, "beatsPerMinuteMax": 1},
            "active-minutes": {"activeMinutesRollupByActivityLevel": [
                {"activityLevel": x, "activeMinutesSum": "1"} for x in ("LIGHT", "MODERATE", "VIGOROUS")]},
        }
        for data_type, value in samples.items():
            _, metrics, convert = sources.ROLLUPS[data_type]
            self.assertEqual(set(convert(value)), set(metrics), data_type)

    def test_activity_level_splits_across_hours(self):
        point = {"activityLevel": {"activityLevelType": "SEDENTARY", "interval": {
            "startTime": "2026-01-09T15:50:00Z", "endTime": "2026-01-09T16:20:00Z"}}}
        sources.sync_activity_level(FakeClient(points=[point]), self.con, TZ, "activity-level",
                                    date(2026, 1, 10), date(2026, 1, 11))
        self.assertEqual(self.rows("SELECT start_utc, value FROM hourly ORDER BY 1"),
                         [("2026-01-09T15:00:00Z", 10.0), ("2026-01-09T16:00:00Z", 20.0)])
        self.assertEqual(self.rows("SELECT date, value FROM daily"), [("2026-01-10", 30.0)])

    def test_record_uses_local_date_and_is_not_duplicated(self):
        point = {"dataPointName": "a", "weight": {
            "sampleTime": {"physicalTime": "2026-01-09T20:00:00Z", "utcOffset": "32400s"},
            "weightGrams": 60000}}
        for _ in range(2):
            sources.sync_records(FakeClient(points=[point]), self.con, TZ, "weight",
                                 date(2026, 1, 10), date(2026, 1, 11))
        self.assertEqual(self.rows("SELECT id, local_date FROM records"), [("a", "2026-01-10")])

    def test_records_with_empty_id_are_kept_apart(self):
        points = [{"dataPointName": "users/1/dataTypes/weight/dataPoints/", "weight": {
            "sampleTime": {"physicalTime": f"2026-01-09T{h}:00:00Z"}}} for h in (20, 21)]
        sources.sync_records(FakeClient(points=points), self.con, TZ, "weight",
                             date(2026, 1, 10), date(2026, 1, 11))
        self.assertEqual(len(self.rows("SELECT * FROM records")), 2)

    def test_failure_keeps_existing_data_and_records_the_error(self):
        self.con.execute("INSERT INTO daily VALUES ('steps','2026-01-01',1)")
        self.con.commit()
        client = FakeClient(error=ApiError("boom"))
        with self.assertLogs("collector", "ERROR"):
            ok = collector.run_full_refresh(client, self.con, TZ, ["steps"], [date(2026, 1, 1)])
        self.assertFalse(ok)
        self.assertEqual(len(self.rows("SELECT * FROM daily")), 1)
        self.assertIn("boom", self.rows("SELECT last_error FROM sync_state")[0][0])

    def test_full_refresh_goes_newest_month_first_across_all_types(self):
        calls = []

        class Recorder(FakeClient):
            def rollup(self, data_type, method, body):
                if method == "dailyRollUp":
                    calls.append((body["range"]["start"]["date"]["month"], data_type))
                return iter([])

        with self.assertLogs("collector", "INFO"):
            collector.run_full_refresh(Recorder(), self.con, TZ, ["steps", "floors"],
                                       [date(2025, 1, 1), date(2025, 2, 1)])
        self.assertEqual(calls, [(2, "steps"), (2, "floors"), (1, "steps"), (1, "floors")])
        self.assertEqual(self.rows("SELECT * FROM sync_state"), [])

    def test_window(self):
        today = date(2026, 1, 31)
        self.assertEqual(collector.window_start("steps", today, None, TZ), date(2026, 1, 29))
        self.assertEqual(collector.window_start("weight", today, None, TZ), date(2026, 1, 2))
        self.assertEqual(collector.window_start("steps", today, "2026-01-20T00:00:00Z", TZ),
                         date(2026, 1, 20))


if __name__ == "__main__":
    unittest.main()
