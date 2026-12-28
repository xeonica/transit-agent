import pytest

from transit import scenario, server
from transit.http import TransitError

P = server.providers.get("sample")
N = [r["name"] for r in P.raw.values()]


def rows(block):
    return {r["label"]: r for r in block}


def test_new_route_example():
    c = server.compare_scenario("sample", N, P.proposals["성북23 신설"], "성북23번 신설(안)")
    r, n = rows(c["routes"][0]["rows"]), rows(c["network"])
    assert r["노선 길이(한 바퀴)"]["after"]["value"] == 4.4
    assert r["필요한 차량"]["after"]["value"] == 3 and r["필요한 차량"]["after"]["kind"] == "추정"   # 언론 보도 3대와 같다
    assert r["배차간격"]["after"]["kind"] == "가정"
    assert n["도보권 인구"]["before"]["value"] < n["도보권 인구"]["after"]["value"]


def test_straighten_example():
    c = server.compare_scenario("sample", N, P.proposals["마을D 곧게 펴기"])
    r = rows(c["routes"][0]["rows"])
    assert r["굴곡도"]["after"]["value"] < 1.5 < 3 < r["굴곡도"]["before"]["value"]
    assert r["도보권 인구"]["after"]["value"] < r["도보권 인구"]["before"]["value"]        # 잃는 것도 보여야 한다
    assert "샘플" in c["summary"] and c["not_covered"]


def test_original_routes_untouched():
    a = P.route(N[0])
    n = len(a.legs)
    scenario.compare([a], [{"op": "remove_stop", "route": N[0], "stop": a.legs[1].stop.name}], server.Params(), [], {}, True, P.find_stop)
    assert len(a.legs) == n


def test_same_headway_changes_nothing():
    a = P.route(N[0])
    c = scenario.compare([a, P.route(N[1])], [{"op": "set_headway", "route": N[0], "headway_min": a.headway_min}], server.Params(), P.population([], 300), {}, True, P.find_stop)
    assert all(not r["change"] for r in c["network"])


@pytest.mark.parametrize("e", [{"op": "zap"}, {"op": "remove_stop", "route": "없는 노선", "stop": "x"}, {"op": "set_headway", "route": N[0], "headway_min": 0},
                               {"op": "set_vehicles", "route": N[0], "vehicles": -1}, {"op": "new_route", "name": "짧음", "stops": ["보문역"], "headway_min": 10},
                               {"op": "add_stop", "route": N[0], "stop": "세상에 없는 곳"}, {}])
def test_bad_edits_explain(e):
    with pytest.raises((TransitError, ValueError)):
        server.compare_scenario("sample", N, [e])


def walk(x):
    if isinstance(x, dict):
        if {"value", "kind"} <= set(x):
            yield x
        for v in x.values():
            yield from walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from walk(v)


def test_every_number_is_labelled():
    outs = [server.compare_scenario("sample", N, e) for e in P.proposals.values()] + [server.diagnose_routes("sample", N), server.route_detail("sample", N[0])]
    for o in outs:
        qs = list(walk(o))
        assert o["sample"] and o["sample_notice"] and len(qs) > 5
        for q in qs:
            assert q["kind"] in ("제공", "계산", "추정", "가정") and (q.get("basis") or q.get("limit_basis"))
            assert q["kind"] == "가정" or q.get("sample"), q
