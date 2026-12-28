import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TRANSIT_NO_DOTENV"] = "1"
from transit.http import KEYS  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    """시험은 실제 키도 인터넷도 쓰지 않는다."""
    for k in [*KEYS, "TRANSIT_TOKEN", "TRANSIT_PUBLIC_URL", "VERCEL_PROJECT_PRODUCTION_URL"]:
        monkeypatch.delenv(k, raising=False)
    import requests
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: pytest.fail("시험이 인터넷에 접속하려 했습니다"))
    from transit import server
    monkeypatch.setattr(server, "OUT", tmp_path)


class FakeHttp:
    """주소에 들어 있는 말로 모의 응답을 고른다."""

    def __init__(self, table):
        self.table, self.calls = table, []

    def get(self, url, params=None, headers=None, as_json=True, ttl=0):
        self.calls.append((url, params or {}))
        for k, v in self.table.items():
            if k in url:
                return v(params or {}) if callable(v) else v
        raise AssertionError(f"모의 응답 없음: {url}")
