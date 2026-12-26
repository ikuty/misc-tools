"""摂取・消費カロリーと収支の推移を SVG にする。追加のライブラリは使わない。

左軸は上が消費(推定の基礎代謝 + その他)、下が摂取。右軸は収支(消費 − 摂取)で、0 の高さを左軸と揃える。
背景は透明で、ライトモードとダークモードのどちらの上にも置ける。大きさは viewBox だけで決め、表示側の幅に合わせる。
文字には表示側のテーマが色を付けるクラス(t / ts / th)を付け、クラスの効かない環境ではどちらの背景でも読める灰色にする。
"""
import math
from datetime import date, timedelta

from . import queries

HEIGHT = 456
LEFT, TOP, BOTTOM = 56, 68, 428
RIGHT_MARGIN = 68  # 右軸の目盛りの分
BARS_WIDTH, MIN_BAR, GAP = 266, 6, 2  # 棒の幅の合計(短い期間)、棒の最小の幅、棒の間隔
INTAKE, BASAL, OTHER, TOTAL, BALANCE, TARGET = "#f28e2b", "#4e79a7", "#a0cbe8", "#76b7b2", "#e15759", "#59a14f"
NEUTRAL = "#808080"  # 白と暗い背景のどちらにも同じくらい見える灰色。文字の予備の色と軸に使う
MAX_DAYS = 92
LOOKBACK_DAYS = 400  # 基礎代謝の推定に使う体重と体脂肪率を遡る日数


def recent(values: dict, day: date) -> float | None:
    """day までの直近7日の平均。その間に測定がなければ、それより前の最後の値。"""
    first, last = (day - timedelta(days=6)).isoformat(), day.isoformat()
    found = [v for d, v in values.items() if first <= d <= last]
    if found:
        return sum(found) / len(found)
    earlier = max((d for d in values if d < first), default=None)
    return values[earlier] if earlier else None


def bmr(weight_kg: float | None, body_fat_pct: float | None) -> float | None:
    """Katch-McArdle の式。除脂肪体重から基礎代謝を推定する。"""
    if weight_kg is None or body_fat_pct is None:
        return None
    return 370 + 21.6 * weight_kg * (1 - body_fat_pct / 100)


def series(con, tz, start: date, end: date, today: date) -> list[dict]:
    """日ごとの摂取、総消費、その内訳、収支。分からない値は None。"""
    queries.check_range(start, end, MAX_DAYS)
    values = queries.daily_values(con, ["burn_kcal"], start, end, tz)
    body = queries.daily_values(con, ["weight_kg", "body_fat_pct"], start - timedelta(days=LOOKBACK_DAYS), end, tz)
    food = queries.nutrition(con, start, end)
    entries = {}  # 日付 -> 記録1件ごとの摂取。区分や時刻は届かないので、件数だけ分ける
    for day, record in queries.records(con, "nutrition-log", start, end):
        if (kcal := record.get("energy", {}).get("kcal")) is not None:
            entries.setdefault(day, []).append(kcal)
    rows = []
    for day in queries.days_between(start, end):
        key = day.isoformat()
        total, meals = values["burn_kcal"].get(key), food.get(key, {})
        intake = meals.get("intake_kcal")
        estimate = bmr(recent(body["weight_kg"], day), recent(body["body_fat_pct"], day))
        # 総消費が推定を下回る日(途中の今日など)は、総消費を超えて描かない
        basal = None if total is None or estimate is None else min(estimate, total)
        # 食事の記録が欠けている日と途中の今日は、収支を出さない
        complete = day < today and queries.has_pfc(meals)
        rows.append({
            "date": day, "today": day == today, "complete": complete, "intake": intake,
            "meals": entries.get(key, []),
            "total": total, "basal": basal, "other": None if basal is None else total - basal,
            "balance": total - intake if complete and intake is not None and total is not None else None,
        })
    return rows


