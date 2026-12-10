"""개인정보 텍스트 탐지. 이 파일에는 1단계(정규식과 형식 검증)만 구현되어 있다.

2단계(앵커 키워드 공간 탐색)와 3단계(NER)는 같은 `Span`을 반환해 문자 구간 기준으로 병합한다.
구간은 `[start, end)` 문자 인덱스이고, 입력 문자열은 호출자의 지역 변수로만 다루며 로그를 남기지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SOURCE_REGEX = "REGEX"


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
