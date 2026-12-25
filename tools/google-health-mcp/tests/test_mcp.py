import tempfile
import unittest
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from google_health_mcp import db, goals, queries

TZ = ZoneInfo("Asia/Tokyo")
GOAL = {"start_date": "2026-01-01", "weight": {"target_kg": 70, "deadline": "2026-04-11"},
        "daily": {"burn_kcal": {"min": 2400}, "intake_kcal": {"max": 2000}, "protein_g": {"min": 100}}}


def record(day, data, hour="03:00:00"):
    t = f"{day}T{hour}Z"
    return {"id": f"{t}-{len(str(data))}-{data}", "start_utc": t, "end_utc": t, "local_date": day, "data": data}


class McpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = db.connect(Path(tmp.name) / "health.db")
        self.addCleanup(self.con.close)

    def add(self, data_type, *rows):
        db.replace_records(self.con, data_type, "local_date", "9999", "9999", rows)

    def daily(self, metric, day, value):
        self.con.execute("INSERT INTO daily VALUES (?, ?, ?)", (metric, day, value))

    def status(self, day="2026-01-10", today="2026-01-12"):
        return goals.get_goal_status(self.con, TZ, GOAL, date.fromisoformat(day), date.fromisoformat(today))

    def test_missing_meals_are_unknown_not_unmet(self):
        result = self.status()["daily"]
        self.assertEqual(result["protein_g"]["status"], goals.UNKNOWN)
        self.assertEqual(result["burn_kcal"]["status"], goals.UNKNOWN)

    def test_partial_meals_judge_only_what_is_certain(self):
        self.add("nutrition-log", record("2026-01-10", {"energy": {"kcal": 500}}))
        self.assertEqual(self.status()["daily"]["intake_kcal"]["status"], goals.UNKNOWN)
        self.add("nutrition-log", record("2026-01-10", {"energy": {"kcal": 2500}}))
        self.assertEqual(self.status()["daily"]["intake_kcal"]["status"], goals.OVER)

    def test_today_reports_the_remaining_amount(self):
        self.daily("total_kcal", "2026-01-10", 1000)
        burn = self.status(today="2026-01-10")["daily"]["burn_kcal"]
        self.assertEqual((burn["status"], burn["remaining"]), (goals.ONGOING, 1400))

    def test_weight_is_compared_with_the_line_to_the_target(self):
        def weigh(day, grams):
            return record(day, {"weightGrams": grams})

        self.add("weight", weigh("2026-01-01", 80000), weigh("2026-02-20", 76000))
        # 起点80kg→4/11に70kg。2/20は半分の75kgが目安なので未達
        weight = self.status("2026-02-20", "2026-02-21")["weight"]
        self.assertEqual((weight["expected_kg"], weight["status"]), (75.0, goals.UNMET))
        self.assertEqual(self.status("2026-03-01", "2026-03-02")["weight"]["status"], goals.UNKNOWN)

    def test_sleep_counts_on_the_wake_day(self):
        sleep = {"interval": {"startTime": "2026-01-09T14:00:00Z", "startUtcOffset": "32400s",
                              "endTime": "2026-01-09T22:00:00Z", "endUtcOffset": "32400s"},
                 "summary": {"minutesAsleep": "420"}}
        self.add("sleep", record("2026-01-09", sleep))
        values = queries.daily_values(self.con, ["sleep_minutes"], date(2026, 1, 9), date(2026, 1, 10), TZ)
        self.assertEqual(values["sleep_minutes"], {"2026-01-10": 420})

    def test_weekly_average_uses_only_recorded_days(self):
        self.daily("steps", "2026-01-05", 100)
        self.daily("steps", "2026-01-07", 300)
        table = queries.get_daily(self.con, TZ, ["steps"], date(2026, 1, 5), date(2026, 1, 11), "week")
        self.assertEqual(table["rows"], [["2026-01-05", 200, 2]])

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            queries.get_daily(self.con, TZ, ["nope"], date(2026, 1, 1), date(2026, 1, 2))
        with self.assertRaises(ValueError):
            queries.get_daily(self.con, TZ, ["steps"], date(2025, 1, 1), date(2026, 1, 2))


if __name__ == "__main__":
    unittest.main()
