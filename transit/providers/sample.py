"""키 없이 돌려 보는 샘플 노선망. 실제 노선·이용량이 아니다(data/sample_seongbuk.json 의 notice 참고)."""
from __future__ import annotations

import json
from pathlib import Path

from .. import geo
from ..http import TransitError
from ..model import Cell, Leg, Ridership, Route, Stop
from .base import Provider

FILE = Path(__file__).resolve().parents[1] / "data" / "sample_seongbuk.json"


class SampleProvider(Provider):
    city, label, sample = "sample", "샘플 노선망(성북구 삼선·보문 일대를 본뜬 가상 자료)", True

    def __init__(self, path: Path = FILE):
        d = json.loads(path.read_text(encoding="utf-8"))
        self.notice, self.proposals = d["notice"], d.get("proposals", {})
        self.stops = {k: Stop(k, v[0], v[1], v[2]) for k, v in d["stops"].items()}
        self.raw = d["routes"]
        self.cells = [Cell(c[1], c[2], c[3], c[0]) for c in d["population"]]

    def search_routes(self, keyword):
        return [{"id": k, "name": r["name"], "type": r["type"], "from": self.stops[r["stops"][0]].name,
                 "to": self.stops[r["stops"][-1]].name, "headway_min": r["headway_min"]}
                for k, r in self.raw.items() if not keyword or keyword in k or keyword in r["name"]]

    def route(self, name_or_id):
        k = self.pick(name_or_id)["id"]
        r = self.raw[k]
        out = [self.stops[s] for s in r["stops"]]
        loop = out + out[-2::-1]
        legs = []
        for i, s in enumerate(loop):
            d = geo.dist(loop[i - 1].pos, s.pos) * r["detour"] if i else None
            legs.append(Leg(s, round(d) if d else None, speed_kmh=r["speed_kmh"] if i else None, turn=i == len(out) - 1))
        return Route(k, r["name"], r["type"], legs, headway_min=r["headway_min"], first=r["first"], last=r["last"], source="샘플")

    def search_stops(self, keyword):
        return [s for s in self.stops.values() if keyword in s.name or keyword == s.id]

    def arrivals(self, route, stop=None):
        raise TransitError("샘플 노선망에는 실시간 도착정보가 없습니다. 공공데이터포털 키를 넣고 city='seoul' 로 부르세요.")

    def ridership(self, route, month=None):
        r = self.raw.get(route.id)
        if not r:
            raise TransitError("샘플에 없는 노선입니다")
        shape = [0, 0, 0, 0, 0, 1, 4, 10, 11, 6, 5, 5, 5, 5, 5, 6, 7, 9, 9, 6, 4, 3, 2, 1]
        k = sum(shape)
        rd = Ridership("샘플월", 30, source="샘플")
        for sid, day in r["boardings"].items():
            rd.board[sid] = [day * x / k for x in shape]
            rd.alight[sid] = [day * x / k for x in shape[-1:] + shape[:-1]]
            rd.names[sid] = self.stops[sid].name
        return rd

    def population(self, stops, buffer_m):
        return self.cells
