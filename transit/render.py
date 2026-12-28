"""지도·표·시간대 그래프를 담은 HTML 한 장. 바깥 자원을 부르지 않아 파일만 열어도 보인다."""
from __future__ import annotations

import math
from html import escape as h

from . import geo
from .analysis import covered
from .model import Cell, Ridership, Route
from .provenance import shown

CSS = """
:root{color-scheme:light;--bg:#fff;--soft:#f5f5f4;--ink:#191919;--sub:#666;--line:#dcdcda;--ctx:#b4b4b0;--after:#257de0;--before:#f47230;--gain:#00b894;--warn:#fff3df}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#191919;--soft:#242423;--ink:#efefef;--sub:#9c9c9c;--line:#3a3a38;--ctx:#6b6b67;--after:#338ced;--before:#e76624;--gain:#00a888;--warn:#3a2f1a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",sans-serif;word-break:keep-all}
main{max-width:940px;margin:0 auto;padding:28px 16px 56px}h1{font-size:24px;line-height:1.3;margin:0 0 4px}h2{font-size:17px;margin:32px 0 8px}
p{margin:4px 0}.sub{color:var(--sub)}.sample{background:var(--warn);padding:10px 14px;margin:16px 0;border-radius:6px}
svg{display:block;width:100%;height:auto}svg text{font-family:inherit;fill:var(--ink)}svg .t2{fill:var(--sub)}
.legend{display:flex;flex-wrap:wrap;gap:4px 18px;color:var(--sub);font-size:13px;margin:8px 0}.legend i{display:inline-block;width:20px;height:0;border-top:3px solid;margin-right:6px;vertical-align:middle}.legend b{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}th{font-weight:600;color:var(--sub);font-size:13px}th:first-child,td:first-child{text-align:left}td.k{color:var(--sub);font-size:13px}
ul{margin:4px 0;padding-left:20px}#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:5px 9px;border-radius:5px;font-size:13px;display:none;z-index:9;max-width:260px}
"""
TIP = """<div id="tip"></div><script>
const t=document.getElementById('tip');document.addEventListener('pointermove',e=>{const m=e.target.closest('[data-t]');if(!m){t.style.display='none';return}
t.textContent=m.dataset.t;t.style.display='block';t.style.left=Math.min(e.clientX+12,innerWidth-t.offsetWidth-8)+'px';t.style.top=(e.clientY+14)+'px'})</script>"""


def _page(title: str, sub: str, body: str, sample_note: str = "") -> str:
    note = f'<div class="sample"><strong>샘플 자료</strong> {h(sample_note)}</div>' if sample_note else ""
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{h(title)}</title><style>{CSS}</style></head><body><main><h1>{h(title)}</h1><p class=\"sub\">{h(sub)}</p>"
            f"{note}{body}</main>{TIP}</body></html>")


def _w(s: str) -> float:
    return sum(12 if ord(c) > 0x2000 else 7 for c in s)


