"""MCP から collector への同期の依頼。DB の表を介して受け渡し、mcp には Google の認証情報を持たせない。"""
import sqlite3
from datetime import datetime, timedelta, timezone

from . import db

TYPES = ("nutrition-log", "weight", "body-fat", "total-calories")  # 依頼で取り直す型
COOLDOWN_SECONDS = 60


def connect(path) -> sqlite3.Connection:
    """依頼を書くための接続。DB とスキーマは collector が作る。"""
    return sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=10, isolation_level=None)


def submit(con) -> int | None:
    """依頼の ID を返す。直前に同期していて取り直す必要がなければ None。"""
    since = (datetime.now(timezone.utc) - timedelta(seconds=COOLDOWN_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    con.execute("BEGIN IMMEDIATE")  # 同時に呼ばれても依頼を1件にする
    try:
        last = con.execute("SELECT id, finished_utc FROM sync_request ORDER BY id DESC LIMIT 1").fetchone()
        if last and last[1] is None:  # 未完了の依頼があれば相乗りする
            return last[0]
        if last and last[1] > since:  # 失敗していても、続けては実行しない
            return None
        if all((db.last_success(con, t) or "") > since for t in TYPES):  # 定期同期の直後
            return None
        return con.execute("INSERT INTO sync_request (requested_utc) VALUES (?)", (db.now_utc(),)).lastrowid
    finally:
        con.execute("COMMIT")


def is_finished(con, request_id) -> bool:
    row = con.execute("SELECT finished_utc FROM sync_request WHERE id = ?", (request_id,)).fetchone()
    return bool(row and row[0])


def pending(con) -> list[int]:
    return [r[0] for r in con.execute("SELECT id FROM sync_request WHERE finished_utc IS NULL")]


def finish(con, ids, ok):
    with con:
        con.executemany("UPDATE sync_request SET finished_utc = ?, ok = ? WHERE id = ?",
                        [(db.now_utc(), int(ok), i) for i in ids])
