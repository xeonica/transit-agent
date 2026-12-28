"""서울 — 공공데이터포털의 서울특별시 버스 API, 서울 열린데이터광장 승하차, SGIS 인구.

노선·정류소·도착 필드 이름은 공공데이터포털 상세 페이지에서 확인했다(README 의 'API' 표).
승하차(CardBusTimeNew)의 서비스명·필드명은 공식 페이지에서 직접 확인하지 못해, 이름이 조금 달라도 읽히게 했다.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

from .. import geo
from ..http import ApiError, Client, TransitError, key, num, parse_xml
from ..model import Leg, Ridership, Route, Stop
from . import places
from .base import Provider

BUS = "http://ws.bus.go.kr/api/rest"
OPEN = "http://openapi.seoul.go.kr:8088"
TYPES = {"1": "공항", "2": "마을", "3": "간선", "4": "지선", "5": "순환", "6": "광역", "7": "인천", "8": "경기", "0": "공용"}
DAY = 86400


def _hhmm(s):
    """'20261228041500' 또는 '04:15' → '04:15'"""
    s = str(s or "").strip()
    if re.fullmatch(r"\d{14}|\d{12}", s):
        return f"{s[8:10]}:{s[10:12]}"
    return s if re.fullmatch(r"\d{1,2}:\d{2}", s) else None


_WORDS = {w: i for i, w in enumerate(
    "MIDNIGHT ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN FIFTEEN SIXTEEN "
    "SEVENTEEN EIGHTEEN NINETEEN TWENTY TWENTY_ONE TWENTY_TWO TWENTY_THREE".split())}


def _hour(name: str) -> tuple[int | None, str]:
    """시간대 칸 이름 → (시, on/off). HR_7_GET_ON_NOPE 꼴과 옛 SEVEN_RIDE_NUM 꼴을 모두 읽는다."""
    way = "off" if re.search("GET_?OFF|ALIGHT", name) else "on" if re.search("GET_?ON|RIDE", name) else ""
    if not way:
        return None, ""
    m = re.search(r"(?<!\d)(\d{1,2})(?!\d)", name)
    if m and int(m[1]) <= 24:
        return int(m[1]) % 24, way
    w = re.split("_?(?:GET|RIDE|ALIGHT)", name)[0]
    return _WORDS.get(w), way


def _first(r: dict, *names) -> str:
    return next((str(r[n]).strip() for n in names if r.get(n) not in (None, "")), "")


class SeoulProvider(Provider):
    city, label = "seoul", "서울"

    def __init__(self, client: Client | None = None):
        self.http = client or Client()

    def _bus(self, path: str, ttl: int = 0, **params) -> list[dict]:
        text = self.http.get(f"{BUS}/{path}", {"serviceKey": key("DATA_GO_KR_KEY"), **params}, as_json=False, ttl=ttl)
        root = parse_xml(text)
        code = (root.findtext(".//headerCd") or "0").strip()
        if code == "4":                      # 결과 없음
            return []
        if code != "0":
            raise ApiError(f"서울 버스 API 오류 {code}: {root.findtext('.//headerMsg')}")
        return [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("itemList")]

    def search_routes(self, keyword):
        if not keyword:
            raise TransitError("노선 번호를 넣어 주세요(예: 성북02, 273)")
        return [{"id": r["busRouteId"], "name": r["busRouteNm"], "type": TYPES.get(r.get("routeType"), r.get("routeType")),
                 "from": r.get("stStationNm"), "to": r.get("edStationNm"), "headway_min": num(r.get("term")),
                 "_raw": r} for r in self._bus("busRouteInfo/getBusRouteList", DAY, strSrch=keyword)]

    def route(self, name_or_id):
        if re.fullmatch(r"\d{9}", str(name_or_id)):
            info = self._bus("busRouteInfo/getRouteInfo", DAY, busRouteId=name_or_id)
            if not info:
                raise TransitError(f"서울: 노선 id {name_or_id} 가 없습니다")
            i = info[0]
        else:
            i = self.pick(name_or_id)["_raw"]
        rid = i["busRouteId"]
        rows = sorted(self._bus("busRouteInfo/getStaionByRoute", DAY, busRouteId=rid), key=lambda r: num(r.get("seq"), int) or 0)
        legs = []
        for n, r in enumerate(rows):
            lon, lat = num(r.get("gpsX")), num(r.get("gpsY"))
            if not lat or not lon:
                continue
            ars = r.get("arsId") or r.get("stationNo") or ""
            legs.append(Leg(Stop(r.get("station") or f"{rid}-{n}", r.get("stationNm", ""), lat, lon, "" if ars == "0" else ars),
                            (num(r.get("fullSectDist")) or None) if legs else None,
                            speed_kmh=(num(r.get("sectSpd")) or None) if legs else None, turn=r.get("transYn") == "Y"))
        if len(legs) < 2:
            raise TransitError(f"서울: {i.get('busRouteNm')} 노선의 정류소 자료가 비어 있습니다")
        path = [(num(p.get("gpsY")), num(p.get("gpsX")))
                for p in self._bus("busRouteInfo/getRoutePath", DAY, busRouteId=rid)]
        return Route(rid, i.get("busRouteNm", rid), TYPES.get(i.get("routeType"), ""), legs, headway_min=num(i.get("term")) or None,
                     first=_hhmm(i.get("firstBusTm")), last=_hhmm(i.get("lastBusTm")),
                     path=[p for p in path if p[0] and p[1]], length_km=num(i.get("length")) or None,
                     source="서울특별시_노선정보조회 서비스")

    def search_stops(self, keyword):
        return [Stop(r.get("stId", ""), r.get("stNm", ""), num(r.get("tmY")) or 0, num(r.get("tmX")) or 0,
                     "" if r.get("arsId") == "0" else r.get("arsId", ""))
                for r in self._bus("stationinfo/getStationByName", DAY, stSrch=keyword)]

    def find_stop(self, name):
        try:
            s = super().find_stop(name)
        except TransitError:
            s = None
        return s or places.kakao(self.http, name)

    def arrivals(self, route, stop=None):
        r = route if re.fullmatch(r"\d{9}", str(route)) else self.pick(route)["id"]
        out = []
        for x in self._bus("arrive/getArrInfoByRouteAll", busRouteId=r):
            if stop and stop not in x.get("stNm", "") and stop not in (x.get("arsId"), x.get("stId")):
                continue
            out.append({"route": x.get("rtNm"), "stop": x.get("stNm"), "ars": x.get("arsId"),
                        "first_bus": x.get("arrmsg1"), "second_bus": x.get("arrmsg2"), "as_of": x.get("mkTm")})
        return out

    def ridership(self, route, month=None):
        month = month or self._last_month()
        if not re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", month):
            raise TransitError("month 는 202611 같은 여섯 자리여야 합니다")
        k, svc, rows, start = key("SEOUL_DATA_KEY"), "CardBusTimeNew", [], 1
        while True:
            d = self.http.get(f"{OPEN}/{k}/json/{svc}/{start}/{start + 999}/{month}/{route.name}", ttl=DAY)
            body = d.get(svc) or {}
            res = body.get("RESULT") or d.get("RESULT") or {}
            if res.get("CODE") not in (None, "INFO-000"):
                if res.get("CODE") == "INFO-200":
                    raise TransitError(f"{month} {route.name} 승하차 자료가 없습니다")
                raise ApiError(f"서울 열린데이터광장 {res.get('CODE')}: {res.get('MESSAGE')}")
            rows += body.get("row") or []
            if start + 999 >= int(body.get("list_total_count") or 0):
                break
            start += 1000
        return self.parse_ridership(route, month, rows)

    @staticmethod
    def parse_ridership(route: Route, month: str, rows: list[dict]) -> Ridership:
        days = calendar.monthrange(int(month[:4]), int(month[4:]))[1]
        rd = Ridership(month, days, source="서울시 버스노선별 정류장별 시간대별 승하차 인원 정보")
        by_ars = {l.stop.ars.zfill(5): l.stop.id for l in route.legs if l.stop.ars}
        ids = {l.stop.id for l in route.legs}
        for r in rows:
            if (_first(r, "RTE_NO", "BUS_ROUTE_NO") or route.name) != route.name:
                continue
            on, off = [0.0] * 24, [0.0] * 24
            seen = False
            for f, v in r.items():
                h, way = _hour(f)
                if h is not None:
                    seen = True
                    (on if way == "on" else off)[h] += (num(v) or 0) / days
            if not seen:
                raise ApiError("승하차 응답의 칸 이름이 예상과 다릅니다: " + ", ".join(list(r)[:12]))
            raw = _first(r, "STOPS_ID", "STND_BSST_ID")
            ars = _first(r, "STOPS_ARS_NO", "BSST_ARS_NO").zfill(5)
            sid = raw if raw in ids else by_ars.get(ars, raw or ars)
            rd.board[sid] = [a + b for a, b in zip(rd.board.get(sid, [0.0] * 24), on)]
            rd.alight[sid] = [a + b for a, b in zip(rd.alight.get(sid, [0.0] * 24), off)]
            rd.names[sid] = _first(r, "SBWY_STNS_NM", "BUS_STA_NM", "STOPS_NM") or sid
        if not rd.board:
            raise TransitError(f"{month} {route.name} 승하차 자료가 없습니다")
        return rd

    @staticmethod
    def _last_month(today: dt.date | None = None) -> str:
        """매달 5일쯤 지난달 자료가 올라오므로 그 전에는 두 달 전을 쓴다."""
        t = today or dt.date.today()
        n = t.year * 12 + t.month - 1 - (1 if t.day >= 8 else 2)
        return f"{n // 12}{n % 12 + 1:02d}"

    def population(self, stops, buffer_m):
        return places.sgis_cells(self.http, stops, buffer_m)
