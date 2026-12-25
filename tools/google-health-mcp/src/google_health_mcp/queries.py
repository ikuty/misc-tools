"""MCP のツールが返す内容を SQLite から組み立てる。MCP には依存しない。"""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .sources import midnight_utc, parse_time, seconds

# 利用者に見せる指標名 -> daily テーブルの指標名
DAILY_METRICS = {m: m for m in (
    "steps", "distance_m", "floors", "swim_strokes", "altitude_gain_m", "sedentary_seconds",
    "active_minutes_light", "active_minutes_moderate", "active_minutes_vigorous",
    "active_zone_minutes_fat_burn", "active_zone_minutes_cardio", "active_zone_minutes_peak",
    "heart_zone_seconds_light", "heart_zone_seconds_moderate", "heart_zone_seconds_vigorous",
    "heart_zone_seconds_peak", "heart_rate_avg", "heart_rate_min", "heart_rate_max",
    "resting_heart_rate", "hrv_ms", "spo2_avg", "respiratory_rate", "skin_temperature_c")}
DAILY_METRICS.update({"burn_kcal": "total_kcal", "active_burn_kcal": "active_kcal"})
NUTRITION_METRICS = ("intake_kcal", "protein_g", "fat_g", "carb_g")
SLEEP_METRICS = ("sleep_minutes",)
BODY_METRICS = {"weight_kg": ("weight", "weightGrams", 0.001), "body_fat_pct": ("body-fat", "percentage", 1)}
EXERCISE_METRICS = ("exercise_minutes", "exercise_count")
ALL_METRICS = [*DAILY_METRICS, *NUTRITION_METRICS, "balance_kcal", *SLEEP_METRICS, *BODY_METRICS,
               *EXERCISE_METRICS]

MAX_DAYS = {"day": 92, "week": 750, "month": 4100}


def connect(path) -> sqlite3.Connection:
    """書き込みを禁止して開く。WAL の DB は読み取り専用モードだと開けないことがあるため。"""
    con = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=30)
    con.execute("PRAGMA query_only=1")
    return con


def days_between(start: date, end: date):
    while start <= end:
        yield start
        start += timedelta(days=1)


def check_range(start: date, end: date, limit: int):
    if end < start:
        raise ValueError("end は start 以降にしてください")
    if (end - start).days + 1 > limit:
        raise ValueError(f"期間は {limit} 日以内にしてください。長い期間は週や月で集約できます")


def local(text: str, offset, tz) -> datetime:
    zone = timezone(timedelta(seconds=seconds(offset))) if offset else tz
    return parse_time(text).astimezone(zone)


def records(con, data_type, first: date, last: date):
    """開始日が [first, last] の記録の (local_date, data)。"""
    rows = con.execute("SELECT local_date, data FROM records WHERE type = ? AND local_date BETWEEN ? AND ? "
                       "ORDER BY start_utc", (data_type, first.isoformat(), last.isoformat()))
    return [(d, json.loads(data)) for d, data in rows]


def _nutrient(record, total_key, name):
    if total_key and total_key in record:
        return record[total_key].get("grams")
    for n in record.get("nutrients", []):
        if n.get("nutrient") == name:
            return n.get("quantity", {}).get("grams")
    return None


def nutrition(con, start, end) -> dict:
    """日付 -> {intake_kcal, protein_g, fat_g, carb_g}。記録がある項目だけを持つ。"""
    result = {}
    for day, r in records(con, "nutrition-log", start, end):
        values = {"intake_kcal": r.get("energy", {}).get("kcal"),
                  "protein_g": _nutrient(r, None, "PROTEIN"),
                  "fat_g": _nutrient(r, "totalFat", "FAT"),
                  "carb_g": _nutrient(r, "totalCarbohydrate", "CARBOHYDRATES")}
        for key, value in values.items():
            if value is not None:
                bucket = result.setdefault(day, {})
                bucket[key] = bucket.get(key, 0) + value
    return result


