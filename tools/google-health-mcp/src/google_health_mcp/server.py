"""MCP サーバ。手元では stdio、公開するときは Bearer 認証つきの streamable HTTP で動かす。"""
import argparse
import hmac
import json
import os
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import chart, goals, queries, sync_request
from .config import Config
from .sources import parse_time

INSTRUCTIONS = """利用者本人の健康データ(減量、消費カロリー、食事の PFC の管理が目的)。
目標の達成状況は get_goal_status で確認する。判定はサーバが行うので、結果をそのまま使う。
「判定不能」は未達ではない。記録や測定を促すこと。記録のない日を 0 とみなさないこと。
データが古い可能性があるときは get_data_status で最後の同期を確認する。
食事や体重を記録した直後の値が必要なときは sync_now を呼んでから確認する。
食事は、カロリーは食事ごとに届くが、たんぱく質・脂質・炭水化物は1日の合計だけで、
食事記録アプリで3食を入力した後にアドバイス画面を開くまで届かない。
日中に PFC がないのは正常なので、カロリーの残りを伝える。
夕食後も PFC がなければ、3食の入力とアドバイス画面の表示を促す。"""

SYNC_WAIT_SECONDS = 45
SYNC_METRICS = ["intake_kcal", "protein_g", "fat_g", "carb_g", "burn_kcal", "weight_kg", "body_fat_pct"]

DAILY_DESCRIPTION = (
    "日ごと・週ごと・月ごとの指標の表。複数の指標を日付で揃えて返すので、比較や関係の分析に使う。"
    "睡眠は起きた日に数える。granularity は day(92日まで) / week / month。end を省略すると今日まで。\n"
    "使える指標: " + ", ".join(queries.ALL_METRICS))