def map_svg(context: list[Route], before: list[Route], after: list[Route], cells: list[Cell] = (), buffer_m: float = 300,
            width: int = 900) -> str:
    every = context + before + after
    pts = [p for r in before + after or context for p in r.line] + [p for r in context for p in r.line]
    la0, la1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lo0, lo1 = min(p[1] for p in pts), max(p[1] for p in pts)
    kx = math.cos(math.radians((la0 + la1) / 2))
    pad = 60
    sc = min((width - 2 * pad) / max((lo1 - lo0) * kx, 1e-5), 560 / max(la1 - la0, 1e-5))
    H = int((la1 - la0) * sc + 2 * pad)
    ox = (width - (lo1 - lo0) * kx * sc) / 2

    def xy(p):
        return ox + (p[1] - lo0) * kx * sc, pad + (la1 - p[0]) * sc
    o = [f'<svg viewBox="0 0 {width} {H}" role="img" aria-label="노선 지도">']
    if cells:
        old = {id(c) for c in covered(cells, [l.stop for r in context + before for l in r.legs], buffer_m)}
        new = {id(c) for c in covered(cells, [l.stop for r in context + after for l in r.legs], buffer_m)} if after else old
        top = max(c.pop for c in cells) or 1
        for c in cells:
            x, y = xy((c.lat, c.lon))
            if not (0 < x < width and 0 < y < H):
                continue
            gain, inn = id(c) in new and id(c) not in old, id(c) in new
            r = 6 + 16 * math.sqrt(c.pop / top)
            state = "새로 도보권" if gain else "도보권" if inn else "도보권 밖"
            o.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="var(--{"gain" if gain else "ctx"})" fill-opacity="{.45 if gain else .22}" '
                     f'{"" if inn else "stroke='var(--sub)' stroke-dasharray='3' "}data-t="{h(c.zone)} 인구 {c.pop:,.0f}명 · {state}"/>')

    def line(rs, color, w, extra=""):
        for r in rs:
            d = " ".join(f"{x:.1f},{y:.1f}" for x, y in map(xy, r.line))
            o.append(f'<polyline points="{d}" fill="none" stroke="var(--{color})" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round" {extra} data-t="{h(r.name)}"/>')
    line(context, "ctx", 2)
    line(before, "before", 5 if after else 2.5, 'stroke-opacity=".55"' if after else "")
    line(after, "after", 2.5)
    main = {l.stop.name for r in (after or before) for l in r.legs}
    seen, boxes = set(), []
    order = [(r, l.stop) for r in after + before + context for l in r.legs]
    ends = {r.legs[0].stop.name for r in every}
    for r, s in order:
        if s.name in seen:
            continue
        seen.add(s.name)
        x, y = xy(s.pos)
        big = s.name in main
        col = "after" if big and after else "before" if big or any(l.stop.name == s.name for b in before for l in b.legs) else "ctx"
        o.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{5 if big else 4}" fill="var(--{col})" stroke="var(--bg)" stroke-width="2" data-t="{h(s.name)}"/>')
        w = _w(s.name)
        for dx, dy, a in ((9, 4, "start"), (-9, 4, "end"), (0, -11, "middle"), (0, 20, "middle"), (9, -8, "start"), (9, 17, "start"), (-9, 17, "end"), (-9, -8, "end")):
            left = x + dx - (0 if a == "start" else w if a == "end" else w / 2)
            bx = (left, y + dy - 11, left + w, y + dy + 3)
            if bx[0] < 2 or bx[2] > width - 2 or any(bx[0] < q[2] and bx[2] > q[0] and bx[1] < q[3] and bx[3] > q[1] for q in boxes):
                continue
            if big or s.name in ends or len(seen) < 40:
                boxes.append(bx)
                o.append(f'<text x="{x + dx:.1f}" y="{y + dy:.1f}" text-anchor="{a}" font-size="12" class="{"" if big else "t2"}" '
                         f'stroke="var(--bg)" stroke-width="3" paint-order="stroke">{h(s.name)}</text>')
            break
    m = next((v for v in (2000, 1000, 500, 200, 100) if v / 111200 * sc < 160), 100)
    L = m / 111200 * sc
    o.append(f'<path d="M20 {H - 18}h{L:.1f}" stroke="var(--sub)" stroke-width="2"/><text x="20" y="{H - 25}" font-size="12" class="t2">{m:,}m</text></svg>')
    lg = []
    if after:
        lg.append('<span><i style="color:var(--after)"></i>변경 후</span>')
    if before:
        lg.append(f'<span><i style="color:var(--before)"></i>{"변경 전" if after else "선택한 노선"}</span>')
    if context:
        lg.append('<span><i style="color:var(--ctx)"></i>그 밖의 노선</span>')
    if cells:
        lg.append('<span><b style="background:var(--ctx);opacity:.5"></b>인구(점선은 도보권 밖)</span>')
        if after:
            lg.append('<span><b style="background:var(--gain)"></b>새로 도보권에 드는 인구</span>')
    return "".join(o) + f'<div class="legend">{"".join(lg)}</div><p class="sub">직선은 정류장을 이은 선이며 실제 도로 모양이 아닐 수 있습니다.</p>'


def hourly_svg(rd: Ridership, width: int = 900) -> str:
    on, off = rd.hourly()
    top = max(on + off + [1])
    step = 10 ** math.floor(math.log10(top))
    step = next(s for s in (step / 5, step / 2, step, step * 2) if top / s <= 5)
    H, L, B, T = 260, 52, 30, 12
    ymax = math.ceil(top / step) * step
    Y = lambda v: T + (H - T - B) * (1 - v / ymax)
    band = (width - L - 8) / 24
    bw = min(12, band / 2 - 3)
    o = [f'<svg viewBox="0 0 {width} {H}" role="img" aria-label="시간대별 승하차">']
    k = 0
    while k <= ymax + 1e-9:
        o.append(f'<path d="M{L} {Y(k):.1f}H{width - 8}" stroke="var(--line)"/><text x="{L - 8}" y="{Y(k) + 4:.1f}" text-anchor="end" font-size="12" class="t2">{k:,.0f}</text>')
        k += step
    for i in range(24):
        x = L + band * i + band / 2
        for v, dx, c in ((on[i], -bw - 1, "after"), (off[i], 1, "before")):
            y, r = Y(v), min(4, bw / 2, Y(0) - Y(v))
            if v > 0:
                o.append(f'<path d="M{x + dx:.1f} {Y(0):.1f}V{y + r:.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}h{bw - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}V{Y(0):.1f}z" fill="var(--{c})"/>')
        o.append(f'<rect x="{x - band / 2:.1f}" y="{T}" width="{band:.1f}" height="{H - T - B}" fill="transparent" data-t="{i}시 승차 {on[i]:,.0f} · 하차 {off[i]:,.0f}명"/>')
        if i % 3 == 0:
            o.append(f'<text x="{x:.1f}" y="{H - 10}" text-anchor="middle" font-size="12" class="t2">{i}시</text>')
    return "".join(o) + ('</svg><div class="legend"><span><b style="background:var(--after)"></b>승차</span>'
                         '<span><b style="background:var(--before)"></b>하차</span></div>')


