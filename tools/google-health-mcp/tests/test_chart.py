import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from google_health_mcp import chart, db

TZ = ZoneInfo("Asia/Tokyo")
SVG = "{http://www.w3.org/2000/svg}"


class ChartTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = db.connect(Path(tmp.name) / "health.db")
        self.addCleanup(self.con.close)
        for day in ("2026-01-01", "2026-01-02", "2026-01-03"):
            self.con.execute("INSERT INTO daily VALUES ('total_kcal', ?, 2400), ('active_kcal', ?, 600)", (day, day))
        pfc = [{"nutrient": "PROTEIN", "quantity": {"grams": 100}}]
        full = {"energy": {"kcal": 2000}, "totalFat": {"grams": 50}, "totalCarbohydrate": {"grams": 250},
                "nutrients": pfc}
        rows = [{"id": day, "start_utc": day, "end_utc": day, "local_date": day, "data": data}
                for day, data in (("2026-01-01", full), ("2026-01-02", {"energy": {"kcal": 400}}))]
        db.replace_records(self.con, "nutrition-log", "local_date", "9999", "9999", rows)
        for data_type, data in (("weight", {"weightGrams": 80000}), ("body-fat", {"percentage": 25})):
            db.replace_records(self.con, data_type, "local_date", "9999", "9999", [
                {"id": data_type, "start_utc": "2026-01-02", "end_utc": "2026-01-02",
                 "local_date": "2026-01-02", "data": data}])

    def series(self):
        return chart.series(self.con, TZ, date(2026, 1, 1), date(2026, 1, 4), date(2026, 1, 3))

    def test_each_meal_record_is_divided_by_a_wave(self):
        meals = [{"id": str(i), "start_utc": "2026-01-01", "end_utc": "2026-01-01", "local_date": "2026-01-01",
                  "data": {"energy": {"kcal": kcal}}} for i, kcal in enumerate((300, 500, 700))]
        db.replace_records(self.con, "nutrition-log", "local_date", "0000", "9999", meals)
        rows = self.series()
        self.assertEqual(rows[0]["meals"], [300, 500, 700])
        svg = ET.fromstring(chart.render(rows, None))
        self.assertEqual(len(svg.findall(f"{SVG}path")), 2)

    def test_balance_only_for_complete_past_days(self):
        rows = self.series()
        self.assertEqual([r["balance"] for r in rows], [400, None, None, None])
        self.assertIsNone(rows[0]["basal"])  # 測定前の日は分けない
        self.assertEqual((rows[1]["basal"], rows[1]["other"]), (1666, 734))  # 370 + 21.6 × 60kg
        self.assertIsNone(rows[3]["total"])

    def test_bmr_is_capped_by_the_total(self):
        self.con.execute("UPDATE daily SET value = 1000 WHERE metric = 'total_kcal' AND date = '2026-01-03'")
        today = self.series()[2]
        self.assertEqual((today["basal"], today["other"]), (1000, 0))

    def test_axes_share_zero_and_hold_every_value(self):
        left_step, right_step, up, down = chart.axes(self.series(), 350)
        self.assertGreaterEqual(left_step * up, 2400)
        self.assertGreaterEqual(left_step * down, 2000)
        self.assertGreaterEqual(right_step * up, 400)

    def test_svg_is_well_formed(self):
        root = ET.fromstring(chart.render(self.series(), 350))
        self.assertEqual(root.tag, f"{SVG}svg")
        self.assertEqual(len(root.findall(f"{SVG}circle")), 1)
        dashed = [e for e in root.findall(f"{SVG}line") if e.get("stroke-dasharray")]
        self.assertEqual(len(dashed), 2)  # 目標の線と凡例

    def test_svg_suits_light_and_dark_themes(self):
        root = ET.fromstring(chart.render(self.series(), 350))
        self.assertIsNone(root.get("width"))  # 大きさは viewBox だけで決める
        self.assertIsNone(root.get("height"))
        self.assertTrue(root.get("viewBox"))
        self.assertNotIn("#fff", [e.get("fill") for e in root.iter(f"{SVG}rect")])  # 背景を塗らない
        for e in root.iter(f"{SVG}text"):  # テーマが色を付けるか、自分で色を持つ
            self.assertTrue(e.get("class") in ("t", "ts", "th") or e.get("fill"), e.text)

    def test_empty_period_still_renders(self):
        rows = chart.series(self.con, TZ, date(2025, 1, 1), date(2025, 1, 2), date(2026, 1, 3))
        ET.fromstring(chart.render(rows, None))


if __name__ == "__main__":
    unittest.main()