def has_pfc(values: dict) -> bool:
    return all(k in values for k in ("protein_g", "fat_g", "carb_g"))


def sleeps(con, start, end, tz) -> list[dict]:
    """起きた日が [start, end] の睡眠。"""
    out = []
    for _, r in records(con, "sleep", start - timedelta(days=2), end):
        interval, summary = r["interval"], r.get("summary", {})
        wake = local(interval["endTime"], interval.get("endUtcOffset"), tz)
        if not start <= wake.date() <= end:
            continue
        bed = local(interval["startTime"], interval.get("startUtcOffset"), tz)
        stages = {s["type"].lower(): int(s.get("minutes", 0)) for s in summary.get("stagesSummary", [])}
        out.append({"date": wake.date().isoformat(), "bed": bed.strftime("%m-%d %H:%M"),
                    "wake": wake.strftime("%m-%d %H:%M"),
                    "asleep_min": int(summary.get("minutesAsleep", 0)),
                    "awake_min": int(summary.get("minutesAwake", 0)),
                    **{f"{k}_min": v for k, v in stages.items() if k != "awake"}})
    return out


def exercises(con, start, end, tz, exercise_type=None) -> list[dict]:
    out = []
    for day, r in records(con, "exercise", start, end):
        if exercise_type and r.get("exerciseType") != exercise_type.upper():
            continue
        interval, m = r["interval"], r.get("metricsSummary", {})
        item = {"date": day,
                "start": local(interval["startTime"], interval.get("startUtcOffset"), tz).strftime("%H:%M"),
                "type": r.get("exerciseType"), "name": r.get("displayName"),
                "minutes": round(seconds(r.get("activeDuration", 0)) / 60, 1)}
        if m.get("distanceMillimeters"):
            item["distance_km"] = round(float(m["distanceMillimeters"]) / 1e6, 2)
        for source, name in (("caloriesKcal", "kcal"), ("averageHeartRateBeatsPerMinute", "avg_hr"),
                             ("steps", "steps")):
            if m.get(source):
                item[name] = round(float(m[source]))
        out.append(item)
    return out


def daily_values(con, metrics, start, end, tz) -> dict:
    """指標 -> {日付: 値}。記録のない日はキーを持たない。"""
    unknown = set(metrics) - set(ALL_METRICS)
    if unknown:
        raise ValueError(f"未知の指標: {', '.join(sorted(unknown))}。使えるのは {', '.join(ALL_METRICS)}")
    out = {m: {} for m in metrics}
    span = (start.isoformat(), end.isoformat())

    def series(name):
        return dict(con.execute("SELECT date, value FROM daily WHERE metric = ? AND date BETWEEN ? AND ?",
                                (name, *span)))

    food = nutrition(con, start, end) if set(metrics) & {*NUTRITION_METRICS, "balance_kcal"} else {}
    for metric in metrics:
        if metric in DAILY_METRICS:
            out[metric] = series(DAILY_METRICS[metric])
        elif metric in NUTRITION_METRICS:
            out[metric] = {d: v[metric] for d, v in food.items() if metric in v}
        elif metric == "balance_kcal":  # 1日の合計(PFC)がない日は摂取が欠けている恐れがあるので出さない
            out[metric] = {d: burn - food[d]["intake_kcal"] for d, burn in series("total_kcal").items()
                           if d in food and has_pfc(food[d]) and "intake_kcal" in food[d]}
        elif metric == "sleep_minutes":
            for s in sleeps(con, start, end, tz):
                out[metric][s["date"]] = out[metric].get(s["date"], 0) + s["asleep_min"]
        elif metric in BODY_METRICS:
            data_type, key, scale = BODY_METRICS[metric]
            found = {}
            for d, r in records(con, data_type, start, end):
                found.setdefault(d, []).append(float(r[key]) * scale)
            out[metric] = {d: sum(v) / len(v) for d, v in found.items()}
        else:
            for e in exercises(con, start, end, tz):
                add = e["minutes"] if metric == "exercise_minutes" else 1
                out[metric][e["date"]] = out[metric].get(e["date"], 0) + add
    return out


