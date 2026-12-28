"""도시 이름 → 자료 제공자. 새 도시는 base.Provider 를 채운 클래스를 하나 더 만들어 여기에 넣으면 된다."""
from __future__ import annotations

from ..http import TransitError
from .base import Provider
from .sample import SampleProvider
from .seoul import SeoulProvider
from .tago import TagoProvider

_made: dict[str, Provider] = {}


def get(city: str) -> Provider:
    c = (city or "").strip().lower()
    c = {"샘플": "sample", "서울": "seoul", "서울특별시": "seoul"}.get(c, c)
    if c not in _made:
        if c == "sample":
            _made[c] = SampleProvider()
        elif c == "seoul":
            _made[c] = SeoulProvider()
        elif c.startswith("tago:") and c[5:].isdigit():
            _made[c] = TagoProvider(c[5:])
        else:
            raise TransitError("city 는 'sample', 'seoul', 'tago:<도시코드>' 가운데 하나입니다. 도시코드는 list_cities 로 찾으세요.")
    return _made[c]
