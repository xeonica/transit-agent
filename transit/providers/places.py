"""장소 좌표(카카오)와 행정동 인구(SGIS)."""
from __future__ import annotations

import datetime as dt
import math
import os

from .. import geo
from ..http import ApiError, Client, MissingKey, key, num
from ..model import Cell, Stop

SGIS = "https://sgisapi.kostat.go.kr/OpenAPI3"


def kakao(http: Client, name: str) -> Stop | None:
    try:
        k = key("KAKAO_REST_KEY")
    except MissingKey:
        return None
    d = http.get("https://dapi.kakao.com/v2/local/search/keyword.json", {"query": name, "size": 5},
                 headers={"Authorization": f"KakaoAK {k}"}, ttl=86400)
    hits = [x for x in d.get("documents", []) if x["place_name"].replace(" ", "") == name.replace(" ", "")]
    if not hits:
        return None
    return Stop(f"kakao-{hits[0]['id']}", hits[0]["place_name"], float(hits[0]["y"]), float(hits[0]["x"]))


def _sgis(http: Client, path: str, **params) -> dict:
    d = http.get(f"{SGIS}/{path}", params, ttl=3000)
    if str(d.get("errCd", 0)) not in ("0", "-100"):
        raise ApiError(f"SGIS 오류 {d.get('errCd')}: {d.get('errMsg')}")
    return d


def sgis_cells(http: Client, stops: list[Stop], buffer_m: float, step: float = 100) -> list[Cell]:
    """정류장 둘레 행정동의 인구를 경계 안에 고르게 나눠 step(m) 격자로 만든다. 고르게 나눴으므로 추정이다."""
    tok = _sgis(http, "auth/authentication.json", consumer_key=key("SGIS_CONSUMER_KEY"),
                consumer_secret=key("SGIS_CONSUMER_SECRET"))["result"]["accessToken"]
    codes: dict[str, str] = {}
    for s in _spread(stops, 400):
        r = _sgis(http, "addr/rgeocodewgs84.json", accessToken=tok, x_coor=s.lon, y_coor=s.lat, addr_type=20).get("result")
        for x in r or []:
            if x.get("emdong_cd"):
                codes[x["sido_cd"] + x["sgg_cd"] + x["emdong_cd"]] = x.get("emdong_nm", "")
    year = int(os.environ.get("TRANSIT_SGIS_YEAR") or dt.date.today().year - 2)
    out = []
    for cd, nm in codes.items():
        st = (_sgis(http, "stats/population.json", accessToken=tok, year=year, adm_cd=cd, low_search=0).get("result") or [{}])[0]
        pop = num(st.get("tot_ppltn"))
        gj = _sgis(http, "boundary/hadmarea.geojson", accessToken=tok, year=year, adm_cd=cd, low_search=0)
        rings = []
        for f in gj.get("features", []):
            g = f["geometry"]
            for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
                rings.append([geo.utmk_to_wgs84(x, y) for x, y in poly[0]])
        if pop and rings:
            out += spread_pop(rings, pop, nm or cd, step)
    return out


def _spread(stops: list[Stop], gap: float) -> list[Stop]:
    keep: list[Stop] = []
    for s in stops:
        if all(geo.dist(s.pos, k.pos) > gap for k in keep):
            keep.append(s)
    return keep


def spread_pop(rings: list[list[geo.LatLon]], pop: float, zone: str, step: float) -> list[Cell]:
    lats, lons = [p[0] for r in rings for p in r], [p[1] for r in rings for p in r]
    dlat = step / 111_200
    dlon = dlat / math.cos(math.radians(min(lats)))
    pts = []
    la = min(lats) + dlat / 2
    while la < max(lats):
        lo = min(lons) + dlon / 2
        while lo < max(lons):
            if any(geo.point_in_ring((la, lo), r) for r in rings):
                pts.append((la, lo))
            lo += dlon
        la += dlat
    return [Cell(a, b, pop / len(pts), zone) for a, b in pts]
