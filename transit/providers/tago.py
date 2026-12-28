"""전국 버스 — 국토교통부 TAGO. 구간거리·승하차는 주지 않으므로 길이는 추정으로 나온다."""
from __future__ import annotations

import re

from ..http import ApiError, Client, TransitError, key, num
from ..model import Leg, Route, Stop
from . import places
from .base import Provider

URL = "https://apis.data.go.kr/1613000/BusRouteInfoInqireService"


def _call(http: Client, op: str, **params) -> list[dict]:
    rows, page = [], 1
    while True:
        d = http.get(f"{URL}/{op}", {"serviceKey": key("DATA_GO_KR_KEY"), "_type": "json", "numOfRows": 500,
                                     "pageNo": page, **params}, ttl=86400)
        res = d.get("response") or {}
        head = res.get("header") or {}
        if str(head.get("resultCode", "00")) not in ("00", "0"):
            raise ApiError(f"TAGO 오류 {head.get('resultCode')}: {head.get('resultMsg')}")
        body = res.get("body") or {}
        item = (body.get("items") or {}).get("item") if isinstance(body.get("items"), dict) else None
        got = [item] if isinstance(item, dict) else item or []
        rows += got
        if not got or len(rows) >= int(body.get("totalCount") or 0):
            return rows
        page += 1


def cities(http: Client | None = None) -> list[dict]:
    return [{"city": f"tago:{r['citycode']}", "name": r["cityname"]} for r in _call(http or Client(), "getCtyCodeList")]


def _hhmm(s):
    s = str(s or "").zfill(4)
    return f"{s[:2]}:{s[2:]}" if re.fullmatch(r"\d{4}", s) and s != "0000" else None


class TagoProvider(Provider):
    def __init__(self, code: str, client: Client | None = None):
        self.code, self.http = code, client or Client()
        self.city, self.label = f"tago:{code}", f"TAGO 도시코드 {code}"

    def search_routes(self, keyword):
        return [{"id": r["routeid"], "name": str(r["routeno"]), "type": r.get("routetp"), "from": r.get("startnodenm"),
                 "to": r.get("endnodenm"), "headway_min": None, "_raw": r}
                for r in _call(self.http, "getRouteNoList", cityCode=self.code, routeNo=keyword)]

    def route(self, name_or_id):
        try:
            p = self.pick(name_or_id)
            rid = p["id"]
        except TransitError:
            if not re.match(r"^[A-Z]{2,}\d", str(name_or_id)):
                raise
            rid = name_or_id
        info = (_call(self.http, "getRouteInfoIem", cityCode=self.code, routeId=rid) or [{}])[0]
        rows = _call(self.http, "getRouteAcctoThrghSttnList", cityCode=self.code, routeId=rid)
        rows.sort(key=lambda r: num(r.get("nodeord"), int) or 0)
        legs, prev = [], None
        for r in rows:
            lat, lon = num(r.get("gpslati")), num(r.get("gpslong"))
            if not lat or not lon:
                continue
            way = str(r.get("updowncd", ""))
            legs.append(Leg(Stop(str(r["nodeid"]), str(r.get("nodenm", "")), lat, lon, str(r.get("nodeno") or "")),
                            turn=bool(legs) and prev is not None and way != prev and not any(l.turn for l in legs)))
            prev = way
        if len(legs) < 2:
            raise TransitError(f"TAGO: {name_or_id} 노선의 정류소 자료가 없습니다")
        return Route(rid, str(info.get("routeno", name_or_id)), str(info.get("routetp", "")), legs,
                     headway_min=num(info.get("intervaltime")) or None, first=_hhmm(info.get("startvehicletime")),
                     last=_hhmm(info.get("endvehicletime")), source="국토교통부_(TAGO)_버스노선정보")

    def find_stop(self, name):
        return places.kakao(self.http, name)

    def population(self, stops, buffer_m):
        return places.sgis_cells(self.http, stops, buffer_m)
