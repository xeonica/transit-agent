"""거리·겹침·좌표 변환. 도시 안 거리라서 평면 근사를 쓴다(수 km 에서 오차 0.1% 안팎)."""
from __future__ import annotations

import math

R = 6371008.8
LatLon = tuple[float, float]


def dist(a: LatLon, b: LatLon) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def length(path: list[LatLon]) -> float:
    return sum(dist(a, b) for a, b in zip(path, path[1:]))


def _xy(p: LatLon, o: LatLon) -> tuple[float, float]:
    return (math.radians(p[1] - o[1]) * R * math.cos(math.radians(o[0])), math.radians(p[0] - o[0]) * R)


def dist_to_path(p: LatLon, path: list[LatLon]) -> float:
    """점에서 꺾은선까지 최단거리(m)."""
    if not path:
        return math.inf
    if len(path) == 1:
        return dist(p, path[0])
    best = math.inf
    for a, b in zip(path, path[1:]):
        ax, ay = _xy(a, p)
        bx, by = _xy(b, p)
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0 if l2 == 0 else max(0, min(1, -(ax * dx + ay * dy) / l2))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def densify(path: list[LatLon], step: float = 25) -> list[LatLon]:
    out = []
    for a, b in zip(path, path[1:]):
        n = max(1, math.ceil(dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * (i + .5) / n, a[1] + (b[1] - a[1]) * (i + .5) / n) for i in range(n)]
    return out


def overlap_share(path: list[LatLon], others: list[list[LatLon]], tol: float) -> float | None:
    """path 가운데 다른 노선 경로에서 tol(m) 안에 있는 길이의 비율."""
    if len(path) < 2:
        return None
    w = tot = 0.0
    for a, b in zip(path, path[1:]):
        pts = densify([a, b])
        seg = dist(a, b) / len(pts)
        for p in pts:
            tot += seg
            if any(dist_to_path(p, o) <= tol for o in others):
                w += seg
    return w / tot if tot else None


def point_in_ring(p: LatLon, ring: list[LatLon]) -> bool:
    y, x = p
    inside = False
    for (y1, x1), (y2, x2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def utmk_to_wgs84(x: float, y: float) -> LatLon:
    """UTM-K(EPSG:5179, SGIS 좌표계) → 위도·경도."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lat0, lon0, fe, fn = 0.9996, math.radians(38), math.radians(127.5), 1_000_000.0, 2_000_000.0
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)

    def m_arc(la):
        return a * ((1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * la
                    - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * la)
                    + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * la)
                    - (35 * e2**3 / 3072) * math.sin(6 * la))
    mu = (m_arc(lat0) + (y - fn) / k0) / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    la1 = (mu + (3 * e1 / 2 - 27 * e1**3 / 32) * math.sin(2 * mu) + (21 * e1**2 / 16 - 55 * e1**4 / 32) * math.sin(4 * mu)
           + (151 * e1**3 / 96) * math.sin(6 * mu) + (1097 * e1**4 / 512) * math.sin(8 * mu))
    s, c, t = math.sin(la1), math.cos(la1), math.tan(la1)
    c1, t1 = ep2 * c * c, t * t
    n1 = a / math.sqrt(1 - e2 * s * s)
    r1 = a * (1 - e2) / (1 - e2 * s * s) ** 1.5
    d = (x - fe) / (n1 * k0)
    lat = la1 - (n1 * t / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * ep2) * d**4 / 24
                                 + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * ep2 - 3 * c1**2) * d**6 / 720)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d**3 / 6
                  + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * ep2 + 24 * t1**2) * d**5 / 120) / c
    return math.degrees(lat), math.degrees(lon)
