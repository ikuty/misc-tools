"""データ型ごとの取得方法と、DB の行への変換。

期間はすべて利用者の現地日付 [first, last) で受け取る。
"""
import re
from datetime import date, datetime, time, timedelta, timezone

from . import db

# --- 時刻 ---------------------------------------------------------------


def camel(data_type: str) -> str:
    head, *rest = data_type.split("-")
    return head + "".join(w.capitalize() for w in rest)


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def fmt(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def midnight_utc(day: date, tz) -> str:
    return fmt(datetime.combine(day, time(), tz))


def seconds(text) -> float:
    """"123s" や "32400s" を秒にする。"""
    return float(str(text).rstrip("s") or 0)


def date_text(d: dict) -> str:
    return f"{d['year']:04d}-{d['month']:02d}-{d['day']:02d}"


def chunks(first: date, last: date, days: int):
    while first < last:
        end = min(first + timedelta(days=days), last)
        yield first, end
        first = end


def snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


# --- 集計(rollUp) --------------------------------------------------------


def _by(items, key_field, value_field, prefix, convert=float):
    return {f"{prefix}_{i[key_field].lower()}": convert(i[value_field]) for i in items}


# データ型: (1回に取れる日数, 指標名の一覧, 集計値 -> {指標名: 値})
ROLLUPS = {
    "steps": (90, ["steps"], lambda v: {"steps": float(v["countSum"])}),
    "distance": (90, ["distance_m"], lambda v: {"distance_m": float(v["millimetersSum"]) / 1000}),
    "total-calories": (14, ["total_kcal"], lambda v: {"total_kcal": float(v["kcalSum"])}),
    "active-energy-burned": (90, ["active_kcal"], lambda v: {"active_kcal": float(v["kcalSum"])}),
    "floors": (90, ["floors"], lambda v: {"floors": float(v["countSum"])}),
    "active-minutes": (
        14, ["active_minutes_light", "active_minutes_moderate", "active_minutes_vigorous"],
        lambda v: _by(v.get("activeMinutesRollupByActivityLevel", []),
                      "activityLevel", "activeMinutesSum", "active_minutes")),
    "active-zone-minutes": (
        90, ["active_zone_minutes_fat_burn", "active_zone_minutes_cardio", "active_zone_minutes_peak"],
        lambda v: {f"active_zone_minutes_{snake(k[len('sumIn'):-len('HeartZone')])}": float(x)
                   for k, x in v.items()}),
    "time-in-heart-rate-zone": (
        90, [f"heart_zone_seconds_{z}" for z in ("light", "moderate", "vigorous", "peak")],
        lambda v: _by(v.get("timeInHeartRateZones", []), "heartRateZone", "duration",
                      "heart_zone_seconds", seconds)),
    "sedentary-period": (90, ["sedentary_seconds"],
                         lambda v: {"sedentary_seconds": seconds(v["durationSum"])}),
    "swim-lengths-data": (90, ["swim_strokes"],
                          lambda v: {"swim_strokes": float(v["strokeCountSum"])}),
    "altitude": (90, ["altitude_gain_m"],
                 lambda v: {"altitude_gain_m": float(v["gainMillimetersSum"]) / 1000}),
    "heart-rate": (
        14, ["heart_rate_avg", "heart_rate_min", "heart_rate_max"],
        lambda v: {f"heart_rate_{k[len('beatsPerMinute'):].lower()}": float(x) for k, x in v.items()}),
}


def sync_rollup(client, con, tz, data_type, first, last):
    days, metrics, convert = ROLLUPS[data_type]
    key = camel(data_type)
    hourly, daily = [], []
    for a, b in chunks(first, last, days):
        body = {"range": {"startTime": midnight_utc(a, tz), "endTime": midnight_utc(b, tz)},
                "windowSize": "3600s", "pageSize": 10000}
        for p in client.rollup(data_type, "rollUp", body):
            start = fmt(parse_time(p["startTime"]))
            hourly += [(m, start, x) for m, x in convert(p.get(key, {})).items()]
        civil = lambda d: {"date": {"year": d.year, "month": d.month, "day": d.day}}
        body = {"range": {"start": civil(a), "end": civil(b)}, "pageSize": days}
        for p in client.rollup(data_type, "dailyRollUp", body):
            day = date_text(p["civilStartTime"]["date"])
            daily += [(m, day, x) for m, x in convert(p.get(key, {})).items()]
    with con:
        db.replace_series(con, "hourly", "start_utc", metrics,
                          midnight_utc(first, tz), midnight_utc(last, tz), hourly)
        db.replace_series(con, "daily", "date", metrics, first.isoformat(), last.isoformat(), daily)


# --- 活動レベル(集計 API が使えないので手元で集計) -------------------------

ACTIVITY_LEVELS = ["sedentary", "lightly_active", "moderately_active", "very_active"]


def sync_activity_level(client, con, tz, data_type, first, last):
    lo, hi = parse_time(midnight_utc(first, tz)), parse_time(midnight_utc(last, tz))
    hourly, daily, seen = {}, {}, set()
    levels = set(ACTIVITY_LEVELS)
    # 期間の前日から始まって境界をまたぐ区間も拾う
    for a, b in chunks(first - timedelta(days=1), last, 30):
        f = (f'activity_level.interval.start_time >= "{midnight_utc(a, tz)}" AND '
             f'activity_level.interval.start_time < "{midnight_utc(b, tz)}"')
        for p in client.reconcile_or_list(data_type, "reconcile", f, 10000):
            v = p["activityLevel"]
            level = v["activityLevelType"].lower()
            levels.add(level)
            start, end = parse_time(v["interval"]["startTime"]), parse_time(v["interval"]["endTime"])
            if (start, level) in seen:
                continue
            seen.add((start, level))
            t, end = max(start, lo), min(end, hi)
            while t < end:  # 時間の境界をまたぐ区間は分けて足す
                hour = t.replace(minute=0, second=0, microsecond=0)
                stop = min(end, hour + timedelta(hours=1))
                minutes = (stop - t).total_seconds() / 60
                metric = f"activity_level_minutes_{level}"
                day = t.astimezone(tz).date().isoformat()
                hourly[metric, fmt(hour)] = hourly.get((metric, fmt(hour)), 0) + minutes
                daily[metric, day] = daily.get((metric, day), 0) + minutes
                t = stop
    metrics = [f"activity_level_minutes_{x}" for x in sorted(levels)]
    with con:
        db.replace_series(con, "hourly", "start_utc", metrics, fmt(lo), fmt(hi),
                          [(m, t, x) for (m, t), x in hourly.items()])
        db.replace_series(con, "daily", "date", metrics, first.isoformat(), last.isoformat(),
                          [(m, d, x) for (m, d), x in daily.items()])


# --- 日ごとの値 -----------------------------------------------------------


def _fields(mapping):
    return lambda v: {name: float(v[key]) for key, name in mapping.items() if key in v}


HEART_ZONES = ("light", "moderate", "vigorous", "peak")

DAILY = {
    "daily-resting-heart-rate": (["resting_heart_rate"], _fields({"beatsPerMinute": "resting_heart_rate"})),
    "daily-heart-rate-zones": (
        [f"heart_zone_{z}_{b}_bpm" for z in HEART_ZONES for b in ("min", "max")],
        lambda v: {f"heart_zone_{z['heartRateZoneType'].lower()}_{b}_bpm": float(z[f"{b}BeatsPerMinute"])
                   for z in v.get("heartRateZones", []) for b in ("min", "max")}),
    "daily-heart-rate-variability": (
        ["hrv_ms", "hrv_deep_sleep_rmssd_ms"],
        _fields({"averageHeartRateVariabilityMilliseconds": "hrv_ms",
                 "deepSleepRootMeanSquareOfSuccessiveDifferencesMilliseconds": "hrv_deep_sleep_rmssd_ms"})),
    "daily-oxygen-saturation": (
        ["spo2_avg", "spo2_lower", "spo2_upper"],
        _fields({"averagePercentage": "spo2_avg", "lowerBoundPercentage": "spo2_lower",
                 "upperBoundPercentage": "spo2_upper"})),
    "daily-respiratory-rate": (["respiratory_rate"], _fields({"breathsPerMinute": "respiratory_rate"})),
    "daily-sleep-temperature-derivations": (
        ["skin_temperature_c", "skin_temperature_baseline_c"],
        _fields({"nightlyTemperatureCelsius": "skin_temperature_c",
                 "baselineTemperatureCelsius": "skin_temperature_baseline_c"})),
}


def sync_daily(client, con, tz, data_type, first, last):
    metrics, convert = DAILY[data_type]
    name = data_type.replace("-", "_")
    rows = []
    for a, b in chunks(first, last, 365):
        f = f'{name}.date >= "{a}" AND {name}.date < "{b}"'
        for p in client.reconcile_or_list(data_type, "reconcile", f, 1000):
            v = p[camel(data_type)]
            day = date_text(v["date"])
            rows += [(m, day, x) for m, x in convert(v).items()]
    with con:
        db.replace_series(con, "daily", "date", metrics, first.isoformat(), last.isoformat(), rows)


# --- 1件ごとの記録 --------------------------------------------------------

# データ型: (絞り込みに使う項目, 置き換える列, ページサイズ)
# 列が local_date の型は現地時刻で、それ以外は UTC で絞り込む
RECORDS = {
    "sleep": ("interval.end_time", "end_utc", 25),
    "exercise": ("interval.civil_start_time", "local_date", 25),
    "weight": ("sample_time.physical_time", "start_utc", 1000),
    "body-fat": ("sample_time.physical_time", "start_utc", 1000),
    "nutrition-log": ("interval.civil_start_time", "local_date", 1000),
    "respiratory-rate-sleep-summary": ("sample_time.physical_time", "start_utc", 1000),
}
# reconcile は同じ時刻の記録を1件にまとめるため、同時刻に複数件ある型は list で取る
LIST_TYPES = {"nutrition-log"}


def to_record(point, data_type, tz):
    v = point[camel(data_type)]
    if "sampleTime" in v:
        start = end = parse_time(v["sampleTime"]["physicalTime"])
        offset = v["sampleTime"].get("utcOffset")
    else:
        start, end = parse_time(v["interval"]["startTime"]), parse_time(v["interval"]["endTime"])
        offset = v["interval"].get("startUtcOffset")
    zone = timezone(timedelta(seconds=seconds(offset))) if offset else tz
    name = point.get("dataPointName") or point.get("name") or ""
    return {
        # ID が空で ".../dataPoints/" だけが返る型があるので、その場合は開始時刻で区別する
        "id": name if name and not name.endswith("/") else fmt(start),
        "start_utc": fmt(start),
        "end_utc": fmt(end),
        "local_date": start.astimezone(zone).date().isoformat(),
        "data": v,
    }


def sync_records(client, con, tz, data_type, first, last):
    field, column, page_size = RECORDS[data_type]
    name = data_type.replace("-", "_")
    bound = (lambda d: d.isoformat()) if column == "local_date" else (lambda d: midnight_utc(d, tz))
    rows = {}
    for a, b in chunks(first, last, 365):
        f = f'{name}.{field} >= "{bound(a)}" AND {name}.{field} < "{bound(b)}"'
        for p in client.reconcile_or_list(data_type, "list" if data_type in LIST_TYPES else "reconcile", f, page_size):
            record = to_record(p, data_type, tz)
            rows[record["id"]] = record
    with con:
        db.replace_records(con, data_type, column, bound(first), bound(last), rows.values())


def all_types() -> dict:
    """データ型 -> 同期する関数。"""
    return {
        **{t: sync_rollup for t in ROLLUPS},
        "activity-level": sync_activity_level,
        **{t: sync_daily for t in DAILY},
        **{t: sync_records for t in RECORDS},
    }
