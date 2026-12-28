import asyncio
import json
import time

import httpx2
import pytest
from mcp.client import Client

from transit import server

P = server.providers.get("sample")
N = [r["name"] for r in P.raw.values()]


def call(name, **a):
    async def go():
        async with Client(server.server) as c:
            return await c.call_tool(name, a)
    return asyncio.run(go())


def test_tools_over_mcp():
    async def names():
        async with Client(server.server) as c:
            return (await c.list_tools()).tools
    ts = asyncio.run(names())
    assert len(ts) == 9 and all(t.annotations.read_only_hint and t.description for t in ts)
    r = call("compare_scenario", city="sample", routes=N, edits=P.proposals["성북23 신설"])
    assert not r.is_error and json.loads(r.content[0].text)["sample"] is True


def test_missing_key_message_reaches_user():
    r = call("route_detail", city="seoul", route="273")
    assert r.is_error and "DATA_GO_KR_KEY" in r.content[0].text


def test_status_never_shows_values(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "supersecretvalue")
    t = call("data_status").content[0].text
    assert "supersecretvalue" not in t and json.loads(t)["keys"]["DATA_GO_KR_KEY"]["set"]


def test_pages(tmp_path):
    f = server.compare_scenario("sample", N, P.proposals["성북23 신설"], "<script>alert(1)</script>")["view"]["file"]
    h = open(f, encoding="utf-8").read()
    assert "샘플 자료" in h and "<script>alert(1)" not in h and "http://" not in h.replace("http://www.w3.org", "") and "https://" not in h


def web(path, token=None, method="GET", **k):
    async def go():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=server.Gate(ok)), base_url="http://t") as c:
            return await c.request(method, path, headers={"Authorization": f"Bearer {token}"} if token else {}, **k)
    return asyncio.run(go())


async def ok(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


def test_gate(monkeypatch):
    assert web("/mcp").status_code == 503 and web("/health").status_code == 200
    monkeypatch.setenv("TRANSIT_TOKEN", "tok-for-test")
    assert web("/mcp").status_code == 401 and web("/mcp", "no").status_code == 401 and web("/anything").status_code == 401
    assert web("/mcp", "tok-for-test").text == "inner" and web("/mcp?token=tok-for-test").text == "inner"


def test_view_links(monkeypatch):
    monkeypatch.setenv("TRANSIT_TOKEN", "tok-for-test")
    monkeypatch.setenv("TRANSIT_PUBLIC_URL", "https://x.test")
    url = server.compare_scenario("sample", N, P.proposals["성북23 신설"], "안")["view"]["url"]
    path = url.removeprefix("https://x.test")
    r = web(path)
    assert r.status_code == 200 and "노선 개편 전후 비교" in r.text and "tok-for-test" not in url
    assert web(path[:-1] + ("0" if path[-1] != "0" else "1")).status_code == 403
    old = server.make_link("compare", {}, now=time.time() - 9 * 86400).removeprefix("https://x.test")
    assert web(old).status_code == 403
    monkeypatch.setenv("TRANSIT_TOKEN", "other")
    assert web(path).status_code == 403


def test_real_http_app(monkeypatch):
    """/mcp 로 실제 초기화 요청을 보낸다."""
    monkeypatch.setenv("TRANSIT_TOKEN", "tok-for-test")
    app = server.http_app()

    async def go():
        async with app.app.router.lifespan_context(app.app):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://t") as c:
                return await c.post("/mcp", headers={"Authorization": "Bearer tok-for-test", "Accept": "application/json, text/event-stream"},
                                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                                        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
    r = asyncio.run(go())
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "transit-agent"