def _round(value):
    return round(value, 1) if abs(value) < 100 else round(value)


def get_daily(con, tz, metrics, start: date, end: date, granularity="day") -> dict:
    if granularity not in MAX_DAYS:
        raise ValueError("granularity は day / week / month のいずれかです")
    check_range(start, end, MAX_DAYS[granularity])
    values = daily_values(con, metrics, start, end, tz)
    pfc = None
    if set(metrics) & set(NUTRITION_METRICS):
        pfc = {d for d, v in nutrition(con, start, end).items() if has_pfc(v)}
    key = {"day": lambda d: d.isoformat(),
           "week": lambda d: (d - timedelta(days=d.weekday())).isoformat(),
           "month": lambda d: d.strftime("%Y-%m")}[granularity]
    groups = {}
    for d in days_between(start, end):
        groups.setdefault(key(d), []).append(d.isoformat())
    rows = []
    for label, days in groups.items():
        row = [label]
        for m in metrics:
            found = [values[m][d] for d in days if d in values[m]]
            if granularity == "day":
                row.append(_round(found[0]) if found else None)
            else:
                row += [_round(sum(found) / len(found)) if found else None, len(found)]
        if pfc is not None:
            count = sum(d in pfc for d in days)
            row.append(bool(count) if granularity == "day" else count)
        rows.append(row)
    if granularity == "day":
        cols = ["date", *metrics]
        note = "空欄は記録なし"
    else:
        cols = [granularity, *[c for m in metrics for c in (m, f"{m}_days")]]
        note = "値は記録のある日の1日あたり平均。*_days はその日数"
    if pfc is not None:
        cols.append("pfc_total_recorded" if granularity == "day" else "pfc_total_days")
    return {"cols": cols, "rows": rows, "note": note}


def get_hourly(con, tz, metrics, day: date, days=1) -> dict:
    if not 1 <= days <= 3:
        raise ValueError("days は 1〜3 です")
    known = [r[0] for r in con.execute("SELECT DISTINCT metric FROM hourly ORDER BY metric")]
    names = [DAILY_METRICS.get(m, m) for m in metrics]
    unknown = [m for m, n in zip(metrics, names) if n not in known]
    if unknown:
        raise ValueError(f"時間ごとの値がない指標: {', '.join(unknown)}。使えるのは {', '.join(known)}")
    lo, hi = midnight_utc(day, tz), midnight_utc(day + timedelta(days=days), tz)
    table = {}
    for i, name in enumerate(names):
        for start, value in con.execute("SELECT start_utc, value FROM hourly WHERE metric = ? "
                                        "AND start_utc >= ? AND start_utc < ?", (name, lo, hi)):
            table.setdefault(start, [None] * len(names))[i] = _round(value)
    rows = [[parse_time(t).astimezone(tz).strftime("%m-%d %H:00"), *table[t]] for t in sorted(table)]
    return {"cols": ["time", *metrics], "rows": rows, "note": "値のない時間は出さない"}


def get_data_status(con, tz) -> dict:
    coverage = {m: [a, b] for m, a, b in con.execute("SELECT metric, min(date), max(date) FROM daily GROUP BY 1")}
    coverage.update({t: [a, b] for t, a, b in
                     con.execute("SELECT type, min(local_date), max(local_date) FROM records GROUP BY 1")})
    sync = list(con.execute("SELECT type, last_success_utc, last_error, last_error_utc FROM sync_state"))
    last = max((s[1] for s in sync if s[1]), default=None)
    stale = not last or datetime.now(timezone.utc) - parse_time(last) > timedelta(hours=3)
    return {"last_sync": parse_time(last).astimezone(tz).strftime("%Y-%m-%d %H:%M") if last else None,
            "sync_is_stale": stale,
            "errors": [{"type": t, "error": e, "at": at} for t, _, e, at in sync if e],
            "coverage": coverage}
