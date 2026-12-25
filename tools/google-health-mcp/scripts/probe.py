#!/usr/bin/env python3
"""Google Health API から何が取れるかを確認する使い捨てのスクリプト。

画面には件数・期間・取得元だけを出し、測定値は data/probe/ の JSON に保存する。
使い方は ../README.md の「取得できるデータの確認」を参照。
"""
import http.server
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
CLIENT_FILE = DATA / "client_secret.json"
TOKEN_FILE = DATA / "token.json"
OUT = DATA / "probe"

PORT = 8931
REDIRECT_URI = f"http://localhost:{PORT}/callback"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://health.googleapis.com/v4/users/me"
SCOPES = [
    f"https://www.googleapis.com/auth/googlehealth.{s}.readonly"
    for s in ("activity_and_fitness", "health_metrics_and_measurements", "sleep", "nutrition")
]

LIST_TYPES = """
steps distance active-energy-burned active-minutes active-zone-minutes activity-level altitude
exercise sedentary-period swim-lengths-data time-in-heart-rate-zone vo2-max daily-vo2-max run-vo2-max
heart-rate daily-resting-heart-rate daily-heart-rate-zones heart-rate-variability
daily-heart-rate-variability oxygen-saturation daily-oxygen-saturation daily-respiratory-rate
respiratory-rate-sleep-summary daily-sleep-temperature-derivations core-body-temperature
blood-glucose body-fat weight height sleep hydration-log nutrition-log
""".split()
ROLLUP_ONLY_TYPES = ["total-calories", "floors"]  # list が使えない型


def call(url, *, token=None, form=None, body=None):
    """(HTTPステータス, JSON) を返す。"""
    headers = {"Accept": "application/json"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=30) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"error": raw[:200]}


def load_client():
    if not CLIENT_FILE.exists():
        sys.exit(f"OAuth クライアントの JSON がありません: {CLIENT_FILE}")
    conf = json.loads(CLIENT_FILE.read_text())
    conf = conf.get("web") or conf.get("installed")
    return conf["client_id"], conf["client_secret"]


def save_private(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2))


def authorize(client_id):
    """ブラウザで同意してもらい、認可コードを localhost で受け取る。"""
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            q = dict(urllib.parse.parse_qsl(url.query))
            ok = url.path == "/callback" and q.get("state") == state
            if ok:
                result.update(q)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("このタブは閉じてください。".encode() if ok else b"not found")

        def log_message(self, *args):  # 認可コードを端末に出さない
            pass

    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "access_type": "offline",
        "prompt": "consent",
        "scope": " ".join(SCOPES),
        "state": state,
    })
    with http.server.HTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"ブラウザで同意してください。開かない場合はこの URL を開きます:\n{url}\n", flush=True)
        webbrowser.open(url)
        while not result:
            server.handle_request()
    if "code" not in result:
        sys.exit(f"同意されませんでした: {result.get('error')}")
    return result["code"]


def access_token():
    client_id, client_secret = load_client()
    client = {"client_id": client_id, "client_secret": client_secret}
    if TOKEN_FILE.exists():
        refresh = json.loads(TOKEN_FILE.read_text())["refresh_token"]
        status, res = call(TOKEN_URL, form={**client, "grant_type": "refresh_token", "refresh_token": refresh})
        if status == 200:
            return res["access_token"]
        print(f"保存済みの refresh token が使えません ({res.get('error')})。再度同意します。")
    code = authorize(client_id)
    status, res = call(TOKEN_URL, form={
        **client, "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
    })
    if status != 200 or "refresh_token" not in res:
        sys.exit(f"トークンの取得に失敗しました ({status}): {res.get('error')} {res.get('error_description', '')}")
    save_private(TOKEN_FILE, {"refresh_token": res["refresh_token"]})
    if "refresh_token_expires_in" in res:
        print(f"refresh token の有効期間: {res['refresh_token_expires_in'] / 86400:.1f} 日")
    return res["access_token"]


def point_time(point):
    """データ点の時刻(または日付)を文字列で返す。"""
    for value in point.values():
        if not isinstance(value, dict):
            continue
        t = (value.get("interval", {}).get("startTime")
             or value.get("sampleTime", {}).get("physicalTime"))
        if t:
            return t
        d = value.get("date")
        if d:
            return f"{d['year']:04d}-{d['month']:02d}-{d['day']:02d}"
    return None


def point_source(point):
    src = point.get("dataSource", {})
    parts = [src.get("platform"), src.get("device", {}).get("displayName"),
             src.get("application", {}).get("packageName")]
    return "/".join(p for p in parts if p) or None


def error_text(res):
    err = res.get("error")
    if isinstance(err, dict):
        err = f"{err.get('status')}: {err.get('message')}"
    return str(err)[:120]


def probe_list(token, data_type):
    status, res = call(f"{API}/dataTypes/{data_type}/dataPoints?pageSize=25", token=token)
    save_private(OUT / f"{data_type}.json", res)
    if status != 200:
        return f"エラー {status} {error_text(res)}"
    points = res.get("dataPoints", [])
    if not points:
        return "データなし"
    times = sorted(t for t in map(point_time, points) if t)
    span = f"{times[0][:10]} 〜 {times[-1][:10]}" if times else "時刻不明"
    sources = sorted({s for s in map(point_source, points) if s})
    more = "以上" if res.get("nextPageToken") else ""
    return f"{len(points)}件{more}  {span}  {', '.join(sources)}"


def probe_rollup(token, data_type):
    def civil(d):
        return {"date": {"year": d.year, "month": d.month, "day": d.day}}

    end = date.today() + timedelta(days=1)
    status, res = call(f"{API}/dataTypes/{data_type}/dataPoints:dailyRollUp", token=token,
                       body={"range": {"start": civil(end - timedelta(days=14)), "end": civil(end)}})
    save_private(OUT / f"{data_type}.json", res)
    if status != 200:
        return f"エラー {status} {error_text(res)}"
    n = len(res.get("rollupDataPoints", []))
    return f"直近14日のうち {n} 日分" if n else "直近14日はデータなし"


def main():
    token = access_token()
    status, res = call(f"{API}/identity", token=token)
    if status != 200:
        sys.exit(f"アカウントの確認に失敗しました ({status}): {error_text(res)}")

    print("取得できるか確認中(各型の新しい順に最大25件)\n")
    for data_type in LIST_TYPES:
        print(f"{data_type:36} {probe_list(token, data_type)}", flush=True)
    for data_type in ROLLUP_ONLY_TYPES:
        print(f"{data_type:36} {probe_rollup(token, data_type)}", flush=True)
    print(f"\n生データの保存先: {OUT}")


if __name__ == "__main__":
    main()
