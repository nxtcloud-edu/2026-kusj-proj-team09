"""좌표와 무관한 주소 탐지. 원문 줄의 인덱스를 유지하고 공공 지명만 캐시한다."""

import re
from functools import lru_cache
from pathlib import Path

from pii_detector import SOURCE_ANCHOR, SOURCE_REGEX, Span

_SUFFIX = re.compile(
    r"통합특별시$|특별자치[시도]$|특별시$|광역시$|동\d+가$|[도시군구읍면동]$"
)
_SHORT = {
    "경상남도": "경남",
    "경상북도": "경북",
    "충청남도": "충남",
    "충청북도": "충북",
    "전남광주통합특별시": "전남",
}


def _aliases(name):
    short = _SUFFIX.sub("", name)
    return {s for s in (name, short, _SHORT.get(name, "")) if len(s) >= 2}


@lru_cache(maxsize=1)
def _regions():
    names, pairs, lots = set(), set(), set()
    path = Path(__file__).with_name("korean_regions.txt")
    with path.open(encoding="utf-8") as data:
        for line in data:
            kind, parent, *children = line.split()
            if kind == "리":
                lots.update(children)
                continue
            roots = _aliases(parent)
            names.update(roots)
            for child in children:
                variants = _aliases(child)
                names.update(variants)
                pairs.update(a + b for a in roots for b in variants)
                if child.endswith(("동", "가", "읍", "면")):
                    lots.add(child)
    names.update({"서울시", "세종시", "강원도", "전라북도", "전라남도", "광주광역시"})
    return names, pairs, lots


# 지명 하나만으로는 판정하지 않는다. 예를 들어 '신사', '고양', '중앙'은 일반어이기도 하다.
_BRANCH = re.compile(
    r"(.{2,16}?)(?:중앙|동부|서부|남부|북부|집배점|영업소|배송센터|대리점)"
)
_LABEL = re.compile(
    r"^(?:집배점|배송지역|배달지역|담당영업소|배송지|배송주소|받는주소|거주지|자택주소|등록기준지|주소)\s*[:：]\s*"
)
# OCR이 숫자로 둘러싸인 0과 1을 영문자로 읽었을 때만 허용한다.
_NUMBER = r"\d(?:[0-9OlI]{0,3}\d)?(?:-\d{1,5})?"
_ROAD = re.compile(rf"([가-힣0-9·.]+(?:로|길))(?:지하)?{_NUMBER}")
_LOT = re.compile(rf"([가-힣0-9]+[동리가읍면])산?{_NUMBER}(?:번지)?")
_DETAIL = re.compile(
    r"(?:\([가-힣A-Za-z0-9,.\-·+]{1,40}\))?"
    r"(?:[가-힣A-Za-z0-9·+\-]{1,24}(?:아파트|빌딩|타워|오피스텔|빌라|상가))?"
    r"(?:[A-Za-z0-9]{1,5}동)?(?:(?:지하)?\d{1,3}층)?(?:\d{1,5}호)?"
)
_DASHES = str.maketrans("–—−‐‑－", "------")


_NEXT_FIELD = re.compile(
    r"(?:\s+|[|,;/])(?:연락처|전화번호|휴대폰|휴대전화|성명|이름|상품명|배송메모|수량|주민등록번호)\s*[:：]"
)


def address_value(text):
    """같은 OCR 줄의 다음 라벨을 넘지 않는다."""
    return _NEXT_FIELD.split(text, maxsplit=1)[0].rstrip()


def _region_prefix(value, names):
    # 붙여 쓴 시·도/시·군·구/읍·면을 분해한다. 줄마다 소수의 시작점만 검사한다.
    positions = {0}
    for _ in range(4):
        positions = {
            j
            for i in positions
            for j in range(i + 2, min(len(value), i + 10) + 1)
            if value[i:j] in names
        }
        if len(value) in positions:
            return True
        if not positions:
            break
    return False


def _street(value, context):
    names, _, lots = _regions()
    for pattern in (_ROAD, _LOT):
        m = pattern.match(value)
        if not m or not _DETAIL.fullmatch(value[m.end() :]):
            continue
        place = m[1]
        if pattern is _LOT:
            return any(
                place[i:] in lots and (not i or _region_prefix(place[:i], names))
                for i in range(len(place))
            )
        # '구로'처럼 지역명이 로로 끝나는 경우와 '참고로 3' 같은 문구를 구분한다.
        return context or any(place[:i] in names for i in range(2, len(place) - 1))
    return False


def address_spans(text, shipping):
    names, pairs, _ = _regions()
    spans = []
    detail_lines = 0
    region_line = None
    offset = 0
    for line in text.splitlines(keepends=True):
        raw = line.strip()
        label = _LABEL.match(raw)
        part = raw[label.end() :] if label else raw
        start = offset + len(line.rstrip()) - len(part)
        offset += len(line)
        part = address_value(part)
        end = start + len(part)
        value = "".join(part.split()).translate(_DASHES).replace(",", "")
        previous_region = region_line
        region_line = None
        if (
            value
            and len(value) <= 100
            and _street(value, bool(label or previous_region))
        ):
            if previous_region:
                spans.append(previous_region)
            spans.append(Span(start, end, "ADDRESS", SOURCE_REGEX, 0.94))
            detail_lines = 2
        elif detail_lines and value and _DETAIL.fullmatch(value):
            detail_lines -= 1
            spans.append(Span(start, end, "ADDRESS", SOURCE_ANCHOR, 0.82))
        else:
            detail_lines = 0
            if value in pairs or (
                value in names and value.endswith(("시", "도", "군", "구", "면", "읍"))
            ):
                region_line = Span(start, end, "ADDRESS", SOURCE_ANCHOR, 0.89)
            if not (shipping or label):
                continue
            branch = _BRANCH.fullmatch(value)
            if (
                (label and value in names)
                or value in pairs
                or (branch and (branch[1] in names or branch[1] in pairs))
            ):
                spans.append(Span(start, end, "ADDRESS", SOURCE_ANCHOR, 0.83))
    return spans
