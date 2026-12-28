"""대중교통 MCP 서버.

  로컬(Claude Desktop·Claude Code):  python -m transit --stdio
  로컬 HTTP:                         TRANSIT_TOKEN=... python -m transit --port 8010   → /mcp
  Vercel:                            app.py 의 app  (엔드포인트 /mcp, 화면 /view, 상태 /health)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
import zlib
from dataclasses import fields
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations

from . import __version__, providers, render, scenario
from .analysis import Params, RULES, coverage_gaps, diagnose, route_measures
from .http import KEYS, TransitError, load_dotenv, mask
from .provenance import shown

load_dotenv()
OUT = Path(os.environ.get("TRANSIT_WORK_DIR") or Path(tempfile.gettempdir()) / "transit-agent")
LINK_DAYS = 7
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)

server = MCPServer("transit-agent", version=__version__, instructions=(
    "대중교통 정보 표출과 노선 개편 비교. 모든 수치에 kind(제공·계산·추정·가정)가 붙는다. 사용자에게 옮길 때 추정·가정을 측정값처럼 말하지 말고, "
    "sample=true 면 가상 자료라고 반드시 밝힐 것. 키가 없으면 city='sample' 로 기능만 보여 줄 수 있다. "
    "개편은 diagnose_routes 로 문제를 찾고 compare_scenario 로 전후를 비교하는 순서가 좋다."))


def guard(fn):
    """예상한 오류는 이유를 그대로, 나머지는 키를 가려 알린다."""
    import functools

    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except (TransitError, ValueError) as e:
            raise ToolError(mask(str(e))) from None
        except Exception as e:
            raise ToolError(mask(f"처리 중 오류({type(e).__name__}): {e}")) from None
    return run


def tool(fn):
    server.tool(annotations=READ)(guard(fn))
    return fn


def _params(a: dict | None) -> Params:
    ok = {f.name for f in fields(Params)}
    bad = set(a or {}) - ok
    if bad:
        raise TransitError(f"모르는 전제: {', '.join(sorted(bad))}. 쓸 수 있는 것: {', '.join(sorted(ok))}")
    return Params(**(a or {})).check()


def _load(city: str, names: list[str], with_rides=True, month=None):
    p = providers.get(city)
    if not names:
        raise TransitError("노선을 하나 이상 넣어 주세요")
    if len(names) > 12:
        raise TransitError("한 번에 12개 노선까지 분석합니다(하루 호출 한도 때문)")
    routes, rides, notes = [], {}, []
    for n in dict.fromkeys(names):
        r = p.route(n)
        if r.id in {x.id for x in routes}:
            continue
        routes.append(r)
        if with_rides:
            try:
                rides[r.id] = p.ridership(r, month)
            except TransitError as e:
                notes.append(f"{r.name} 이용량 없음: {e}")
    return p, routes, rides, notes


def _cells(p, routes, prm, notes):
    try:
        return p.population([l.stop for r in routes for l in r.legs], prm.buffer_m)
    except TransitError as e:
        notes.append(f"인구 없음: {e}")
        return []


def _note(p) -> str:
    return getattr(p, "notice", "") if p.sample else ""


def _wrap(p, d: dict, notes=()) -> dict:
    d = {"city": p.label, "sample": p.sample, **d}
    if p.sample:
        d["sample_notice"] = p.notice
    if notes:
        d["notes"] = list(notes)
    return d


# ---------------------------------------------------------------- 정보
@tool
def data_status() -> dict:
    """어떤 키가 들어 있는지(값은 보이지 않음), 무엇을 볼 수 있는지, 없는 키는 어디에 신청하는지 알려 준다."""
    has = {k: bool(os.environ.get(k, "").strip()) for k in KEYS}
    bus, sgis = has["DATA_GO_KR_KEY"], has["SGIS_CONSUMER_KEY"] and has["SGIS_CONSUMER_SECRET"]
    return {"keys": {k: {"set": v, "use": KEYS[k]} for k, v in has.items()},
            "ready": {"샘플 노선망": True, "서울 노선·정류장·도착": bus, "전국(TAGO) 노선·정류장": bus,
                      "서울 노선별 시간대 승하차": bus and has["SEOUL_DATA_KEY"], "도보권 인구": sgis},
            "apply": APPLY}


APPLY = [
    {"name": "서울특별시_노선정보조회 서비스", "where": "공공데이터포털", "page": "https://www.data.go.kr/data/15000193/openapi.do", "for": "노선·경로·구간거리·구간속도"},
    {"name": "서울특별시_정류소정보조회 서비스", "where": "공공데이터포털", "page": "https://www.data.go.kr/data/15000303/openapi.do", "for": "정류장 찾기"},
    {"name": "서울특별시_버스도착정보조회 서비스", "where": "공공데이터포털", "page": "https://www.data.go.kr/data/15000314/openapi.do", "for": "실시간 도착"},
    {"name": "국토교통부_(TAGO)_버스노선정보", "where": "공공데이터포털", "page": "https://www.data.go.kr/data/15098529/openapi.do", "for": "서울 밖 노선(선택)"},
    {"name": "서울시 버스노선별 정류장별 시간대별 승하차 인원 정보", "where": "서울 열린데이터광장 일반 인증키", "page": "https://data.seoul.go.kr/dataList/OA-12913/S/1/datasetView.do", "for": "정류장별 이용량"},
]


@tool
def list_cities(keyword: str = "") -> dict:
    """분석할 수 있는 도시. seoul 은 구간거리·속도·승하차까지, 나머지는 TAGO(노선·정류장)만 된다."""
    out = [{"city": "sample", "name": "샘플(키 없이 시험)"}, {"city": "seoul", "name": "서울"}]
    note = None
    try:
        from .providers.tago import cities
        out += cities()
    except TransitError as e:
        note = str(e)
    return {"cities": [c for c in out if keyword in c["name"]], **({"note": note} if note else {})}


@tool
def search_routes(city: str, keyword: str = "") -> dict:
    """노선 찾기. city: sample | seoul | tago:<도시코드>, keyword: 노선 번호의 일부."""
    p = providers.get(city)
    rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in p.search_routes(keyword)]
    return _wrap(p, {"count": len(rows), "routes": rows[:50]})


@tool
def search_stops(city: str, keyword: str) -> dict:
    """정류장 찾기(이름 일부). 신설·변경안에 넣을 정류장 이름과 좌표를 확인할 때 쓴다."""
    p = providers.get(city)
    return _wrap(p, {"stops": [vars(s) for s in p.search_stops(keyword)[:50]]})


@tool
def bus_arrivals(city: str, route: str, stop: str | None = None) -> dict:
    """실시간 도착 예정(서울). stop 에 정류장 이름 일부나 ARS 번호를 넣으면 그곳만."""
    p = providers.get(city)
    return _wrap(p, {"arrivals": p.arrivals(route, stop)[:80]})


@tool
def route_detail(city: str, route: str, month: str | None = None) -> dict:
    """노선 하나의 정류장 순서, 지표, 시간대별 승하차, 지도 화면. month: 202611 꼴(비우면 최근 달)."""
    p, rs, rides, notes = _load(city, [route], month=month)
    r, prm = rs[0], Params()
    rd = rides.get(r.id)
    out = {"route": r.name, "type": r.kind, "source": r.source,
           "stops": [{"n": i + 1, "name": l.stop.name, "ars": l.stop.ars, "from_prev_m": l.dist_m, "speed_kmh": l.speed_kmh,
                      "boardings_day": round(sum(rd.board[l.stop.id]), 1) if rd and l.stop.id in rd.board else None}
                     for i, l in enumerate(r.legs)],
           "measures": route_measures(r, prm, rides=rd, sample=p.sample)}
    if rd:
        on, off = rd.hourly()
        out["hourly"] = {"month": rd.month, "unit": "명/일", "kind": "계산", "board": [round(x) for x in on], "alight": [round(x) for x in off]}
    out["view"] = _publish("route", {"city": city, "route": r.id, "month": month}, lambda: page_route(city, r.id, month))
    return _wrap(p, out, notes)


# ---------------------------------------------------------------- 개편
@tool
def diagnose_routes(city: str, routes: list[str], assumptions: dict | None = None, limits: dict | None = None,
                    month: str | None = None) -> dict:
    """여러 노선을 함께 놓고 겹침·굴곡·정류장 간격·이용 저조·사각지대를 찾는다.

    routes: 함께 볼 노선(겹침은 여기 넣은 노선끼리만 잰다, 12개까지)
    assumptions: 전제 바꾸기. 예 {"buffer_m":300,"speed_kmh":13,"fare_won":938,"cost_vehicle_day_won":...}
    limits: 진단 기준 바꾸기. 예 {"circuity:max":2.0,"overlap_pct:max":50}
    """
    prm = _params(assumptions)
    p, rs, rides, notes = _load(city, routes, month=month)
    cells = _cells(p, rs, prm, notes)
    res = []
    for r in rs:
        m = route_measures(r, prm, rs, cells, rides.get(r.id), p.sample)
        res.append({"route": r.name, "findings": diagnose(m, limits), "measures": m})
    res.sort(key=lambda x: -len(x["findings"]))
    names = [r.id for r in rs]
    return _wrap(p, {"routes": res, "coverage_gaps": coverage_gaps(cells, rs, prm) if cells else None,
                     "coverage_note": "정류장 직선 도보권 밖 인구(추정)",
                     "rules": [{"measure": k, "when": f"{op} {v:g}", "means": t, "basis": b} for k, op, v, t, b in RULES],
                     "assumptions": scenario.assumptions(prm),
                     "view": _publish("network", {"city": city, "routes": names, "assumptions": assumptions, "month": month},
                                      lambda: page_network(city, names, assumptions, month))}, notes)


@tool
def compare_scenario(city: str, routes: list[str], edits: list[dict], name: str = "개편안",
                     assumptions: dict | None = None, month: str | None = None) -> dict:
    """노선 개편안을 적용해 전후를 비교한다: 길이, 운행시간, 필요한 차량, 도보권 인구, 환승, 겹침.

    routes: 바꿀 노선과, 겹침·환승을 함께 볼 주변 노선
    edits(순서대로 적용):
      {"op":"remove_stop","route":"..","stop":".."}
      {"op":"add_stop","route":"..","stop":"이름" 또는 {"name","lat","lon"},"after":".."}
      {"op":"reroute","route":"..","stops":["..",".."],"mirror":true}
      {"op":"new_route","name":"..","stops":[..],"headway_min":11,"first":"06:00","last":"23:00","length_km":4.4}
      {"op":"set_headway","route":"..","headway_min":10}  {"op":"set_vehicles","route":"..","vehicles":3}
      {"op":"remove_route","route":".."}
    mirror=true 는 돌아올 때 같은 길. 승객 수 변화는 예측하지 않는다.
    """
    c, p, notes, _ = _compare(city, routes, edits, name, assumptions, month)
    c = {k: v for k, v in c.items() if not k.startswith("_")}
    c["summary"] = _summary(c)
    c["view"] = _publish("compare", {"city": city, "routes": routes, "edits": edits, "name": name, "assumptions": assumptions,
                                     "month": month}, lambda: page_compare(city, routes, edits, name, assumptions, month))
    return _wrap(p, c, notes)


@tool
def sample_proposals() -> dict:
    """바로 돌려 볼 수 있는 예시 개편안(샘플 노선망용). compare_scenario 에 그대로 넣으면 된다."""
    p = providers.get("sample")
    return _wrap(p, {"routes": [r["name"] for r in p.raw.values()], "proposals": p.proposals})


def _compare(city, routes, edits, name, assumptions, month=None):
    prm = _params(assumptions)
    if len(edits or []) > 40:
        raise TransitError("변경은 한 번에 40개까지입니다")
    p, rs, rides, notes = _load(city, routes, month=month)
    # 인구는 바뀐 뒤의 정류장 둘레까지 덮어야 하므로 먼저 변경안을 적용해 범위를 잡는다
    ed = scenario.Editor(rs, p.find_stop)
    for e in edits or []:
        ed.apply(e)
    cells = _cells(p, rs + ed.routes, prm, notes)
    return scenario.compare(rs, edits, prm, cells, rides, p.sample, p.find_stop, name), p, notes, (cells, prm)


def _summary(c: dict) -> str:
    lines = ["| 지표 | 변경 전 | 변경 후 | 성격 |", "|---|---|---|---|"]
    for block in [*c["routes"], {"route": "노선망 전체", "rows": c["network"]}]:
        lines.append(f"| **{block['route']}** | | | |")
        for r in block["rows"]:
            b, a = r["before"], r["after"]
            kinds = dict.fromkeys(x["kind"] + ("(샘플)" if x.get("sample") else "") for x in (b, a) if x and x["value"] is not None)
            lines.append(f"| {r['label']} | {shown(b) if b else '없음'} | {shown(a) if a else '없음'} | {' → '.join(kinds)} |")
    return ("샘플(가상) 자료로 계산한 결과입니다.\n\n" if c["sample"] else "") + "\n".join(lines)


# ---------------------------------------------------------------- 화면
def page_route(city, route, month=None) -> str:
    p, rs, rides, _ = _load(city, [route], month=month)
    r = rs[0]
    m = route_measures(r, Params(), rides=rides.get(r.id), sample=p.sample)
    return render.network_page(r.name, rs, [], [], 300, [("지표", m)], scenario.LABEL,
                               [(r.name, rides[r.id])] if r.id in rides else [], _note(p))


def page_network(city, routes, assumptions=None, month=None) -> str:
    prm = _params(assumptions)
    p, rs, rides, notes = _load(city, routes, month=month)
    cells = _cells(p, rs, prm, notes)
    return render.network_page("노선 진단", [], rs, cells, prm.buffer_m,
                               [(r.name, route_measures(r, prm, rs, cells, rides.get(r.id), p.sample)) for r in rs],
                               scenario.LABEL, sample_note=_note(p))


def page_compare(city, routes, edits, name="개편안", assumptions=None, month=None) -> str:
    c, p, _, (cells, prm) = _compare(city, routes, edits, name, assumptions, month)
    return render.comparison_page(c, cells, prm.buffer_m, _note(p))


PAGES = {"route": page_route, "network": page_network, "compare": page_compare}


def _secret() -> bytes:
    t = os.environ.get("TRANSIT_TOKEN", "").strip()
    return hashlib.sha256(b"transit-view:" + t.encode()).digest() if t else b""


def _base_url() -> str:
    u = os.environ.get("TRANSIT_PUBLIC_URL") or os.environ.get("VERCEL_PROJECT_PRODUCTION_URL") or ""
    return (u if u.startswith("http") else f"https://{u}").rstrip("/") if u else ""


def make_link(kind: str, args: dict, now: float | None = None) -> str:
    """화면은 저장하지 않는다. 다시 그릴 재료를 서명해 주소에 담고, 열 때 그린다."""
    raw = json.dumps([kind, args, int((now or time.time()) + LINK_DAYS * 86400)], ensure_ascii=False, separators=(",", ":"))
    body = base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{_base_url()}/view/{body}.{sig}"


def open_link(token: str) -> str:
    body, _, sig = token.partition(".")
    if not _secret() or not hmac.compare_digest(sig.encode(), hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32].encode()):
        raise PermissionError("주소가 올바르지 않습니다")
    kind, args, until = json.loads(zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))))
    if time.time() > until:
        raise PermissionError("만료된 주소입니다. 다시 요청해 주세요")
    return PAGES[kind](**args)


def _publish(kind: str, args: dict, draw) -> dict:
    if _base_url() and _secret():
        return {"url": make_link(kind, args), "expires_days": LINK_DAYS}
    OUT.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "_", str(args.get("name") or args.get("route") or kind))[:40]
    f = OUT / f"{kind}-{slug}-{time.strftime('%Y%m%d-%H%M%S')}.html"
    f.write_text(draw(), encoding="utf-8")
    return {"file": str(f)}


# ---------------------------------------------------------------- HTTP
class Gate:
    """/mcp 는 토큰, /view 는 서명으로 막는다. TRANSIT_TOKEN 이 없으면 /mcp 를 열지 않는다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from starlette.concurrency import run_in_threadpool
        from starlette.requests import Request
        from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope)
        path, token = req.url.path, os.environ.get("TRANSIT_TOKEN", "").strip()
        if path == "/health":
            res = JSONResponse({"ok": True, "version": __version__})
        elif path.startswith("/view/"):
            try:
                res = HTMLResponse(await run_in_threadpool(open_link, path[6:]), headers={
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
                    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})
            except PermissionError as e:
                res = PlainTextResponse(str(e), 403)
            except Exception as e:
                res = PlainTextResponse(mask(f"화면을 그리지 못했습니다: {e}"), 502)
        elif not token:
            res = JSONResponse({"error": "서버에 TRANSIT_TOKEN 이 없습니다"}, 503)
        else:
            given = req.headers.get("authorization", "").removeprefix("Bearer ").strip() or req.query_params.get("token", "")
            if hmac.compare_digest(given.encode(), token.encode()):
                return await self.app(scope, receive, send)
            res = JSONResponse({"error": "unauthorized"}, 401)
        await res(scope, receive, send)


def http_app():
    return Gate(server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                                           transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)))
