"""공공 API 호출 공통부 — 키는 환경변수에서만 읽고, 오류 문구에서는 가린다."""
from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote

import requests

KEYS = {
    "DATA_GO_KR_KEY": "공공데이터포털 일반 인증키 — 서울 버스 노선·정류소·도착, TAGO 전국 버스",
    "SEOUL_DATA_KEY": "서울 열린데이터광장 인증키 — 버스 노선별·정류장별 시간대별 승하차",
    "SGIS_CONSUMER_KEY": "통계지리정보 SGIS 서비스 ID — 행정동 인구·경계",
    "SGIS_CONSUMER_SECRET": "통계지리정보 SGIS 보안키",
    "KAKAO_REST_KEY": "카카오 REST API 키 — 장소 이름을 좌표로(신설 정류장 위치 잡기, 선택)",
}


class TransitError(Exception):
    """사용자에게 그대로 보여도 되는 오류."""


class MissingKey(TransitError):
    def __init__(self, env: str):
        self.env = env
        super().__init__(f"환경변수 {env} 가 없습니다({KEYS.get(env, '')}). "
                         "키 없이 써 보려면 city='sample' 로 샘플 노선망을 쓰세요.")


class ApiError(TransitError):
    pass


def load_dotenv(path: str | Path | None = None) -> None:
    """저장소 맨 위 .env(이름=값)로 빈 환경변수만 채운다. 값은 어디에도 출력하지 않는다."""
    p = Path(path or os.environ.get("TRANSIT_DOTENV") or Path(__file__).resolve().parents[1] / ".env")
    if os.environ.get("TRANSIT_NO_DOTENV") or not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip("\"'")
            if k in KEYS or k.startswith("TRANSIT_"):
                if v and not os.environ.get(k):
                    os.environ[k] = v


def key(env: str) -> str:
    v = os.environ.get(env, "").strip()
    if not v:
        raise MissingKey(env)
    # 공공데이터포털은 Encoding/Decoding 두 가지를 준다. 어느 쪽을 넣어도 되게 풀어 둔다.
    return unquote(v) if env == "DATA_GO_KR_KEY" and "%" in v else v


def mask(text: str) -> str:
    for env in list(KEYS) + ["TRANSIT_TOKEN"]:
        v = os.environ.get(env, "").strip()
        if len(v) >= 6:
            for form in {v, unquote(v), quote(v, safe=""), quote(unquote(v), safe="")}:
                text = text.replace(form, "***")
    return text


class Client:
    """GET 전용. 노선처럼 잘 안 바뀌는 자료는 메모리에 잠깐 둔다(일 호출 한도 절약)."""

    def __init__(self, timeout: int = 15, retries: int = 1):
        self.timeout, self.retries = timeout, retries
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "transit-agent/0.1"
        self._memo: dict = {}

    def get(self, url: str, params: dict | None = None, headers: dict | None = None,
            as_json: bool = True, ttl: int = 0):
        params = params or {}
        memo_key = (url, tuple(sorted((k, str(v)) for k, v in params.items())), as_json)
        hit = self._memo.get(memo_key)
        if ttl and hit and time.time() - hit[0] < ttl:
            return hit[1]
        err = ""
        for i in range(self.retries + 1):
            try:
                r = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                err = mask(f"{type(e).__name__}: {e}")
                time.sleep(0.5 * (i + 1))
                continue
            if r.status_code >= 400:
                raise ApiError(mask(f"HTTP {r.status_code}: {r.text[:200]}"))
            if as_json:
                try:
                    data = r.json()
                except ValueError:
                    raise ApiError(mask(f"JSON 이 아닌 응답: {r.text[:200]}")) from None
            else:
                data = r.text
            if ttl:
                self._memo[memo_key] = (time.time(), data)
            return data
        raise ApiError(f"연결 실패: {err}")


def parse_xml(text: str) -> ET.Element:
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ApiError("허용하지 않는 XML 응답입니다")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ApiError(mask(f"XML 이 아닌 응답: {text[:200]}")) from None
    code = root.findtext(".//returnReasonCode")
    if code and code not in ("00", "0"):
        raise ApiError(mask(f"공공데이터포털 오류 {code}: {root.findtext('.//returnAuthMsg') or root.findtext('.//errMsg')}"))
    return root


def num(s, cast=float):
    try:
        return cast(float(str(s).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None
