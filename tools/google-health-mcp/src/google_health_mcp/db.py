"""SQLite のスキーマと書き込み。"""
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS hourly (
  metric TEXT NOT NULL, start_utc TEXT NOT NULL, value REAL NOT NULL,
  PRIMARY KEY (metric, start_utc)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily (
  metric TEXT NOT NULL, date TEXT NOT NULL, value REAL NOT NULL,
  PRIMARY KEY (metric, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS records (
  type TEXT NOT NULL, id TEXT NOT NULL, start_utc TEXT NOT NULL, end_utc TEXT NOT NULL,
  local_date TEXT NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY (type, id));
CREATE INDEX IF NOT EXISTS records_by_date ON records (type, local_date);
CREATE TABLE IF NOT EXISTS sync_state (
  type TEXT PRIMARY KEY, last_success_utc TEXT, last_error TEXT, last_error_utc TEXT);
CREATE TABLE IF NOT EXISTS sync_request (
  id INTEGER PRIMARY KEY AUTOINCREMENT, requested_utc TEXT NOT NULL,
  finished_utc TEXT, ok INTEGER);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    path.chmod(0o600)
    return con


def replace_series(con, table, column, metrics, start, end, rows):
    """指標の [start, end) を rows(metric, 時刻か日付, 値)で置き換える。呼び出し側のトランザクション内で使う。"""
    for metric in metrics:
        con.execute(f"DELETE FROM {table} WHERE metric = ? AND {column} >= ? AND {column} < ?",
                    (metric, start, end))
    con.executemany(f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?)", rows)


def replace_records(con, data_type, column, start, end, rows):
    con.execute(f"DELETE FROM records WHERE type = ? AND {column} >= ? AND {column} < ?",
                (data_type, start, end))
    con.executemany("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?, ?, ?)",
                    [(data_type, r["id"], r["start_utc"], r["end_utc"], r["local_date"],
                      json.dumps(r["data"], ensure_ascii=False)) for r in rows])


def last_success(con, data_type) -> str | None:
    row = con.execute("SELECT last_success_utc FROM sync_state WHERE type = ?", (data_type,)).fetchone()
    return row[0] if row else None


def mark_success(con, data_type, at):
    with con:
        con.execute("INSERT INTO sync_state (type, last_success_utc) VALUES (?, ?) "
                    "ON CONFLICT (type) DO UPDATE SET last_success_utc = excluded.last_success_utc, "
                    "last_error = NULL, last_error_utc = NULL", (data_type, at))


def mark_error(con, data_type, message):
    with con:
        con.execute("INSERT INTO sync_state (type, last_error, last_error_utc) VALUES (?, ?, ?) "
                    "ON CONFLICT (type) DO UPDATE SET last_error = excluded.last_error, "
                    "last_error_utc = excluded.last_error_utc", (data_type, message, now_utc()))
