"""모의 응답 시험. 공식 상세 페이지에 적힌 칸 이름으로 만든 가짜 값이며, 실제 API 응답을 녹음한 것이 아니다."""
import datetime as dt

import pytest
from conftest import FakeHttp

from transit import http, providers
from transit.http import ApiError, MissingKey, TransitError, mask
from transit.providers.seoul import SeoulProvider, _hour
from transit.providers.tago import TagoProvider


def xml(*items, code="0"):
    body = "".join("<itemList>" + "".join(f"<{k}>{v}</{k}>" for k, v in i.items()) + "</itemList>" for i in items)
    return f"<ServiceResult><msgHeader><headerCd>{code}</headerCd><headerMsg>m</headerMsg></msgHeader><msgBody>{body}</msgBody></ServiceResult>"


ST = [dict(seq=i + 1, station=f"10000000{i}", stationNm=n, gpsX=127 + i * .003, gpsY=37.58, arsId=f"0800{i}", fullSectDist=0 if i == 0 else 300,
           sectSpd=0 if i == 0 else 15, transYn="Y" if i == 2 else "N") for i, n in enumerate("가나다라")]
SEOUL = {"getBusRouteList": xml(dict(busRouteId="107900001", busRouteNm="모의01", routeType="2", stStationNm="가", edStationNm="다", term="12",
                                     length="0.9", firstBusTm="20261228060000", lastBusTm="20261228230000")),
         "getStaionByRoute": xml(*ST), "getRoutePath": xml(*[dict(gpsX=s["gpsX"], gpsY=s["gpsY"]) for s in ST]),
         "getArrInfoByRouteAll": xml(dict(rtNm="모의01", stNm="가", arsId="08000", arrmsg1="3분후", arrmsg2="15분후", mkTm="t"))}


@pytest.fixture
def seoul(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fake%2Bkey%3D%3D")
    monkeypatch.setenv("SEOUL_DATA_KEY", "fakeseoulkey")
    return SeoulProvider(FakeHttp(dict(SEOUL)))


def test_seoul_route(seoul):
    r = seoul.route("모의01")
    assert (r.kind, r.headway_min, r.headway_kind, r.first, r.last, r.length_km) == ("마을", 12, "제공", "06:00", "23:00", .9)
    assert [l.stop.name for l in r.legs] == list("가나다라") and r.legs[1].dist_m == 300 and r.legs[2].turn
    assert seoul.http.calls[0][1]["serviceKey"] == "fake+key=="      # Encoding 키를 넣어도 두 번 인코딩하지 않는다
    assert seoul.arrivals("모의01", "가")[0]["first_bus"] == "3분후"


def test_seoul_error_and_empty(seoul):
    seoul.http.table["getBusRouteList"] = xml(code="4")
    with pytest.raises(TransitError):
        seoul.route("없음")
    seoul.http.table["getBusRouteList"] = xml(code="7")
    with pytest.raises(ApiError):
        seoul.route("모의01")


@pytest.mark.parametrize("name,want", [("HR_7_GET_ON_NOPE", (7, "on")), ("HR_23_GET_OFF_NOPE", (23, "off")), ("SEVEN_RIDE_NUM", (7, "on")),
                                       ("TWENTY_ONE_ALIGHT_NUM", (21, "off")), ("MIDNIGHT_RIDE_NUM", (0, "on")), ("USE_YM", (None, ""))])
def test_hour_columns(name, want):
    assert _hour(name) == want


def test_seoul_ridership_paged_and_daily(seoul):
    def page(url_rows):
        return {"CardBusTimeNew": {"list_total_count": 1, "RESULT": {"CODE": "INFO-000"}, "row": url_rows}}
    seoul.http.table["CardBusTimeNew"] = page([dict(RTE_NO="모의01", STOPS_ARS_NO="8000", STOPS_ID="x", SBWY_STNS_NM="가", HR_7_GET_ON_NOPE=300, HR_7_GET_OFF_NOPE=60)])
    rd = seoul.ridership(seoul.route("모의01"), "202611")
    assert rd.board["100000000"][7] == 10 and rd.alight["100000000"][7] == 2     # 11월은 30일
    seoul.http.table["CardBusTimeNew"] = page([dict(RTE_NO="모의01", NEW_NAME=1)])
    with pytest.raises(ApiError, match="칸 이름"):
        seoul.ridership(seoul.route("모의01"), "202611")


def test_last_month():
    f = SeoulProvider._last_month
    assert f(dt.date(2026, 12, 28)) == "202611" and f(dt.date(2027, 1, 4)) == "202611" and f(dt.date(2027, 1, 9)) == "202612"


def test_tago(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fakefakekey")
    j = lambda it: {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": it}, "totalCount": len(it)}}}
    p = TagoProvider("25", FakeHttp({
        "getRouteNoList": j([dict(routeid="DJB1", routeno=1, routetp="간선", startnodenm="가", endnodenm="나")]),
        "getRouteInfoIem": j([dict(routeno=1, routetp="간선", intervaltime=15, startvehicletime=530, endvehicletime="2230")]),
        "getRouteAcctoThrghSttnList": j([dict(nodeid=f"N{i}", nodenm=str(i), nodeord=i, gpslati=36.3 + i * .003, gpslong=127.4, updowncd=int(i > 2)) for i in range(5)])}))
    r = p.route("1")
    assert (r.headway_min, r.first, r.last, len(r.legs)) == (15, "05:30", "22:30", 5) and sum(l.turn for l in r.legs) == 1


def test_missing_key_never_falls_back_to_sample():
    with pytest.raises(MissingKey, match="DATA_GO_KR_KEY"):
        providers.get("seoul").route("273")


def test_mask_all_forms(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "ab%2Bcd%3D%3Dxyz")
    for form in ("ab%2Bcd%3D%3Dxyz", "ab+cd==xyz"):
        assert "cd" not in mask(f"오류 {form} 끝")


def test_network_failure_hides_key(monkeypatch):
    import requests
    monkeypatch.setenv("SEOUL_DATA_KEY", "topsecretkey")

    def boom(*a, **k):
        raise requests.ConnectionError("http://x/topsecretkey/json")
    monkeypatch.setattr(requests.Session, "get", boom)
    with pytest.raises(ApiError) as e:
        http.Client(retries=0).get("http://x/topsecretkey/json")
    assert "topsecretkey" not in str(e.value)
