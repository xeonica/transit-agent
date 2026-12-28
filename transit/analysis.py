"""노선 하나의 지표, 노선망 지표, 진단 규칙."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass

from . import geo
from .model import Cell, Leg, Ridership, Route, Stop
from .provenance import ASSUME, CALC, EST, GIVEN, q, worst


@dataclass
class Params:
    """추정에 쓰는 전제. 모두 도구 인자로 바꿀 수 있고, 결과에 그대로 적어 준다."""
    buffer_m: float = 300        # 정류장 도보권(직선거리)
    overlap_tol_m: float = 50    # 이 거리 안이면 같은 길로 본다
    speed_kmh: float = 13        # 구간속도 자료가 없을 때 정차 포함 평균속도
    detour: float = 1.3          # 도로 거리 자료가 없을 때 직선거리에 곱하는 값
    layover_ratio: float = 0.1   # 한 바퀴 운행시간 대비 회차 여유
    layover_min: float = 3       # 회차 여유 최소(분)
    walk_transfer_m: float = 200 # 걸어서 갈아탈 수 있는 거리
    fare_won: float = 0          # 1승차당 평균 수입(원) — 넣으면 수입/비용 비율을 낸다
    cost_vehicle_day_won: float = 0  # 1대 1일 운송원가(원)

    def check(self) -> "Params":
        for k, v in asdict(self).items():
            if not isinstance(v, (int, float)) or v < 0 or not math.isfinite(v):
                raise ValueError(f"{k} 는 0 이상의 숫자여야 합니다")
        for k in ("buffer_m", "overlap_tol_m", "speed_kmh", "detour"):
            if getattr(self, k) <= 0:
                raise ValueError(f"{k} 는 0보다 커야 합니다")
        if self.detour < 1:
            raise ValueError("detour 는 1 이상이어야 합니다(도로 거리는 직선보다 짧을 수 없음)")
        return self


UNITS = {"buffer_m": "m", "overlap_tol_m": "m", "speed_kmh": "km/h", "detour": "배", "layover_ratio": "",
         "layover_min": "분", "walk_transfer_m": "m", "fare_won": "원", "cost_vehicle_day_won": "원"}


def assumptions(p: Params) -> dict:
    return {k: q(v, UNITS[k], ASSUME, "기본값 또는 입력값") for k, v in asdict(p).items() if v}


# ---------------------------------------------------------------- 노선 하나
def own_detour(r: Route, p: Params) -> tuple[float, str]:
    """이 노선의 실제 도로거리/직선거리. 자료가 다섯 구간보다 적으면 기본값."""
    road = line = 0.0
    n = 0
    for a, b in zip(r.legs, r.legs[1:]):
        s = geo.dist(a.stop.pos, b.stop.pos)
        if b.dist_m and b.dist_kind == GIVEN and s > 20:
            road, line, n = road + b.dist_m, line + s, n + 1
    if n >= 5:
        return max(1.0, road / line), f"이 노선 실제 구간 {n}개의 도로거리/직선거리"
    return p.detour, "기본 우회계수"


def leg_lengths(r: Route, p: Params) -> tuple[list[float], str, str]:
    """구간별 거리(m), 성격, 근거."""
    f, why = own_detour(r, p)
    out, missing = [], 0
    for a, b in zip(r.legs, r.legs[1:]):
        if b.dist_m:
            out.append(b.dist_m)
            missing += b.dist_kind != GIVEN
        else:
            out.append(geo.dist(a.stop.pos, b.stop.pos) * f)
            missing += 1
    if not missing:
        return out, CALC, "정류장 구간거리의 합"
    if r.length_km and out and sum(out):
        k = r.length_km * 1000 / sum(out)
        return [x * k for x in out], (CALC if r.length_kind == GIVEN else EST), ("기관이 밝힌 노선 길이" if r.length_kind == GIVEN else "입력한 노선 길이")
    return out, EST, f"구간 {len(out)}개 중 {missing}개는 직선거리×{f:.2f}({why})"


def turn_index(r: Route) -> int:
    for i, l in enumerate(r.legs):
        if l.turn and 0 < i:
            return i
    o = r.legs[0].stop.pos
    return max(range(len(r.legs)), key=lambda i: geo.dist(o, r.legs[i].stop.pos))


def _minutes(t: str | None) -> int | None:
    try:
        h, m = str(t).split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def covered(cells: list[Cell], stops: list[Stop], buffer_m: float) -> list[Cell]:
    return [c for c in cells if any(geo.dist((c.lat, c.lon), s.pos) <= buffer_m for s in stops)]


def route_measures(r: Route, p: Params, others: list[Route] = (), cells: list[Cell] = (),
                   rides: Ridership | None = None, sample: bool = False, stop_line: bool = False) -> dict:
    """stop_line=True 면 겹침을 정류장을 이은 선으로 잰다(변경 전후를 같은 자로 비교할 때)."""
    def Q(v, u, k, b):
        return q(v, u, k, b, sample)

    m: dict = {}
    if len(r.legs) < 2:
        raise ValueError(f"{r.name}: 정류장이 2개보다 적어 계산할 수 없습니다")
    legs_m, lk, lwhy = leg_lengths(r, p)
    total = sum(legs_m)
    m["length_km"] = Q(total / 1000, "km", lk, f"한 바퀴 기준, {lwhy}")
    m["stop_count"] = Q(len(r.legs), "개", CALC, "한 바퀴에 서는 정류장 수")
    m["stop_spacing_m"] = Q(total / len(legs_m), "m", lk, "노선 길이 ÷ 구간 수")

    t = turn_index(r)
    straight = geo.dist(r.legs[0].stop.pos, r.legs[t].stop.pos)
    circ = sum(legs_m[:t]) / straight if straight > 100 else None
    m["circuity"] = Q(circ, "배", lk, f"{r.legs[0].stop.name}→{r.legs[t].stop.name} 노선거리 ÷ 직선거리")

    # 운행시간: 구간속도가 있으면 쓰고, 새 구간은 이 노선의 평균속도, 그것도 없으면 기본값
    known = [(d, l.speed_kmh) for d, l in zip(legs_m, r.legs[1:]) if l.speed_kmh]
    mean = sum(d for d, _ in known) / sum(d / s for d, s in known) if known else p.speed_kmh
    run = sum(d / 1000 / (l.speed_kmh or mean) * 60 for d, l in zip(legs_m, r.legs[1:]))
    sp = (f"구간속도 {len(known)}/{len(legs_m)}개 구간 사용" if known else f"평균속도 {p.speed_kmh:g}km/h 가정")
    m["speed_kmh"] = Q(total / 1000 / (run / 60), "km/h", EST, sp)
    m["run_min"] = Q(run, "분", EST, f"한 바퀴, {sp}")
    lay = max(p.layover_min, run * p.layover_ratio)
    m["cycle_min"] = Q(run + lay, "분", EST, f"운행시간 + 회차 여유 {lay:.1f}분")
    m["headway_min"] = Q(r.headway_min, "분", r.headway_kind, {GIVEN: "기관 자료", EST: "한 바퀴 시간 ÷ 정한 차량 대수"}.get(r.headway_kind, "입력한 배차간격"))
    m["vehicles"] = Q(math.ceil((run + lay) / r.headway_min - 1e-9) if r.headway_min else None, "대", EST,
                      "한 바퀴 시간 ÷ 배차간격, 올림(예비차 제외)")
    if r.vehicles:
        m["vehicles_given"] = Q(r.vehicles, "대", GIVEN, "기관이 밝힌 운행 대수")
    m["wait_min"] = Q(r.headway_min / 2 if r.headway_min else None, "분", EST, "배차간격 ÷ 2(시간표를 모르고 나온 승객 가정)")
    a, b = _minutes(r.first), _minutes(r.last)
    trips = None
    if r.headway_min and a is not None and b is not None:
        b = b + 1440 if b <= a else b
        trips = math.floor((b - a) / r.headway_min) + 1
    m["trips_day"] = Q(trips, "회", EST, "첫차~막차를 같은 배차간격으로 나눔")
    m["vehicle_km_day"] = Q(trips * total / 1000 if trips else None, "km", EST, "하루 운행횟수 × 노선 길이")

    lines = [o.line if not stop_line else [l.stop.pos for l in o.legs] for o in others if o.id != r.id and len(o.legs) > 1]
    own = [l.stop.pos for l in r.legs] if stop_line else r.line
    ok = CALC if (r.path and all(o.path for o in others if o.id != r.id) and not stop_line) else EST
    if lines:
        m["overlap_pct"] = Q((geo.overlap_share(own, lines, p.overlap_tol_m) or 0) * 100, "%", ok,
                             f"다른 노선 경로 {p.overlap_tol_m:g}m 안에 있는 길이 비율"
                             + ("" if ok == CALC else ", 정류장을 이은 선 기준"))
    if cells:
        cov = covered(cells, [l.stop for l in r.legs], p.buffer_m)
        m["pop_served"] = Q(sum(c.pop for c in cov), "명", EST, f"정류장 직선 {p.buffer_m:g}m 안 인구(언덕·계단은 반영 못 함)")
    if rides:
        day = rides.total()
        m["boardings_day"] = Q(day, "명", CALC, f"{rides.month} 교통카드 승차 합 ÷ {rides.days}일(현금 승차 제외)")
        m["boardings_per_km"] = Q(day / (total / 1000), "명/km", worst(lk), "하루 승차 ÷ 노선 길이")
        if trips:
            m["boardings_per_vkm"] = Q(day / (trips * total / 1000), "명/km", EST, "하루 승차 ÷ 하루 운행거리")
        if p.fare_won and p.cost_vehicle_day_won and m["vehicles"]["value"]:
            m["rc_pct"] = Q(100 * day * p.fare_won / (m["vehicles"]["value"] * p.cost_vehicle_day_won), "%", EST,
                            "승차×평균수입 ÷ 소요대수×1대 1일 원가")
    return m


# ---------------------------------------------------------------- 노선망
def clusters(routes: list[Route], extra: list[Route] = ()) -> dict[str, list[Stop]]:
    """이름이 같은 정류장(양방향)을 한 곳으로 묶는다."""
    out: dict[str, dict[str, Stop]] = {}
    for r in [*routes, *extra]:
        for l in r.legs:
            out.setdefault(l.stop.name, {})[l.stop.id] = l.stop
    return {k: list(v.values()) for k, v in out.items()}


def transfer_table(routes: list[Route], places: dict[str, list[Stop]], walk_m: float) -> dict[tuple[str, str], int]:
    """장소 쌍마다 최소 환승 횟수. 닿을 수 없으면 표에 없다."""
    names = list(places)
    on = {n: {r.id for r in routes if any(l.stop.name == n for l in r.legs)} for n in names}
    centre = {n: (sum(s.lat for s in v) / len(v), sum(s.lon for s in v) / len(v)) for n, v in places.items()}
    near = {n: [k for k in names if geo.dist(centre[n], centre[k]) <= walk_m] for n in names}
    reach = {n: set().union(*(on[k] for k in near[n])) for n in names}      # 걸어서 탈 수 있는 노선
    link = {r.id: set() for r in routes}
    for n in names:
        for x in on[n]:
            link[x] |= reach[n]
    table = {}
    for a in names:
        depth = {x: 0 for x in reach[a]}
        todo = deque(depth)
        while todo:
            x = todo.popleft()
            for y in link[x]:
                if y not in depth:
                    depth[y] = depth[x] + 1
                    todo.append(y)
        for b in names:
            if a != b:
                d = [depth[x] for x in reach[b] if x in depth]
                if d:
                    table[a, b] = min(d)
    return table


def network_measures(routes: list[Route], places, p: Params, cells=(), sample=False, common=None) -> tuple[dict, dict]:
    def Q(v, u, k, b):
        return q(v, u, k, b, sample)
    table = transfer_table(routes, places, p.walk_transfer_m)
    pairs = len(places) * (len(places) - 1)
    keys = common if common is not None else table.keys()
    vals = [table[k] for k in keys if k in table]
    m = {}
    if pairs:
        note = "정류장 쌍 기준, 승객 수로 가중하지 않음"
        m["direct_pct"] = Q(100 * sum(1 for v in table.values() if v == 0) / pairs, "%", CALC, f"환승 없이 이어지는 비율({note})")
        m["unlinked_pct"] = Q(100 * (pairs - len(table)) / pairs, "%", CALC, f"버스로 이어지지 않는 비율({note})")
        m["avg_transfers"] = Q(sum(vals) / len(vals) if vals else None, "회", CALC, f"이어지는 쌍의 평균 환승({note})")
    if cells:
        stops = [l.stop for r in routes for l in r.legs]
        m["pop_served"] = Q(sum(c.pop for c in covered(cells, stops, p.buffer_m)), "명", EST, f"정류장 직선 {p.buffer_m:g}m 안 인구")
        m["pop_total"] = Q(sum(c.pop for c in cells), "명", CALC, "분석 범위 인구 합")
    return m, table


# ---------------------------------------------------------------- 진단
RULES = [
    # 지표, 비교, 기준, 뜻, 근거
    ("circuity", ">", 1.8, "굴곡이 커서 돌아가는 노선", "내부 기준(바꿀 수 있음)"),
    ("overlap_pct", ">", 60, "다른 노선과 많이 겹침", "내부 기준(바꿀 수 있음)"),
    ("stop_spacing_m", "<", 150, "정류장이 촘촘해 느려지기 쉬움", "수업 자료의 완행 정류장 간격 100~150m 이하"),
    ("stop_spacing_m", ">", 600, "정류장 사이가 멀어 걷는 거리가 김", "내부 기준(바꿀 수 있음)"),
    ("headway_min", ">", 20, "배차간격이 김", "내부 기준(바꿀 수 있음)"),
    ("boardings_per_vkm", "<", 1.0, "운행거리에 비해 이용이 적음", "내부 기준(바꿀 수 있음)"),
    ("rc_pct", "<", 25, "수입이 비용의 25%에 못 미침", "수업 자료의 노선 폐지 검토 기준"),
]


def diagnose(m: dict, limits: dict | None = None) -> list[dict]:
    known = [k + (":max" if op == ">" else ":min") for k, op, *_ in RULES]
    bad = [k for k, v in (limits or {}).items() if k not in known or not isinstance(v, (int, float))]
    if bad:
        raise ValueError(f"진단 기준을 읽지 못했습니다: {', '.join(bad)}. 쓸 수 있는 것: {', '.join(known)} (값은 숫자)")
    out = []
    for key, op, limit, text, basis in RULES:
        lim = (limits or {}).get(key + (":max" if op == ">" else ":min"), limit)
        v = (m.get(key) or {}).get("value")
        if v is not None and (v > lim if op == ">" else v < lim):
            out.append({"finding": text, "measure": key, "value": v, "limit": f"{op} {lim:g}", "limit_basis": basis,
                        "kind": m[key]["kind"], **({"sample": True} if m[key].get("sample") else {})})
    return out


def coverage_gaps(cells: list[Cell], routes: list[Route], p: Params, top: int = 5) -> list[dict]:
    stops = [l.stop for r in routes for l in r.legs]
    inside = {id(c) for c in covered(cells, stops, p.buffer_m)}
    gaps = sorted((c for c in cells if id(c) not in inside and c.pop > 0), key=lambda c: -c.pop)
    by: dict[str, dict] = {}
    for c in gaps:
        d = by.setdefault(c.zone or "이름 없음", {"zone": c.zone or "이름 없음", "pop": 0.0, "lat": c.lat, "lon": c.lon})
        d["pop"] += c.pop
    out = sorted(by.values(), key=lambda d: -d["pop"])[:top]
    for d in out:
        near = min(stops, key=lambda s: geo.dist((d["lat"], d["lon"]), s.pos))
        d.update(pop=round(d["pop"]), nearest_stop=near.name, nearest_m=round(geo.dist((d["lat"], d["lon"]), near.pos)))
    return out
