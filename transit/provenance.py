"""값의 성격 표시 — 추정값이 측정값처럼 보이지 않게 모든 수치에 붙인다.

제공  기관 API·파일이 준 값 그대로
계산  제공값만으로 산식대로 계산한 값
추정  가정(속도·우회계수·반경 등)이 하나라도 들어간 값
가정  사용자가 넣었거나 기본값으로 둔 전제
샘플 자료로 돌리면 어떤 값이든 sample=True 가 함께 붙는다.
"""
from __future__ import annotations

GIVEN, CALC, EST, ASSUME = "제공", "계산", "추정", "가정"


def q(value, unit: str, kind: str, basis: str, sample: bool = False) -> dict:
    if isinstance(value, float):
        value = round(value, 3)
    d = {"value": value, "unit": unit, "kind": kind, "basis": basis}
    if sample:
        d["sample"] = True
    return d


def worst(*kinds: str) -> str:
    """여러 입력으로 만든 값의 성격: 하나라도 추정·가정이면 추정."""
    return EST if any(k in (EST, ASSUME) for k in kinds) else CALC


def shown(d: dict | None) -> str:
    if not d or d["value"] is None:
        return "자료 없음"
    v = d["value"]
    if isinstance(v, bool):
        t = "예" if v else "아니오"
    elif isinstance(v, (int, float)):
        t = f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}".rstrip("0").rstrip(".")
    else:
        t = str(v)
    return f"{t}{d['unit']}"
