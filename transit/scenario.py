"""노선 개편안 적용과 전후 비교."""
from __future__ import annotations

import copy
import difflib
import math
import re

from . import geo
from .analysis import Params, assumptions, clusters, covered, network_measures, route_measures
from .http import TransitError
from .model import Leg, Ridership, Route, Stop
from .provenance import ASSUME, CALC, EST, q

OPS = {
    "remove_stop": "정류장 빼기 — route, stop",
    "add_stop": "정류장 넣기 — route, stop(이름 또는 {name,lat,lon}), after(이 정류장 다음)",
    "reroute": "가는 길 전체를 새로 정하기 — route, stops(순서대로), mirror(기본 true: 돌아올 때 같은 길)",
    "new_route": "노선 신설 — name, stops, headway_min, first, last, length_km(발표값이 있으면), mirror",
    "set_headway": "배차간격 바꾸기 — route, headway_min",
    "set_vehicles": "운행 대수를 정하고 배차간격 구하기 — route, vehicles",
    "remove_route": "노선 없애기 — route",
}
_norm = lambda s: re.sub(r"[\s.·,()\-]", "", s or "").lower()


class Editor:
    def __init__(self, routes: list[Route], find_stop=None):
        self.routes = copy.deepcopy(routes)
        self.find = find_stop            # 이름 → Stop | None (도시 자료에서 찾기)
        self.touched: list[str] = []
        self.fixed_vehicles: dict[str, int] = {}
        self._new = 0

    def route(self, name) -> Route:
        hits = [r for r in self.routes if name in (r.id, r.name) or _norm(r.name) == _norm(str(name))]
        if len(hits) != 1:
            raise TransitError(f"'{name}' 노선을 분석 대상에서 찾지 못했습니다. 있는 노선: {', '.join(r.name for r in self.routes)}")
        return hits[0]

    def _known(self) -> list[Stop]:
        return list({l.stop.id: l.stop for r in self.routes for l in r.legs}.values())

    def stop(self, s, prefer: Route | None = None, avoid: str | None = None) -> Stop:
        if isinstance(s, dict):
            try:
                name, lat, lon = str(s["name"]), float(s["lat"]), float(s["lon"])
            except (KeyError, TypeError, ValueError):
                raise TransitError("새 정류장은 {name, lat, lon} 모양이어야 합니다") from None
            if not (33 <= lat <= 39 and 124 <= lon <= 132):
                raise TransitError(f"{name}: 좌표가 국내 범위를 벗어났습니다(lat {lat}, lon {lon})")
            for k in self._known():
                if k.name == name and geo.dist(k.pos, (lat, lon)) < 5:
                    return k
            self._new += 1
            return Stop(f"new-{self._new}", name, lat, lon)
        pool = ([l.stop for l in prefer.legs] if prefer else []) + self._known()
        hits = [x for x in pool if s in (x.id, x.ars) or _norm(x.name) == _norm(str(s))]
        if hits:
            return next((h for h in hits if h.id != avoid), hits[0])
        found = self.find(str(s)) if self.find else None
        if found:
            return found
        near = difflib.get_close_matches(str(s), [k.name for k in self._known()], 3, 0.4)
        raise TransitError(f"'{s}' 정류장을 찾지 못했습니다." + (f" 비슷한 이름: {', '.join(near)}." if near else "")
                           + " 새 정류장이면 {name, lat, lon} 으로 넣어 주세요.")

    @staticmethod
    def _relink(old: Route, stops: list[Stop], turn: int | None) -> list[Leg]:
        """전부터 이어져 있던 구간은 실제 거리·속도를 그대로 쓰고, 새로 생긴 구간은 비워 둔다(추정 대상)."""
        have = {(a.stop.id, b.stop.id): b for a, b in zip(old.legs, old.legs[1:])}
        legs = []
        for i, s in enumerate(stops):
            k = have.get((stops[i - 1].id, s.id)) if i else None
            legs.append(Leg(s, k.dist_m if k else None, k.dist_kind if k else EST, k.speed_kmh if k else None, i == turn))
        return legs

    def _set(self, r: Route, stops: list[Stop], turn: int | None):
        stops = [s for i, s in enumerate(stops) if i == 0 or s.id != stops[i - 1].id]
        if len(stops) < 2:
            raise TransitError(f"{r.name}: 정류장이 2개보다 적게 남습니다")
        r.legs = self._relink(r, stops, turn)
        r.path, r.length_km, r.vehicles = [], None, None
        self._touch(r)

    def _touch(self, r: Route):
        if r.id not in self.touched:
            self.touched.append(r.id)

    def _loop(self, stops: list, base: Route | None, mirror: bool) -> tuple[list[Stop], int]:
        out = [self.stop(s, base) for s in stops]
        if len(out) < 2:
            raise TransitError("정류장을 2개 이상 순서대로 넣어 주세요")
        if not mirror:
            return out, None
        back = [self.stop(s.name, base, avoid=s.id) if not s.id.startswith("new-") else s for s in reversed(out[:-1])]
        return out + back, len(out) - 1

    def apply(self, e: dict):
        op = e.get("op")
        if op not in OPS:
            raise TransitError(f"모르는 변경 '{op}'. 쓸 수 있는 것: {', '.join(OPS)}")
        try:
            getattr(self, "_" + op)(e)
        except KeyError as x:
            raise TransitError(f"{op}: {x.args[0]} 값이 빠졌습니다 ({OPS[op]})") from None

    def _remove_stop(self, e):
        r = self.route(e["route"])
        name = self.stop(e["stop"], r).name
        turn = r.legs[self._turn(r)].stop
        keep = [l.stop for l in r.legs if l.stop.name != name]
        if len(keep) == len(r.legs):
            raise TransitError(f"{r.name} 노선은 '{name}'에 서지 않습니다")
        self._set(r, keep, next((i for i, s in enumerate(keep) if s.id == turn.id), None))

    @staticmethod
    def _turn(r):
        from .analysis import turn_index
        return turn_index(r)

    def _add_stop(self, e):
        r = self.route(e["route"])
        new, after = self.stop(e["stop"], r), self.stop(e["after"], r).name
        t = self._turn(r)
        turn = r.legs[t].stop
        stops = [l.stop for l in r.legs]
        out, back = stops[:t + 1], stops[t + 1:]
        i = next((i for i, s in enumerate(out) if s.name == after), None)
        j = next((i for i, s in enumerate(back) if s.name == after), None)
        if i is None and j is None:
            raise TransitError(f"{r.name} 노선은 '{after}'에 서지 않습니다")
        if i is not None:
            out = out[:i + 1] + [new] + out[i + 1:]
            if i == t:
                turn = new
        if j is not None:                       # 돌아올 때는 순서가 반대
            back = back[:j] + [new] + back[j:]
        both = out + back
        self._set(r, both, next((k for k, s in enumerate(both) if s.id == turn.id and k), None))

    def _reroute(self, e):
        r = self.route(e["route"])
        self._set(r, *self._loop(e["stops"], r, e.get("mirror", True)))
        self._length(r, e)

    @staticmethod
    def _length(r, e):
        if e.get("length_km"):
            if not 0.2 < float(e["length_km"]) < 200:
                raise TransitError("length_km 값이 이상합니다")
            r.length_km, r.length_kind = float(e["length_km"]), EST

    def _new_route(self, e):
        name = str(e["name"])
        if any(_norm(r.name) == _norm(name) for r in self.routes):
            raise TransitError(f"'{name}' 노선이 이미 있습니다. 바꾸려면 reroute 를 쓰세요")
        stops, turn = self._loop(e["stops"], None, e.get("mirror", True))
        r = Route(f"new:{name}", name, e.get("kind", "신설안"), [Leg(s) for s in stops[:1]],
                  first=e.get("first"), last=e.get("last"), source="사용자 입력")
        self._set(r, stops, turn)
        self._headway(r, e["headway_min"])
        self._length(r, e)
        self.routes.append(r)

    @staticmethod
    def _headway(r, v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = 0
        if not 1 <= v <= 240:
            raise TransitError("배차간격은 1~240분 사이 숫자여야 합니다")
        r.headway_min, r.headway_kind = v, ASSUME

    def _set_headway(self, e):
        r = self.route(e["route"])
        self._headway(r, e["headway_min"])
        r.vehicles = None
        self.fixed_vehicles.pop(r.id, None)
        self._touch(r)

    def _set_vehicles(self, e):
        r = self.route(e["route"])
        if not isinstance(e["vehicles"], int) or not 1 <= e["vehicles"] <= 200:
            raise TransitError("운행 대수는 1~200 사이 정수여야 합니다")
        self.fixed_vehicles[r.id] = e["vehicles"]
        r.vehicles = None
        self._touch(r)

    def _remove_route(self, e):
        r = self.route(e["route"])
        self.routes.remove(r)
        self._touch(r)

    def solve_vehicles(self, p: Params):
        """대수를 정해 둔 노선은 한 바퀴 시간 ÷ 대수로 배차간격을 구한다."""
        for r in self.routes:
            if r.id in self.fixed_vehicles:
                r.headway_min = r.headway_min or 10
                cyc = route_measures(r, p)["cycle_min"]["value"]
                r.headway_min = math.ceil(cyc / self.fixed_vehicles[r.id] * 10) / 10
                r.headway_kind = EST


SHOW = ["length_km", "stop_count", "stop_spacing_m", "circuity", "overlap_pct", "run_min", "headway_min", "vehicles",
        "wait_min", "trips_day", "vehicle_km_day", "pop_served", "boardings_day"]
LABEL = {"length_km": "노선 길이(한 바퀴)", "stop_count": "정류장", "stop_spacing_m": "정류장 간격", "circuity": "굴곡도",
         "overlap_pct": "다른 노선과 겹침", "speed_kmh": "평균속도", "run_min": "한 바퀴 운행시간", "cycle_min": "회차 포함 시간",
         "headway_min": "배차간격", "vehicles": "필요한 차량", "vehicles_given": "기관이 밝힌 차량", "wait_min": "평균 대기",
         "trips_day": "하루 운행", "vehicle_km_day": "하루 운행거리", "pop_served": "도보권 인구", "pop_total": "분석 범위 인구",
         "boardings_day": "하루 승차", "boardings_per_km": "노선 1km당 승차", "boardings_per_vkm": "운행 1km당 승차",
         "rc_pct": "수입/비용", "direct_pct": "환승 없이 연결", "unlinked_pct": "연결 안 됨", "avg_transfers": "평균 환승",
         "fleet": "필요한 차량 합계"}


def _diff(b, a):
    if b and a and isinstance(b["value"], (int, float)) and isinstance(a["value"], (int, float)):
        return round(a["value"] - b["value"], 3)
    return None


def _rows(before: dict | None, after: dict | None, keys) -> list[dict]:
    out = []
    for k in keys:
        b, a = (before or {}).get(k), (after or {}).get(k)
        if b or a:
            out.append({"measure": k, "label": LABEL.get(k, k), "before": b, "after": a, "change": _diff(b, a)})
    return out


def compare(routes: list[Route], edits: list[dict], p: Params, cells=(), rides: dict[str, Ridership] | None = None,
            sample=False, find_stop=None, name="개편안") -> dict:
    """rides: 노선 id → 이용량. 결과의 모든 수치는 성격(제공·계산·추정·가정)을 달고 나간다."""
    p.check()
    if not edits:
        raise TransitError("변경 내용(edits)이 비어 있습니다")
    rides = rides or {}
    ed = Editor(routes, find_stop)
    for i, e in enumerate(edits, 1):
        try:
            ed.apply(e)
        except TransitError as x:
            raise TransitError(f"{i}번째 변경: {x}") from None
    ed.solve_vehicles(p)
    after = ed.routes
    B, A = {r.id: r for r in routes}, {r.id: r for r in after}

    per_route = []
    for rid in ed.touched:
        rb, ra = B.get(rid), A.get(rid)
        kw = dict(p=p, cells=cells, sample=sample, stop_line=True)
        mb = route_measures(rb, others=routes, rides=rides.get(rid), **kw) if rb else None
        ma = route_measures(ra, others=after, **kw) if ra else None
        row = {"route": (ra or rb).name, "status": "신설" if not rb else "폐지" if not ra else "변경",
               "rows": _rows(mb, ma, [k for k in SHOW if k != "boardings_day"])}
        if rb and rides.get(rid):
            kept = {l.stop.name for l in ra.legs} if ra else set()
            lost = {l.stop.id for l in rb.legs if l.stop.name not in kept}
            row["riders_at_dropped_stops"] = q(rides[rid].total(lost), "명/일", CALC,
                                               f"{rides[rid].month} 이 노선에서 빠지는 정류장의 하루 승차", sample)
        per_route.append(row)

    places = clusters(routes, after)
    mb, tb = network_measures(routes, places, p, cells, sample)
    ma, ta = network_measures(after, places, p, cells, sample)
    common = tb.keys() & ta.keys()             # 평균 환승은 전후 모두 이어지는 쌍만 비교
    for m, t in ((mb, tb), (ma, ta)):
        if "avg_transfers" in m:
            vals = [t[k] for k in common]
            m["avg_transfers"] = q(sum(vals) / len(vals) if vals else None, "회", CALC,
                                   "전후 모두 이어지는 정류장 쌍의 평균, 승객 수로 가중하지 않음", sample)

    def fleet(rs):
        v = [route_measures(r, p)["vehicles"]["value"] for r in rs]
        return q(sum(x for x in v if x) if any(v) else None, "대", EST,
                 "분석한 노선의 추정 소요대수 합" + (" (배차간격 자료 없는 노선 제외)" if None in v else ""), sample)

    def vkm(rs):
        v = [route_measures(r, p)["vehicle_km_day"]["value"] for r in rs]
        return q(sum(x for x in v if x) if any(v) else None, "km", EST, "분석한 노선의 하루 운행거리 합", sample)
    for m, rs in ((mb, routes), (ma, after)):
        m["fleet"], m["vehicle_km_day"] = fleet(rs), vkm(rs)

    warn = []
    sb, sa = [l.stop for r in routes for l in r.legs], [l.stop for r in after for l in r.legs]
    gone = sorted({s.name for s in sb} - {s.name for s in sa})
    if gone:
        warn.append(f"어느 노선도 서지 않게 되는 정류장: {', '.join(gone)}")
    gain = lose = None
    if cells:
        cb, ca = {id(c): c for c in covered(cells, sb, p.buffer_m)}, {id(c): c for c in covered(cells, sa, p.buffer_m)}
        gain, lose = sum(c.pop for k, c in ca.items() if k not in cb), sum(c.pop for k, c in cb.items() if k not in ca)
        if lose:
            warn.append(f"도보권에서 빠지는 인구 약 {lose:,.0f}명(추정)")
    df = _diff(mb["fleet"], ma["fleet"])
    if df and df > 0:
        warn.append(f"차량 {df:g}대가 더 필요한 것으로 추정됩니다. 차고지·운전원·예비차는 따로 따져야 합니다")
    return {
        "scenario": name, "sample": sample,
        "routes": per_route,
        "network": _rows(mb, ma, ["pop_served", "direct_pct", "unlinked_pct", "avg_transfers", "fleet", "vehicle_km_day"]),
        "pop_gain": q(gain, "명", EST, "새로 도보권에 드는 인구", sample) if cells else None,
        "pop_loss": q(lose, "명", EST, "도보권에서 빠지는 인구", sample) if cells else None,
        "warnings": warn, "assumptions": assumptions(p),
        "not_covered": ["승객 수 변화 예측(출발지·도착지 자료가 없어 하지 않음)", "언덕·계단·횡단 여건", "도로 폭·회전 가능 여부", "혼잡과 시간대별 속도 차이"],
        "_before": routes, "_after": after,
    }
