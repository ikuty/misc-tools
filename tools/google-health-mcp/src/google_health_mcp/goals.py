"""目標と実績の判定。"""
import json
from datetime import date, timedelta
from pathlib import Path

from . import queries

KCAL_PER_KG = 7200  # 体脂肪1kgのおおよそのエネルギー
TARGETS = {"burn_kcal": "消費カロリー", "intake_kcal": "摂取カロリー", "protein_g": "たんぱく質",
           "fat_g": "脂質", "carb_g": "炭水化物"}
MET, UNMET, OVER, UNKNOWN, ONGOING = "達成", "未達", "超過", "判定不能", "途中"


def load(path: Path) -> dict:
    if not path.exists():
        raise ValueError(f"目標ファイルがありません: {path}")
    return json.loads(path.read_text())


def judge(target: dict, actual, complete: bool, is_today: bool) -> dict:
    """target は {"min": x} か {"max": x}。complete は1日分が揃っているか。"""
    kind, goal = next(iter(target.items()))
    out = {"goal": {kind: goal}}
    if actual is None:
        return {**out, "status": UNKNOWN, "reason": "記録がありません"}
    out.update(actual=round(actual), diff=round(actual - goal))
    if kind == "min" and actual >= goal:
        return {**out, "status": MET}
    if kind == "max" and actual > goal:
        return {**out, "status": OVER}
    if is_today:
        return {**out, "status": ONGOING, "remaining": round(goal - actual)}
    if not complete:
        return {**out, "status": UNKNOWN, "reason": "1日の合計がなく、記録が欠けている可能性があります"}
    if kind == "min":
        return {**out, "status": UNMET}
    return {**out, "status": MET}


def _mean(values: dict, first: date, last: date):
    found = [values[d.isoformat()] for d in queries.days_between(first, last) if d.isoformat() in values]
    return (sum(found) / len(found), len(found)) if found else (None, 0)


def weight_status(con, tz, goal: dict, day: date) -> dict:
    target, deadline = goal["weight"]["target_kg"], date.fromisoformat(goal["weight"]["deadline"])
    started = date.fromisoformat(goal["start_date"])
    values = queries.daily_values(con, ["weight_kg", "body_fat_pct"], started - timedelta(days=400), day, tz)
    weights = values["weight_kg"]
    out = {"target_kg": target, "deadline": deadline.isoformat()}
    current, count = _mean(weights, day - timedelta(days=6), day)
    latest = max(weights, default=None)
    if latest:
        out["last_measured"] = {"date": latest, "kg": round(weights[latest], 1)}

    # 起点は、開始日以降で最初に測った日からの7日平均
    since = sorted(d for d in weights if d >= started.isoformat())
    days_left = (deadline - day).days
    reference = current if current is not None else (weights[latest] if latest else None)
    if reference is not None and days_left > 0:
        out["required_deficit_kcal_per_day"] = round(max(0, reference - target) * KCAL_PER_KG / days_left)
    if current is None:
        out.update(status=UNKNOWN, reason="直近7日の体重の記録がありません。測って記録してください")
    elif not since:
        out.update(status=UNKNOWN, reason="開始日以降の体重の記録がありません")
    else:
        first = date.fromisoformat(since[0])
        base, _ = _mean(weights, first, min(first + timedelta(days=6), day))
        progress = min(1.0, max(0.0, (day - first).days / max(1, (deadline - first).days)))
        expected = base - (base - target) * progress
        out.update(average_7d_kg=round(current, 1), measurements_7d=count, start_kg=round(base, 1),
                   expected_kg=round(expected, 1), status=MET if current <= expected + 0.05 else UNMET)

    fat = values["body_fat_pct"]
    now, _ = _mean(fat, day - timedelta(days=6), day)
    before, _ = _mean(fat, day - timedelta(days=34), day - timedelta(days=28))
    if now is not None:
        out["body_fat_pct_7d"] = round(now, 1)
        if before is not None:
            out["body_fat_change_4w"] = round(now - before, 1)
    return out


def get_goal_status(con, tz, goal: dict, day: date, today: date) -> dict:
    if day > today:
        raise ValueError("未来の日付は指定できません")
    is_today = day == today
    burn = queries.daily_values(con, ["burn_kcal"], day - timedelta(days=7), day, tz)["burn_kcal"]
    food = queries.nutrition(con, day - timedelta(days=7), day)
    values = food.get(day.isoformat(), {})
    daily = {}
    for key, label in TARGETS.items():
        if key not in goal["daily"]:
            continue
        if key == "burn_kcal":
            actual, complete = burn.get(day.isoformat()), True
        else:
            actual, complete = values.get(key), queries.has_pfc(values)
        daily[key] = {"label": label, **judge(goal["daily"][key], actual, complete, is_today)}

    # 収支は、確定した日のうち消費と摂取の両方が揃う直近7日の平均
    last = day - timedelta(days=1) if is_today else day
    balances = queries.daily_values(con, ["balance_kcal"], last - timedelta(days=6), last, tz)["balance_kcal"]
    goal_balance = goal["daily"]["burn_kcal"]["min"] - goal["daily"]["intake_kcal"]["max"]
    balance = {"goal": {"min": goal_balance}, "days": len(balances)}
    if len(balances) < 3:
        balance.update(status=UNKNOWN, reason="消費と摂取が揃う日が直近7日に3日未満です")
    else:
        average = sum(balances.values()) / len(balances)
        balance.update(actual=round(average), status=MET if average >= goal_balance else UNMET)

    return {"date": day.isoformat(), "provisional": is_today, "daily": daily,
            "balance_7d_kcal": balance, "weight": weight_status(con, tz, goal, day),
            "note": "消費カロリーは端末の推定値"}
