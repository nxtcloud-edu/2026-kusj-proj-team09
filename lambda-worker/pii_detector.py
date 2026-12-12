"""개인정보 텍스트 탐지. 1단계(정규식과 형식 검증)와 2단계(앵커 키워드 공간 탐색)가 구현되어 있다.

3단계(NER)는 같은 `Span`을 반환해 `merge_spans`로 문자 구간 기준으로 병합한다.
구간은 `[start, end)` 문자 인덱스이고, 입력 문자열은 호출자의 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

SOURCE_REGEX = "REGEX"
SOURCE_ANCHOR = "ANCHOR"
SOURCE_NER = "NER"


@dataclass(frozen=True)
class Span:
    """탐지 구간. 1~3단계가 공통으로 쓴다.

    `parts`는 하위 구간이다. `RRN`은 뒷자리 7자리 구간을 `parts["back"]`에 담는다.
    """

    start: int
    end: int
    type: str  # RRN, PHONE, EMAIL, CARD, ACCOUNT, BIRTH_DATE (2·3단계에서 NAME, ADDRESS 등 추가)
    source: str  # REGEX | ANCHOR | NER
    confidence: float
    parts: dict[str, tuple[int, int]] = field(default_factory=dict, compare=False)


# --- 주민등록번호·외국인등록번호 ---------------------------------------------------
# YYMMDD(월 01~12, 일 01~31) + 구분자(선택) + 성별 1~8 + 6자리
_RRN = re.compile(
    r"(?<!\d)(?P<front>\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))"
    r"(?P<sep>-?)(?P<back>[1-8]\d{6})(?!\d)"
)

# --- 전화번호 ---------------------------------------------------------------------
_SEP = r"[-.\s]"
_PHONE = re.compile(
    r"(?<![\d-])(?:"
    # 휴대폰: 010/011/016/017/018/019, 구분자 선택
    rf"01[016789](?:{_SEP}?)\d{{3,4}}(?:{_SEP}?)\d{{4}}"
    # 국제 표기: +82 10-1234-5678
    rf"|\+82{_SEP}?10{_SEP}?\d{{3,4}}{_SEP}?\d{{4}}"
    # 지역번호: 02, 031~033, 041~044, 051~055, 061~064 (구분자 필수)
    rf"|0(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]){_SEP}\d{{3,4}}{_SEP}\d{{4}}"
    # 대표번호: 15xx, 16xx, 18xx 등 (하이픈·점 구분자 필수)
    r"|1[5-9]\d{2}[-.]\d{4}"
    r")(?![\d-])"
)

_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
)

# 16자리, 4자리 묶음 사이 구분자는 모두 같아야 한다(없음, 하이픈, 공백).
_CARD = re.compile(
    r"(?<![\d-])\d{4}(?P<sep>[- ]?)\d{4}(?P=sep)\d{4}(?P=sep)\d{4}(?![\d-])"
)

# 숫자와 하이픈 묶음. 숫자 개수는 코드에서 10~14자리로 제한한다.
_ACCOUNT = re.compile(r"(?<![\d-])\d{2,6}(?:-\d{2,8}){1,3}(?![\d-])")
# 날짜(YYYY-MM-DD)로 시작하는 묶음은 계좌번호가 아니다. OCR이 날짜와 시각 사이 공백을 빼먹으면
# "2026-12-1014:00"처럼 날짜 뒤에 숫자가 붙어 계좌 형태가 된다.
_DATE_PREFIX = re.compile(r"(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])")

# --- 생년월일 ---------------------------------------------------------------------
_DATE = (
    r"(?:(?:19|20)\d{2}\s*[-./년]\s*(?:0?[1-9]|1[0-2])\s*[-./월]\s*(?:0?[1-9]|[12]\d|3[01])(?:\s*일)?"
    r"|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
    r"|\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))"
)
_BIRTH_ANCHOR_BEFORE = re.compile(
    rf"(?:생년월일|생일|출생일|출생)\s*[:：]?\s*(?P<date>{_DATE})(?!\d)"
)
_BIRTH_ANCHOR_AFTER = re.compile(rf"(?<!\d)(?P<date>{_DATE})\s*(?:출생|생)(?![가-힣])")

# --- 신뢰도 -----------------------------------------------------------------------
_CONF = {
    "RRN": 0.95,
    "RRN_NO_SEP": 0.85,
    "PHONE": 0.9,
    "EMAIL": 0.95,
    "CARD": 0.95,
    "ACCOUNT": 0.5,  # 앵커(2단계) 없이는 오탐이 많아 낮게 둔다
    "BIRTH_DATE": 0.9,
}


def luhn_valid(digits: str) -> bool:
    """Luhn 검사. 숫자 이외 문자가 있으면 False."""
    if not digits.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _detect_rrn(text: str) -> list[Span]:
    spans = []
    for m in _RRN.finditer(text):
        conf = _CONF["RRN"] if m.group("sep") else _CONF["RRN_NO_SEP"]
        spans.append(
            Span(
                m.start(),
                m.end(),
                "RRN",
                SOURCE_REGEX,
                conf,
                {"back": (m.start("back"), m.end("back"))},
            )
        )
    return spans


def _detect_simple(text: str, pattern: re.Pattern, type_: str) -> list[Span]:
    return [
        Span(m.start(), m.end(), type_, SOURCE_REGEX, _CONF[type_])
        for m in pattern.finditer(text)
    ]


def _detect_card(text: str) -> list[Span]:
    spans = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if luhn_valid(digits):
            spans.append(Span(m.start(), m.end(), "CARD", SOURCE_REGEX, _CONF["CARD"]))
    return spans


def _detect_birth_date(text: str) -> list[Span]:
    spans: dict[tuple[int, int], Span] = {}
    for pattern in (_BIRTH_ANCHOR_BEFORE, _BIRTH_ANCHOR_AFTER):
        for m in pattern.finditer(text):
            key = (m.start("date"), m.end("date"))
            spans[key] = Span(
                key[0], key[1], "BIRTH_DATE", SOURCE_REGEX, _CONF["BIRTH_DATE"]
            )
    return list(spans.values())


def _overlaps(a: Span, b: Span) -> bool:
    return a.start < b.end and b.start < a.end


def _detect_account(text: str, others: list[Span]) -> list[Span]:
    """숫자 10~14자리 하이픈 패턴. 주민번호·전화번호·카드번호와 겹치면 제외한다."""
    spans = []
    for m in _ACCOUNT.finditer(text):
        if not 10 <= len(re.sub(r"\D", "", m.group())) <= 14:
            continue
        if _DATE_PREFIX.match(m.group()):
            continue
        span = Span(m.start(), m.end(), "ACCOUNT", SOURCE_REGEX, _CONF["ACCOUNT"])
        if not any(_overlaps(span, o) for o in others):
            spans.append(span)
    return spans


def detect_regex(text: str) -> list[Span]:
    """1단계: 정규식과 형식 검증으로 `[start, end)` 구간을 탐지한다. 시작 위치 순으로 반환한다."""
    spans = (
        _detect_rrn(text)
        + _detect_simple(text, _PHONE, "PHONE")
        + _detect_simple(text, _EMAIL, "EMAIL")
        + _detect_card(text)
        + _detect_birth_date(text)
    )
    spans += _detect_account(text, spans)
    return sorted(spans, key=lambda s: (s.start, s.end, s.type))
# =====================================================================================
# 2단계: 앵커 키워드 공간 탐색
# =====================================================================================
#
# OCR 단어(줄) 박스를 `\n`으로 이어 붙인 문서 텍스트에서 `[start, end)`를 구한다.
# 라벨 박스 하나가 앵커 키워드로 시작하면
#   1) 같은 박스에서 콜론(또는 공백) 뒤에 값이 있으면 그 구간을 쓰고,
#   2) 값이 없으면 라벨 박스와 Y 중심 차이가 `0.6 × 라벨 높이` 이내인 오른쪽 박스 중
#      가장 가까운 박스 전체를 값으로 쓴다.

Polygon = list[list[float]]  # [[x, y] x 4], 좌상단부터 시계 방향

Y_CENTER_RATIO = 0.6  # 라벨 높이 대비 Y 중심 허용 차이

# 유형별 앵커 키워드. 공백은 `\s*`로 느슨하게 맞춘다(OCR이 띄어쓰기를 바꾸는 경우 대비).
_ANCHORS: dict[str, tuple[str, ...]] = {
    "NAME": (
        "성명", "이름", "받는분", "받는사람", "받으시는분", "수령인", "수취인", "수신인",
        "예금주", "고객명", "성함", "담당자", "작성자", "신청인",
    ),
    "ADDRESS": ("주소", "배송지", "배송주소", "도착지", "받는주소", "거주지", "자택주소", "등록기준지"),
    "ACCOUNT": ("계좌번호", "계좌", "입금계좌", "환불계좌"),
    "PHONE": (
        "연락처", "전화번호", "휴대폰번호", "휴대전화", "휴대폰", "핸드폰번호", "핸드폰",
        "전화", "연락처", "tel", "hp",
    ),
}
_ANCHOR_CONF = 0.8


def _keyword_pattern(word: str) -> str:
    return r"\s*".join(re.escape(ch) for ch in word)


_ANCHOR_LOOKUP: list[tuple[str, str]] = sorted(
    {(w, t) for t, words in _ANCHORS.items() for w in words},
    key=lambda wt: -len(wt[0]),  # 긴 키워드 우선("받는분"이 "받는"보다 먼저)
)
_ANCHOR_RE = re.compile(
    r"^\s*(?P<kw>"
    + "|".join(f"(?P<k{i}>{_keyword_pattern(w)})" for i, (w, _) in enumerate(_ANCHOR_LOOKUP))
    + r")(?P<sep>\s*[:：]\s*|\s+|$)(?P<value>.*)$",
    re.IGNORECASE | re.DOTALL,
)
# 박스 끝에 붙은 라벨("안녕하세요, 담당자"처럼 OCR이 앞 문구와 라벨을 한 박스로 묶은 경우).
# 값은 오른쪽 박스에서 찾는다. 라벨 앞은 박스 시작이거나 공백·쉼표·마침표여야 한다.
_ANCHOR_TAIL_RE = re.compile(
    r"(?:^|[\s,，.])(?P<kw>"
    + "|".join(f"(?P<k{i}>{_keyword_pattern(w)})" for i, (w, _) in enumerate(_ANCHOR_LOOKUP))
    + r")\s*[:：]?\s*$",
    re.IGNORECASE,
)
# 박스 끝 라벨 뒤의 이름은 문장 속 단어일 수 있어 한글 2~5자만 받는다.
_HANGUL_NAME = re.compile(r"^[가-힣]{2,5}$")

def _keyword_type(m: re.Match) -> str:
    index = next(i for i in range(len(_ANCHOR_LOOKUP)) if m.group(f"k{i}") is not None)
    return _ANCHOR_LOOKUP[index][1]


@dataclass(frozen=True)
class TextBox:
    """OCR 단어(줄) 박스 하나. `offset`은 문서 텍스트에서 이 박스 텍스트의 시작 인덱스."""

    text: str
    polygon: Polygon
    offset: int


def build_document(items: list[tuple[str, Polygon]]) -> tuple[str, list[TextBox]]:
    """`(텍스트, 다각형)` 목록을 `\n`으로 이어 문서 텍스트와 오프셋이 붙은 박스 목록으로 만든다."""
    boxes: list[TextBox] = []
    pos = 0
    for text, polygon in items:
        boxes.append(TextBox(text, polygon, pos))
        pos += len(text) + 1
    return "\n".join(t for t, _ in items), boxes


def _geometry(polygon: Polygon) -> tuple[float, float, float, float, float]:
    """(중심 x, 중심 y, 높이, 왼쪽 x, 오른쪽 x). 높이는 좌측 변 길이라 기울어져도 맞는다."""
    pts = np.asarray(polygon, dtype=float)
    cx, cy = pts.mean(axis=0)
    height = float(np.linalg.norm(pts[3] - pts[0]))
    return float(cx), float(cy), height, float(pts[:, 0].min()), float(pts[:, 0].max())


def _is_anchor_only(text: str) -> bool:
    m = _ANCHOR_RE.match(text)
    return bool(m) and not m.group("value").strip()


def _value_ok(type_: str, value: str) -> bool:
    """값이 해당 유형답게 생겼는지. 라벨 뒤에 엉뚱한 문구가 와도 걸러낸다."""
    digits = sum(ch.isdigit() for ch in value)
    if type_ == "NAME":
        if "".join(value.split()) in {"출생연월일", "출생년월일", "생년월일", "주민등록번호"}:
            return False
        return 2 <= len(value) <= 20 and digits == 0
    if type_ == "ADDRESS":
        return len(value) >= 4
    if type_ == "ACCOUNT":
        return 8 <= digits <= 20
    if type_ == "PHONE":
        return 7 <= digits <= 15
    return False


def _stripped_span(text: str, base: int, start: int, end: int) -> tuple[int, int] | None:
    """`text[start:end]`의 앞뒤 공백을 뺀 문서 기준 구간. 비어 있으면 None."""
    chunk = text[start:end]
    stripped = chunk.strip()
    if not stripped:
        return None
    lead = len(chunk) - len(chunk.lstrip())
    return base + start + lead, base + start + lead + len(stripped)


def _nearest_right(anchor: TextBox, boxes: list[TextBox]) -> TextBox | None:
    ax, ay, ah, _, a_right = _geometry(anchor.polygon)
    best: tuple[float, TextBox] | None = None
    for box in boxes:
        if box is anchor or not box.text.strip() or _is_anchor_only(box.text):
            continue
        bx, by, _, b_left, _ = _geometry(box.polygon)
        if bx <= ax or abs(by - ay) > Y_CENTER_RATIO * ah:
            continue
        gap = b_left - a_right
        if gap < -0.5 * ah:  # 라벨과 많이 겹치는 박스는 같은 줄의 오른쪽 값이 아니다
            continue
        if best is None or gap < best[0]:
            best = (gap, box)
    return best[1] if best else None


def detect_anchor(boxes: list[TextBox]) -> list[Span]:
    """2단계: 앵커 키워드 옆의 값을 `NAME`, `ADDRESS`, `ACCOUNT`, `PHONE` 구간으로 반환한다.

    구간은 `build_document`가 만든 문서 텍스트 기준이다. 시작 위치 순으로 정렬한다.
    """
    spans: list[Span] = []
    for box in boxes:
        m = _ANCHOR_RE.match(box.text)
        found = None
        tail = False
        if m:
            type_ = _keyword_type(m)
            if m.group("value").strip():
                found = _stripped_span(box.text, box.offset, m.start("value"), m.end("value"))
                value = box.text[m.start("value") : m.end("value")].strip()
        else:
            m = _ANCHOR_TAIL_RE.search(box.text)
            if not m:
                continue
            type_ = _keyword_type(m)
            tail = True
        if found is None:
            target = _nearest_right(box, boxes)
            if target is not None:
                found = _stripped_span(target.text, target.offset, 0, len(target.text))
                value = target.text.strip()
        if found and type_ == "ADDRESS":
            from address_detector import address_value

            value = address_value(value)
            found = (found[0], found[0] + len(value))
        if found and type_ == "NAME" and re.fullmatch(r"[가-힣]", value):
            spans.append(Span(*found, type_, SOURCE_ANCHOR, _ANCHOR_CONF))
            continue
        if found and _value_ok(type_, value) and (not tail or type_ != "NAME" or _HANGUL_NAME.match(value)):
            spans.append(Span(found[0], found[1], type_, SOURCE_ANCHOR, _ANCHOR_CONF))
    return sorted(spans, key=lambda s: (s.start, s.end, s.type))


# =====================================================================================
# 단계 병합
# =====================================================================================

_SOURCE_PRIORITY = {SOURCE_REGEX: 2, SOURCE_ANCHOR: 1, SOURCE_NER: 0}


def merge_spans(*groups: list[Span]) -> list[Span]:
    """1~3단계 결과를 문자 구간 기준으로 합친다.

    - 겹치는 구간이 같은 유형이면 합집합 구간 하나로 합친다. 신뢰도와 출처, `parts`는
      가장 신뢰도가 높은 구간(동률이면 REGEX > ANCHOR > NER)의 것을 쓴다.
    - 겹치는 구간의 유형이 다르면 신뢰도가 높은 쪽만 남긴다(동률이면 같은 우선순위).
      예: 앵커가 `ACCOUNT`로 분류한 번호가 신뢰도 낮은 정규식 `ACCOUNT`와 겹치면 하나로 합쳐진다.
    """
    def rank(s: Span) -> tuple[float, int]:
        return (s.confidence, _SOURCE_PRIORITY.get(s.source, -1))

    spans = sorted((s for g in groups for s in g), key=lambda s: (-rank(s)[0], -rank(s)[1], s.start))
    kept: list[Span] = []
    for span in spans:  # 신뢰도 높은 순으로 넣고, 낮은 쪽이 겹치면 흡수하거나 버린다
        clash = [k for k in kept if _overlaps(span, k)]
        if not clash:
            kept.append(span)
            continue
        same = [k for k in clash if k.type == span.type]
        if same and len(same) == len(clash):
            top = same[0]
            merged = Span(
                min(span.start, *(k.start for k in same)),
                max(span.end, *(k.end for k in same)),
                top.type,
                top.source,
                top.confidence,
                top.parts,
            )
            kept = [k for k in kept if k not in same] + [merged]
    return sorted(kept, key=lambda s: (s.start, s.end, s.type))


_STREET = re.compile(
    r"(?:[가-힣]{1,8}[시도군구읍면]\s*){1,4}[가-힣0-9·]{1,15}(?:로|길|동|리)\s*"
    r"\d+(?:-\d+)?(?:번지)?(?:\s*\([^()]+\))?"
)
_DETAIL = re.compile(r"\([가-힣0-9 ,.-]+(?:동|리|가|아파트)[가-힣0-9 ,.-]*\)|(?:\d+동\s*)?\d+호")


def _address_lines(boxes: list[TextBox]) -> list[Span]:
    """라벨 없는 도로명·지번 줄과 바로 아래에 정렬된 상세주소를 연결한다."""
    spans = []
    for box in boxes:
        label = _ANCHOR_RE.match(box.text)
        if label and _keyword_type(label) != "ADDRESS":
            continue
        value = label.group("value") if label else box.text
        if not _STREET.fullmatch(value.strip()):
            continue
        start = box.offset + (label.start("value") if label else 0)
        spans.append(Span(start, box.offset + len(box.text), "ADDRESS", SOURCE_REGEX, 0.94))
        _, y, h, left, _ = _geometry(box.polygon)
        for other in boxes:
            if not _DETAIL.fullmatch(other.text.strip()):
                continue
            _, cy, _, x, _ = _geometry(other.polygon)
            if 0.5 * h < cy - y <= 1.7 * h and abs(x - left) <= h:
                spans.append(Span(other.offset, other.offset + len(other.text), "ADDRESS", SOURCE_ANCHOR, 0.9))
    return spans


def detect_text(text: str, boxes: list[TextBox] | None = None) -> list[Span]:
    """1~3단계를 모두 돌려 병합한 구간을 반환한다.

    `boxes`가 없으면 공간 정보가 필요한 2단계(앵커)는 건너뛴다. NER 모델 파일이 없으면
    `FileNotFoundError`가 그대로 올라간다(호출자가 오류 코드로 바꾼다).
    """
    from address_detector import address_spans
    from document_fields import extended_fields, recommend, shipping_spans
    from ner_context import contextual_entities
    from ner_detector import detect_ner

    candidates = detect_ner(text)
    shipping = recommend(text) == "SHIPPING"
    anchors = detect_anchor(boxes) if boxes else []
    ner = list(contextual_entities(text, boxes or [], candidates, detect_ner, shipping, anchors))
    groups = [detect_regex(text), address_spans(text, shipping)]
    if boxes:
        groups.extend([anchors, _address_lines(boxes)])
        if "운전면허증" in re.sub(r"\s+", "", text):
            # 면허증의 발급기관과 관인에 찍힌 지명은 소지자의 주소가 아니다.
            seals = set()
            for b in boxes:
                value = b.text.strip()
                if re.fullmatch(r"\d{2}-\d{2}-\d{6}-\d{2}", value) or (
                    re.fullmatch(r"[A-Z0-9]{6}", value) and not value.isdigit() and not value.isalpha()
                ):
                    groups.append([Span(b.offset, b.offset + len(b.text), "LICENSE", SOURCE_ANCHOR, 0.95)])
                if "경찰청장" in value or re.fullmatch(r"[가-힣]{2,4}(?:특별|광역)", value):
                    seals.update(range(b.offset, b.offset + len(b.text)))
            ner = [s for s in ner if s.type != "ADDRESS" or s.start not in seals]
    if boxes and shipping:
        groups.append(shipping_spans(boxes))
    groups.append(ner)
    base = merge_spans(*groups)
    # 선택형 유형이 기존 기본 마스킹(특히 주민번호, 생년월일)을 덮어쓰지 않게 한다.
    extra = extended_fields(text, boxes or [], candidates)
    return merge_spans(base, [s for s in extra if not any(_overlaps(s, b) for b in base)])
