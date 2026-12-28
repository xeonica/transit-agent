"""도시와 무관한 공통 자료 구조. 도시별 제공자는 이 모양으로만 바꿔 주면 된다."""
from __future__ import annotations

from dataclasses import KW_ONLY, dataclass, field

from .geo import LatLon
from .provenance import GIVEN


@dataclass
class Stop:
    id: str
    name: str
    lat: float
    lon: float
    ars: str = ""

    @property
    def pos(self) -> LatLon:
        return (self.lat, self.lon)


@dataclass
class Leg:
    """노선이 서는 정류장 하나와 바로 앞 정류장에서 오는 구간."""
    stop: Stop
    dist_m: float | None = None          # 앞 정류장부터의 도로 거리
    dist_kind: str = GIVEN
    speed_kmh: float | None = None       # 앞 정류장부터의 구간속도
    turn: bool = False                   # 회차 정류장


@dataclass
class Route:
    """legs 는 기점에서 회차지를 거쳐 돌아오는 한 바퀴 전체."""
    id: str
    name: str
    kind: str = ""
    legs: list[Leg] = field(default_factory=list)
    _: KW_ONLY
    headway_min: float | None = None
    headway_kind: str = GIVEN
    first: str | None = None             # HH:MM
    last: str | None = None
    path: list[LatLon] = field(default_factory=list)  # 도로 선형(있을 때만)
    length_km: float | None = None       # 기관이 준 노선 길이
    length_kind: str = GIVEN
    vehicles: int | None = None          # 기관이 준 운행 대수
    source: str = ""

    @property
    def line(self) -> list[LatLon]:
        return self.path or [l.stop.pos for l in self.legs]


@dataclass
class Cell:
    """인구 조각. pop 은 lat/lon 부근에 산다고 본다."""
    lat: float
    lon: float
    pop: float
    zone: str = ""


@dataclass
class Ridership:
    """정류장별 하루 평균 승하차(24칸)."""
    month: str
    days: int
    board: dict[str, list[float]] = field(default_factory=dict)
    alight: dict[str, list[float]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    source: str = ""

    def total(self, keys=None) -> float:
        return sum(sum(v) for k, v in self.board.items() if keys is None or k in keys)

    def hourly(self) -> tuple[list[float], list[float]]:
        def add(d):
            return [sum(v[h] for v in d.values()) for h in range(24)]
        return add(self.board), add(self.alight)
