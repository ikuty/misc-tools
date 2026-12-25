"""Google Health API の最小クライアント。再試行・レート制限・ページ送りを担当する。"""
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = "https://oauth2.googleapis.com/token"
BASE = "https://health.googleapis.com/v4/users/me/dataTypes"
MIN_INTERVAL = 0.5  # 秒。未審査アプリの上限(ユーザーあたり毎秒2.5回)より下に抑える
RETRY_STATUS = {429, 500, 502, 503, 504}
ATTEMPTS = 6


class ApiError(Exception):
    pass


class AuthError(ApiError):
    """refresh token が使えない。再同意が必要。"""


class Client:
    def __init__(self, credentials: dict[str, str]):
        self.credentials = credentials
        self.token = None
        self.expires_at = 0.0
        self.last_request = 0.0

    def _send(self, url, data=None, headers=None):
        """(status, JSON) を返す。一時的な失敗は指数バックオフで再試行する。"""
        for attempt in range(ATTEMPTS):
            time.sleep(max(0.0, self.last_request + MIN_INTERVAL - time.monotonic()))
            self.last_request = time.monotonic()
            try:
                req = urllib.request.Request(url, data, headers or {})
                with urllib.request.urlopen(req, timeout=60) as res:
                    return res.status, json.load(res)
            except urllib.error.HTTPError as e:
                status, raw = e.code, e.read().decode(errors="replace")
                if status not in RETRY_STATUS or attempt == ATTEMPTS - 1:
                    try:
                        return status, json.loads(raw)
                    except json.JSONDecodeError:
                        return status, {"error": raw[:200]}
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == ATTEMPTS - 1:
                    raise ApiError(f"接続に失敗しました: {e}") from e
            time.sleep(2**attempt + random.random())

    def _access_token(self):
        if self.token and time.monotonic() < self.expires_at:
            return self.token
        form = {**self.credentials, "grant_type": "refresh_token"}
        status, res = self._send(TOKEN_URL, urllib.parse.urlencode(form).encode())
        if status != 200:
            error = f"トークンを更新できません ({status}): {res.get('error')}"
            raise AuthError(error) if res.get("error") == "invalid_grant" else ApiError(error)
        self.token = res["access_token"]
        self.expires_at = time.monotonic() + res.get("expires_in", 3600) - 300
        return self.token

    def _call(self, url, body=None):
        headers = {"Authorization": f"Bearer {self._access_token()}", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        status, res = self._send(url, data, headers)
        if status != 200:
            err = res.get("error")
            if isinstance(err, dict):
                err = f"{err.get('status')}: {err.get('message')}"
            raise ApiError(f"{status} {str(err)[:300]}")
        return res

    def reconcile_or_list(self, data_type, method, filter_text, page_size):
        """method は "reconcile"(データ元を統合)か "list"。"""
        suffix = ":reconcile" if method == "reconcile" else ""
        params = {"filter": filter_text, "pageSize": page_size}
        while True:
            res = self._call(f"{BASE}/{data_type}/dataPoints{suffix}?{urllib.parse.urlencode(params)}")
            yield from res.get("dataPoints", [])
            if not res.get("nextPageToken"):
                return
            params["pageToken"] = res["nextPageToken"]

    def rollup(self, data_type, method, body):
        """method は "rollUp" か "dailyRollUp"。"""
        body = dict(body)
        while True:
            res = self._call(f"{BASE}/{data_type}/dataPoints:{method}", body)
            yield from res.get("rollupDataPoints", [])
            if not res.get("nextPageToken"):
                return
            body["pageToken"] = res["nextPageToken"]
