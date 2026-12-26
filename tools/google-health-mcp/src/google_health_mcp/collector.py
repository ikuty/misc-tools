"""収集の本体。引数なしで常駐して定期同期し、--full-refresh で過去の全期間を取り直す。"""
import argparse
import logging
import time
from datetime import date, datetime, timedelta

from . import db, sources, sync_request
from .api import AuthError, Client
from .config import Config, load_credentials

log = logging.getLogger("collector")

FIRST_MONTH = date(2015, 1, 1)  # full-refresh で遡る最も古い月
RECENT_DAYS = 3
REQUEST_POLL_SECONDS = 3
LONG_WINDOW = {"weight": 30, "body-fat": 30, "nutrition-log": 30}  # 遅れて届きやすく件数が少ない


def window_start(data_type, today, last_success, tz) -> date:
    """通常モードで取り直す最初の日。長く止まっていた場合は最後に成功した日から。"""
    first = today - timedelta(days=LONG_WINDOW.get(data_type, RECENT_DAYS) - 1)
    if last_success:
        first = min(first, sources.parse_time(last_success).astimezone(tz).date())
    return first


def sync_type(client, con, tz, data_type, first, last, current) -> bool:
    """1つの型の [first, last) を取り直す。current は最新の期間かどうか。

    最後に成功した時刻は、最新の期間を取れたときだけ更新する。認証エラーは呼び出し側に伝える。
    """
    started = db.now_utc()
    try:
        sources.all_types()[data_type](client, con, tz, data_type, first, last)
    except AuthError as e:
        db.mark_error(con, data_type, str(e))
        raise
    except Exception as e:  # 1つの型の失敗で他の型を止めない
        db.mark_error(con, data_type, f"{type(e).__name__}: {first}〜{last}: {e}")
        log.error("%s: %s〜%s 失敗 %s: %s", data_type, first, last, type(e).__name__, e)
        return False
    if current:
        db.mark_success(con, data_type, started)
    log.info("%s: %s〜%s を同期しました", data_type, first, last - timedelta(days=1))
    return True


def run_sync(client, con, tz, types) -> bool:
    """通常モード。型ごとに直近を取り直す。すべて成功したら True。"""
    ok = True
    today = datetime.now(tz).date()
    try:
        for data_type in types:
            # 一度も成功していない型は、直近だけを取る
            first = window_start(data_type, today, db.last_success(con, data_type), tz)
            ok &= sync_type(client, con, tz, data_type, first, today + timedelta(days=1), True)
    except AuthError as e:
        log.error("%s", e)
        return False
    return ok


def serve_requests(client, con, tz):
    """MCP からの依頼があれば、対象の型を同期する。"""
    ids = sync_request.pending(con)
    if ids:
        sync_request.finish(con, ids, run_sync(client, con, tz, sync_request.TYPES))


def wait_for_next_sync(client, con, tz, seconds):
    """次の定期同期まで、依頼に応えながら待つ。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        serve_requests(client, con, tz)
        time.sleep(REQUEST_POLL_SECONDS)


def parse_month(text) -> date:
    """"2026-12" をその月の1日にする。"""
    return datetime.strptime(text, "%Y-%m").date()


def next_month(month: date) -> date:
    return (month + timedelta(days=31)).replace(day=1)


def all_months(today) -> list[date]:
    months, month = [], FIRST_MONTH
    while month <= today:
        months.append(month)
        month = next_month(month)
    return months


def run_full_refresh(client, con, tz, types, months=None) -> bool:
    """指定した月(省略時は全期間)を新しい順に、月ごとに全部の型を取り直す。"""
    ok = True
    today = datetime.now(tz).date()
    tomorrow = today + timedelta(days=1)
    try:
        for month in sorted(set(months or all_months(today)), reverse=True):
            end = min(next_month(month), tomorrow)
            if month >= end:  # 未来の月
                continue
            for data_type in types:
                ok &= sync_type(client, con, tz, data_type, month, end, end == tomorrow)
            log.info("== %s 完了", month.strftime("%Y-%m"))
    except AuthError as e:
        log.error("%s", e)
        return False
    return ok


def main():
    types = list(sources.all_types())
    parser = argparse.ArgumentParser(description="Google Health のデータを SQLite に同期する")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full-refresh", action="store_true", help="過去の全期間を取り直して終了する")
    mode.add_argument("--once", action="store_true", help="通常の同期を1回だけ行う")
    parser.add_argument("--months", nargs="+", type=parse_month, metavar="YYYY-MM",
                        help="full-refresh の対象月。省略すると全期間")
    parser.add_argument("--types", nargs="+", choices=types, default=types, help="対象を絞る")
    args = parser.parse_args()
    if args.months and not args.full_refresh:
        parser.error("--months は --full-refresh と一緒に指定します")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Config.load()
    client = Client(load_credentials(config.data_dir))
    con = db.connect(config.db_path)

    if args.full_refresh:
        ok = run_full_refresh(client, con, config.tz, args.types, args.months)
        raise SystemExit(0 if ok else 1)
    if args.once:
        raise SystemExit(0 if run_sync(client, con, config.tz, args.types) else 1)
    while True:
        run_sync(client, con, config.tz, args.types)
        wait_for_next_sync(client, con, config.tz, config.interval_minutes * 60)


if __name__ == "__main__":
    main()