def axes(rows, target) -> tuple[int, int, int, int]:
    """(左の目盛り幅, 右の目盛り幅, 0より上の目盛り数, 0より下の目盛り数)。"""
    up = max([r["total"] or 0 for r in rows] + [1])
    down = max([r["intake"] or 0 for r in rows] + [1])
    left_step = 500 if max(up, down) <= 2500 else 1000
    n_up, n_down = math.ceil(up / left_step), math.ceil(down / left_step)
    balances = [r["balance"] for r in rows if r["balance"] is not None] + ([target] if target is not None else [])
    high, low = max(balances + [0]), -min(balances + [0])
    for right_step in (100, 200, 250, 500, 1000, 2000):
        if high <= right_step * n_up and low <= right_step * n_down:
            break
    else:
        right_step = math.ceil(max(high / n_up, low / n_down) / 1000) * 1000
    return left_step, right_step, n_up, n_down


def smooth_path(points) -> str:
    """点を通る滑らかな曲線。単調3次補間なので、値を行き過ぎない。"""
    if len(points) < 2:
        return ""
    slopes = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(points, points[1:])]
    tangents = [slopes[0]]
    for a, b in zip(slopes, slopes[1:]):
        tangents.append(0 if a * b <= 0 else 2 * a * b / (a + b))
    tangents.append(slopes[-1])
    path = f"M{points[0][0]:.1f},{points[0][1]:.1f}"
    for (p, q), m, n in zip(zip(points, points[1:]), tangents, tangents[1:]):
        h = (q[0] - p[0]) / 3
        path += (f"C{p[0] + h:.1f},{p[1] + m * h:.1f} {q[0] - h:.1f},{q[1] - n * h:.1f} "
                 f"{q[0]:.1f},{q[1]:.1f}")
    return path


def wave(x, y, width) -> str:
    """棒の中の区切りに使う横向きの波線。"""
    count = max(1, round(width / 6))  # 1つの山と谷の幅は約6px
    half = width / count / 2
    path = f"M{x:.1f},{y:.1f}q{half / 2:.2f},-2 {half:.2f},0" + f"t{half:.2f},0" * (count * 2 - 1)
    return f'<path d="{path}" fill="none" stroke="#444" stroke-width="0.75"/>'


def text(x, y, body, anchor="middle", extra="", cls="ts") -> str:
    """cls は表示側のテーマが色と大きさを付けるクラス。色を指定する文字では None にする。"""
    css = f' class="{cls}"' if cls else ""
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}"{css}{extra}>{body}</text>'


def rect(x, y, width, height, color, opacity=1.0, extra="") -> str:
    faded = f' fill-opacity="{opacity}"' if opacity < 1 else ""
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
            f'fill="{color}"{faded}{extra}/>')


