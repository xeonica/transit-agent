import math

import pytest

from transit import geo
from transit.analysis import Params, coverage_gaps, diagnose, network_measures, clusters, route_measures
from transit.model import Cell, Leg, Route, Stop

M = 1 / 111_195  # 위도 1m


def S(n, north, east=0):
    return Stop(n, n, 37.5 + north * M, 127 + east * M / math.cos(math.radians(37.5)))


def loop(id, stops, gap=None, **k):
    """왕복 노선: stops 를 갔다가 같은 길로 돌아온다."""
    seq = stops + stops[-2::-1]
    return Route(id, id, legs=[Leg(s, gap if i and gap else None, turn=i == len(stops) - 1) for i, s in enumerate(seq)], **k)


LINE = [S("a", 0), S("b", 500), S("c", 1000)]


def test_distance_is_metres():
    assert geo.dist(S("a", 0).pos, S("b", 1000).pos) == pytest.approx(1000, rel=1e-3)
    assert geo.dist(S("a", 0).pos, S("b", 0, 1000).pos) == pytest.approx(1000, rel=1e-3)


def test_given_distances_make_length_calculated():
    m = route_measures(loop("r", LINE, gap=600, headway_min=10), Params())
    assert m["length_km"]["value"] == 2.4 and m["length_km"]["kind"] == "계산"
    # 1,000m 직선을 1,200m 로 간다
    assert m["circuity"]["value"] == pytest.approx(1.2, abs=.01)


def test_missing_distances_make_length_estimate():
    m = route_measures(loop("r", LINE, headway_min=10), Params(detour=1.3))
    assert m["length_km"]["kind"] == "추정"
    assert m["length_km"]["value"] == pytest.approx(2.6, abs=.01)


def test_vehicles_by_hand():
    # 13km 한 바퀴를 시속 13km → 60분, 회차 여유 max(3, 6)=6 → 66분, 배차 10분 → 7대
    m = route_measures(loop("r", LINE, gap=3250, headway_min=10), Params())
    assert m["run_min"]["value"] == pytest.approx(60, abs=.1)
    assert m["vehicles"]["value"] == 7 and m["vehicles"]["kind"] == "추정"


def test_overlap_full_none_and_near():
    r, far, near = loop("r", LINE), loop("f", [S("x", 0, 900), S("y", 1000, 900)]), loop("n", [S("x", 0, 30), S("y", 1000, 30)])
    pct = lambda o: route_measures(r, Params(), [r, o])["overlap_pct"]["value"]
    assert pct(far) == 0 and pct(near) == pytest.approx(100, abs=1)


def test_population_counts_only_walkable():
    cells = [Cell(*S("p", 100).pos, 700, "가"), Cell(*S("q", 0, 800).pos, 900, "나")]
    r = loop("r", LINE)
    m = route_measures(r, Params(), [r], cells)
    assert m["pop_served"]["value"] == 700 and m["pop_served"]["kind"] == "추정"
    gaps = coverage_gaps(cells, [r], Params())
    assert len(gaps) == 1 and "나" in str(gaps[0]) and "가" not in str(gaps[0].get("zone"))


def test_transfers():
    a, b = loop("A", LINE), loop("B", [S("c", 1000), S("d", 1000, 600)])
    rs = [a, b]
    m, _ = network_measures(rs, clusters(rs), Params())
    text = {k: v["value"] for k, v in m.items()}
    # a,b,c,d 6쌍 가운데 a-d, b-d 만 한 번 갈아탄다
    assert text["direct_pct"] == pytest.approx(66.67, abs=.01) and text["unlinked_pct"] == 0


def test_diagnosis_limits_can_change():
    r = loop("r", LINE, gap=2000, headway_min=30)
    m = route_measures(r, Params())
    assert any("굴곡" in str(f) for f in diagnose(m))
    assert not any("굴곡" in str(f) for f in diagnose(m, {"circuity:max": 99}))
    with pytest.raises(ValueError, match="circuity:max"):
        diagnose(m, {"circuity": 99})


@pytest.mark.parametrize("bad", [{"speed_kmh": 0}, {"buffer_m": -1}, {"detour": 0.5}])
def test_bad_assumptions_rejected(bad):
    with pytest.raises(Exception):
        Params(**bad).check()