def build_server(config: Config) -> MCPServer:
    server = MCPServer("google-health", instructions=INSTRUCTIONS)
    tz = config.tz

    def today() -> date:
        return datetime.now(tz).date()

    def run(fn) -> str:
        con = queries.connect(config.db_path)
        try:
            return json.dumps(fn(con), ensure_ascii=False, separators=(",", ":"))
        except ValueError as e:  # 引数の誤りなどは理由をクライアントに返す
            raise ToolError(str(e)) from e
        finally:
            con.close()

    @server.tool()
    def get_goal_status(day: date | None = None) -> str:
        """目標と実績の判定(消費・摂取カロリー、PFC、7日平均の収支、体重)。
        day を省略すると今日で、途中経過と残りの量を返す。確定した判定は昨日以前を指定する。"""
        return run(lambda con: goals.get_goal_status(
            con, tz, goals.load(config.goals_path), day or today(), today()))

    @server.tool(description=DAILY_DESCRIPTION)
    def get_daily(metrics: list[str], start: date, end: date | None = None, granularity: str = "day") -> str:
        return run(lambda con: queries.get_daily(con, tz, metrics, start, end or today(), granularity))

    @server.tool()
    def get_sleep(start: date, end: date | None = None) -> str:
        """睡眠1回ごとの就寝・起床時刻とステージ別の分数。期間は起きた日で指定し、92日まで。"""
        last = end or today()
        return run(lambda con: {"sleeps": queries.check_range(start, last, 92)
                                or queries.sleeps(con, start, last, tz)})

    @server.tool()
    def get_exercises(start: date, end: date | None = None, exercise_type: str | None = None) -> str:
        """運動1回ごとの時間・距離・消費カロリー・平均心拍。期間は92日まで。
        exercise_type は WALKING や RUNNING など。"""
        last = end or today()
        return run(lambda con: {"exercises": queries.check_range(start, last, 92)
                                or queries.exercises(con, start, last, tz, exercise_type)})

    @server.tool()
    def get_hourly(metrics: list[str], day: date, days: int = 1) -> str:
        """1時間ごとの値(現地時間)。day から最大3日分。指標は steps, burn_kcal, heart_rate_avg など。"""
        return run(lambda con: queries.get_hourly(con, tz, metrics, day, days))

    @server.tool()
    def get_calorie_chart(start: date | None = None, end: date | None = None) -> str:
        """日ごとの基礎代謝(推定)とその他の消費(上向き)、摂取カロリー(下向き)、収支、目標収支のグラフを SVG で返す。
        返った SVG は書き換えたり省略したりせず、そのまま表示する。
        薄い棒は、途中の今日か食事の記録が揃わない日(収支は出さない)。基礎代謝は体重と体脂肪率からの推定。
        摂取の波線の区切りは記録1件ごと。朝食などの区分は分からないので、順番から推測しない。
        end を省略すると今日まで、start を省略すると end までの14日間。期間は92日まで。"""
        last = end or today()
        first = start or last - timedelta(days=13)
        con = queries.connect(config.db_path)
        try:
            target = None
            if config.goals_path.exists():
                daily = goals.load(config.goals_path).get("daily", {})
                if "burn_kcal" in daily and "intake_kcal" in daily:
                    target = daily["burn_kcal"]["min"] - daily["intake_kcal"]["max"]
            return chart.render(chart.series(con, tz, first, last, today()), target)
        except ValueError as e:
            raise ToolError(str(e)) from e
        finally:
            con.close()

    @server.tool()
    def get_data_status() -> str:
        """指標ごとのデータの期間と、最後の同期の時刻・エラー。"""
        return run(lambda con: queries.get_data_status(con, tz))

    @server.tool()
    async def sync_now() -> str:
        """食事・体重・体脂肪率・消費カロリーを今すぐ取り込み、今日の値を返す。食事や体重を記録した直後に使う。
        取れるのは Google のサーバに届いた分だけなので、記録が反映されないときは、
        利用者に iPhone の Google Health アプリを開いてもらってから、1分後にもう一度呼ぶ。"""
        try:
            writer = sync_request.connect(config.db_path)
            try:
                request_id = sync_request.submit(writer)
                deadline = time.monotonic() + SYNC_WAIT_SECONDS
                while request_id and not sync_request.is_finished(writer, request_id):
                    if time.monotonic() >= deadline:
                        break
                    await anyio.sleep(1)
                done = not request_id or sync_request.is_finished(writer, request_id)
            finally:
                writer.close()
        except sqlite3.OperationalError as e:
            raise ToolError(f"同期を依頼できません: {e}") from e

        def result(con):
            day = today()
            marks = ",".join("?" * len(sync_request.TYPES))
            rows = con.execute(f"SELECT type, last_success_utc, last_error FROM sync_state "
                               f"WHERE type IN ({marks})", sync_request.TYPES).fetchall()
            values = queries.daily_values(con, SYNC_METRICS, day, day, tz)
            successes = [r[1] for r in rows if r[1]]
            status = "未完了" if not done else "失敗あり" if any(r[2] for r in rows) else "完了"
            if done and not request_id and status == "完了":
                status = "直前に同期済み"
            return {
                "status": status,
                "synced_at": parse_time(min(successes)).astimezone(tz).strftime("%Y-%m-%d %H:%M") if successes else None,
                "errors": {r[0]: r[2] for r in rows if r[2]},
                "date": day.isoformat(),
                "today": {m: None if (v := values[m].get(day.isoformat())) is None else round(v, 1)
                          for m in SYNC_METRICS},
            }

        return run(result)

    return server


class BearerAuth:
    def __init__(self, app, token: str):
        self.app, self.expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            header = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(header, self.expected):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def http_app(server: MCPServer, token: str, path: str, allowed_hosts: list[str]):
    app = server.streamable_http_app(
        streamable_http_path=path, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=allowed_hosts))
    return BearerAuth(app, token)


def main():
    parser = argparse.ArgumentParser(description="健康データの MCP サーバ")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    args = parser.parse_args()
    server = build_server(Config.load())
    if args.transport == "stdio":
        server.run("stdio")
        return
    token = os.environ.get("MCP_TOKEN")
    if not token or len(token) < 32:
        sys.exit("MCP_TOKEN(32文字以上)がないため、HTTP では起動しません")
    import uvicorn

    hosts = os.environ.get("MCP_ALLOWED_HOSTS", "localhost:*,127.0.0.1:*").split(",")
    app = http_app(server, token, os.environ.get("MCP_PATH", "/health/mcp"), hosts)
    uvicorn.run(app, host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("MCP_PORT", "8000")))


if __name__ == "__main__":
    main()
