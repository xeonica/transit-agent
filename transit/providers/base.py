from __future__ import annotations

from ..http import TransitError
from ..model import Cell, Ridership, Route, Stop


class Provider:
    """도시 하나의 자료. 없는 자료는 지어내지 말고 TransitError 로 이유를 알린다."""
    city = ""
    label = ""
    sample = False

    def search_routes(self, keyword: str) -> list[dict]:
        raise NotImplementedError

    def route(self, name_or_id: str) -> Route:
        raise NotImplementedError

    def search_stops(self, keyword: str) -> list[Stop]:
        raise TransitError(f"{self.label}: 정류장 검색은 아직 지원하지 않습니다")

    def arrivals(self, route: str, stop: str | None = None) -> list[dict]:
        raise TransitError(f"{self.label}: 도착정보는 아직 지원하지 않습니다")

    def ridership(self, route: Route, month: str | None = None) -> Ridership:
        raise TransitError(f"{self.label}: 승하차 자료는 아직 연결하지 않았습니다")

    def population(self, stops: list[Stop], buffer_m: float) -> list[Cell]:
        return []

    def find_stop(self, name: str) -> Stop | None:
        """이름이 정확히 같은 정류장. 여러 곳이면 고르지 않고 오류로 알린다."""
        hits = [s for s in self.search_stops(name) if s.name.replace(" ", "") == name.replace(" ", "")]
        return hits[0] if hits else None

    def pick(self, name: str) -> dict:
        rows = self.search_routes(name)
        exact = [r for r in rows if name in (r["id"], r["name"])]
        if len(exact) == 1:
            return exact[0]
        if not rows:
            raise TransitError(f"{self.label}: '{name}' 노선이 없습니다")
        raise TransitError(f"'{name}'에 맞는 노선이 여러 개입니다. id 로 골라 주세요: "
                           + ", ".join(f"{r['name']}({r['id']})" for r in rows[:10]))