def _kind(d):
    return d["kind"] + (" · 샘플" if d.get("sample") else "")


def measure_table(m: dict, labels: dict) -> str:
    rows = "".join(f'<tr data-t="{h(v["basis"])}"><td>{h(labels.get(k, k))}</td><td>{h(shown(v))}</td><td class="k">{h(_kind(v))}</td></tr>'
                   for k, v in m.items())
    return f'<div class="scroll"><table><tr><th>지표</th><th>값</th><th>성격</th></tr>{rows}</table></div>'


def compare_table(rows: list[dict]) -> str:
    out = []
    for r in rows:
        b, a = r["before"], r["after"]
        ks = [_kind(x) for x in (b, a) if x and x["value"] is not None]
        kind = ks[0] if len(set(ks)) == 1 else " → ".join(ks)
        c = "" if r["change"] is None else f"{r['change']:+,.0f}" if abs(r["change"]) >= 100 else f"{r['change']:+,.2f}".rstrip("0").rstrip(".")
        out.append(f'<tr data-t="{h((a or b)["basis"])}"><td>{h(r["label"])}</td><td>{h(shown(b)) if b else "없음"}</td>'
                   f'<td>{h(shown(a)) if a else "없음"}</td><td>{"0" if c in ("+0", "-0") else c}</td><td class="k">{h(kind)}</td></tr>')
    return ('<div class="scroll"><table><tr><th>지표</th><th>변경 전</th><th>변경 후</th><th>차이</th><th>성격</th></tr>'
            + "".join(out) + "</table></div>")


def comparison_page(c: dict, cells, buffer_m: float, sample_note: str = "") -> str:
    B, A = {r.id: r for r in c["_before"]}, {r.id: r for r in c["_after"]}
    names = {r["route"] for r in c["routes"]}
    ch = [i for i in {**B, **A} if (A.get(i) or B[i]).name in names]
    body = [map_svg([r for i, r in A.items() if i not in ch], [B[i] for i in ch if i in B], [A[i] for i in ch if i in A], cells, buffer_m)]
    if c["warnings"]:
        body.append("<h2>먼저 볼 것</h2><ul>" + "".join(f"<li>{h(w)}</li>" for w in c["warnings"]) + "</ul>")
    for r in c["routes"]:
        d = r.get("riders_at_dropped_stops")
        body.append(f'<h2>{h(r["route"])} ({r["status"]})</h2>{compare_table(r["rows"])}'
                    + (f'<p class="sub">빠지는 정류장의 하루 승차 {h(shown(d))} ({h(_kind(d))})</p>' if d and d["value"] else ""))
    body.append(f'<h2>분석한 노선망 전체</h2>{compare_table(c["network"])}')
    body.append("<h2>추정에 쓴 전제</h2><ul>" + "".join(f"<li>{h(LABELS_P.get(k, k))}: {h(shown(v))}</li>" for k, v in c["assumptions"].items()) + "</ul>")
    body.append("<h2>이 비교에 들어 있지 않은 것</h2><ul>" + "".join(f"<li>{h(x)}</li>" for x in c["not_covered"]) + "</ul>")
    body.append('<p class="sub">제공은 기관이 준 값, 계산은 제공값만으로 계산한 값, 추정은 전제가 들어간 값, 가정은 입력한 전제입니다. 표의 줄에 마우스를 올리면 근거가 보입니다.</p>')
    return _page(c["scenario"], "노선 개편 전후 비교", "".join(body), sample_note)


LABELS_P = {"buffer_m": "정류장 도보권(직선)", "overlap_tol_m": "겹친다고 보는 거리", "speed_kmh": "구간속도 자료가 없을 때 평균속도",
            "detour": "도로 거리 자료가 없을 때 직선거리에 곱한 값", "layover_ratio": "운행시간 대비 회차 여유", "layover_min": "회차 여유 최소",
            "walk_transfer_m": "걸어서 갈아타는 거리", "fare_won": "1승차당 평균 수입", "cost_vehicle_day_won": "1대 1일 원가"}


def network_page(title: str, picked: list[Route], context: list[Route], cells, buffer_m, tables: list[tuple[str, dict]],
                 labels: dict, rides: list[tuple[str, Ridership]] = (), sample_note: str = "") -> str:
    body = [map_svg(context, picked, [], cells, buffer_m)]
    for name, rd in rides:
        body.append(f'<h2>{h(name)} 시간대별 하루 평균 승하차 ({h(rd.month)})</h2>{hourly_svg(rd)}')
    for name, m in tables:
        body.append(f"<h2>{h(name)}</h2>{measure_table(m, labels)}")
    return _page(title, "노선 지도와 지표", "".join(body), sample_note)