def render(rows: list[dict], target: float | None) -> str:
    """rows は series() の結果。target は目標の収支(消費 − 摂取)。"""
    left_step, right_step, n_up, n_down = axes(rows, target)
    unit = (BOTTOM - TOP) / (n_up + n_down)  # 目盛り1つの高さ
    zero = TOP + n_up * unit
    left_y = lambda v: zero - v / left_step * unit
    right_y = lambda v: zero - v / right_step * unit
    bar = max(MIN_BAR, BARS_WIDTH / len(rows))  # 長い期間は棒を細くしきらず、図を横に伸ばす
    slot = bar + GAP
    right = LEFT + slot * len(rows)
    total_width = math.ceil(right) + RIGHT_MARGIN
    center = lambda i: LEFT + slot * (i + 0.5)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_width} {HEIGHT}" '
           f'font-family="sans-serif" font-size="12" fill="{NEUTRAL}">']

    # 見出し(グラフのアイコンと期間)は中央に置く。textLength で文字の幅を固定し、環境でずれないようにする
    period_width = 165
    x = (total_width - period_width - 18) / 2
    out += [rect(x, 16, 3, 6, OTHER), rect(x + 4.5, 10, 3, 12, INTAKE), rect(x + 9, 13, 3, 9, BASAL),
            text(x + 18, 21, f"{rows[0]['date']} 〜 {rows[-1]['date']}", "start",
                 f' font-size="14" font-weight="bold" textLength="{period_width}"', "th")]

    for k in range(-n_down, n_up + 1):
        y = zero - k * unit
        out.append(f'<line x1="{LEFT}" y1="{y:.1f}" x2="{right:.1f}" y2="{y:.1f}" '
                   f'stroke="{NEUTRAL}"{"" if k == 0 else ' stroke-opacity="0.3"'}/>')
        out.append(text(LEFT - 8, y + 4, f"{abs(k) * left_step:,}", "end"))
        out.append(text(right + 8, y + 4, f"{k * right_step:+,}" if k else "0", "start", f' fill="{BALANCE}"', None))
    out += [text(LEFT - 8, TOP - 12, "kcal", "end"),
            text(right + 8, TOP - 12, "kcal", "start", f' fill="{BALANCE}"', None)]

    every = math.ceil(18 / slot)  # 日の数字が重ならない間隔
    border = ' stroke="#444" stroke-width="0.75"'
    for i, r in enumerate(rows):
        x = center(i) - bar / 2
        if r["intake"] is not None:
            bottom = left_y(-r["intake"])
            out.append(rect(x, zero, bar, bottom - zero, INTAKE, 1 if r["complete"] else 0.4))
            eaten = 0
            for kcal in r["meals"][:-1]:
                eaten += kcal
                out.append(wave(x, left_y(-eaten), bar))
            out.append(rect(x, zero, bar, bottom - zero, "none", extra=border))
        opacity = 0.4 if r["today"] else 1
        if r["basal"] is not None:
            middle, top = left_y(r["basal"]), left_y(r["total"])
            out.append(rect(x, middle, bar, zero - middle, BASAL, opacity))
            if r["other"] > 0:
                out.append(rect(x, top, bar, middle - top, OTHER, opacity))
            out.append(rect(x, top, bar, zero - top, "none", extra=border))  # 枠は内訳の境目に引かない
        elif r["total"] is not None:  # 体重と体脂肪率がなく、分けられない
            out.append(rect(x, left_y(r["total"]), bar, zero - left_y(r["total"]), TOTAL, opacity, border))
        if (len(rows) - 1 - i) % every == 0:  # 最新の日には必ず日付を付ける
            out.append(text(center(i), BOTTOM + 18, str(r["date"].day)))

    if target is not None:
        y = right_y(target)
        out.append(f'<line x1="{LEFT}" y1="{y:.1f}" x2="{right:.1f}" y2="{y:.1f}" stroke="{TARGET}" '
                   f'stroke-width="2" stroke-dasharray="8 5"/>')

    segment = []
    for i, r in enumerate(rows + [{"balance": None}]):  # 収支がない日で線を切る
        if r["balance"] is not None:
            segment.append((center(i), right_y(r["balance"])))
            continue
        if len(segment) > 1:
            out.append(f'<path d="{smooth_path(segment)}" fill="none" stroke="{BALANCE}" stroke-width="2.5"/>')
        radius = max(1.5, min(4.0, slot * 0.4))
        out += [f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="{BALANCE}" stroke="#fff" '
                f'stroke-width="{radius / 4:.1f}"/>' for x, y in segment]
        segment = []

    x = 8
    for label, color in (("基礎代謝", BASAL), ("その他", OTHER), ("摂取", INTAKE)):
        out += [rect(x, 31, 10, 10, color), text(x + 14, 40, label, "start")]
        x += 24 + 12 * len(label)
    out += [f'<line x1="{x}" y1="36" x2="{x + 18}" y2="36" stroke="{BALANCE}" stroke-width="2.5"/>',
            text(x + 22, 40, "収支", "start")]
    x += 56
    if target is not None:
        out += [f'<line x1="{x}" y1="36" x2="{x + 21}" y2="36" stroke="{TARGET}" stroke-width="2" '
                f'stroke-dasharray="8 5"/>', text(x + 25, 40, "目標", "start")]
        x += 59
    if any(r["total"] is not None and r["basal"] is None for r in rows):
        out += [rect(x, 31, 10, 10, TOTAL), text(x + 14, 40, "総消費", "start")]
    out.append("</svg>")
    return "".join(out)
