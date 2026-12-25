"""環境変数から設定を読む。手元では data/ の JSON も使える。"""
import json
import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Config:
    data_dir: Path
    db_path: Path
    tz: ZoneInfo | timezone
    interval_minutes: int
    goals_path: Path

    @staticmethod
    def load() -> "Config":
        data_dir = Path(os.environ.get("DATA_DIR", "data"))
        return Config(
            data_dir=data_dir,
            db_path=Path(os.environ.get("DB_PATH", data_dir / "health.db")),
            tz=ZoneInfo(os.environ.get("TZ_NAME", "Asia/Tokyo")),
            interval_minutes=int(os.environ.get("SYNC_INTERVAL_MINUTES", "60")),
            goals_path=Path(os.environ.get("GOALS_PATH", data_dir / "goals.json")),
        )


def load_credentials(data_dir: Path) -> dict[str, str]:
    """OAuth のクライアントと refresh token。環境変数を優先し、なければ data/ のファイルを読む。"""
    cred = {
        "client_id": os.environ.get("GOOGLE_CLIENT_ID"),
        "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET"),
        "refresh_token": os.environ.get("GOOGLE_REFRESH_TOKEN"),
    }
    client_file = data_dir / "client_secret.json"
    if not (cred["client_id"] and cred["client_secret"]) and client_file.exists():
        conf = json.loads(client_file.read_text())
        conf = conf.get("web") or conf.get("installed")
        cred["client_id"], cred["client_secret"] = conf["client_id"], conf["client_secret"]
    token_file = data_dir / "token.json"
    if not cred["refresh_token"] and token_file.exists():
        cred["refresh_token"] = json.loads(token_file.read_text())["refresh_token"]
    missing = [k for k, v in cred.items() if not v]
    if missing:
        raise SystemExit(f"認証情報がありません: {', '.join(missing)}")
    return cred
