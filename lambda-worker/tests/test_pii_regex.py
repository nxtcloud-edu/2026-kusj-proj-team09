"""1단계 정규식 탐지 단위 테스트. 모든 번호·이름은 형식만 맞춘 가상 값이다.

단언 실패 시 입력 문자열이 출력에 섞이지 않도록 구간과 유형만 비교한다.
"""

import pytest

_CASE = lambda _: "case"

from pii_detector import Span, detect_regex, luhn_valid


def found(text: str, type_: str) -> list[tuple[int, int]]:
    return [(s.start, s.end) for s in detect_regex(text) if s.type == type_]


def types(text: str) -> list[str]:
    return [s.type for s in detect_regex(text)]


# --- RRN --------------------------------------------------------------------------
def test_RRN_하이픈_있음_전체와_뒷자리_구간():
    text = "번호 900101-1234567 끝"
    (span,) = [s for s in detect_regex(text) if s.type == "RRN"]
    assert (span.start, span.end) == (3, 17)
    assert span.parts["back"] == (10, 17)
    assert span.source == "REGEX"
    assert 0 < span.confidence <= 1


def test_RRN_하이픈_없음():
    (span,) = [s for s in detect_regex("9001011234567") if s.type == "RRN"]
    assert (span.start, span.end) == (0, 13)
    assert span.parts["back"] == (6, 13)


@pytest.mark.parametrize("gender", "12345678", ids=_CASE)
def test_RRN_성별코드_1_8_허용_외국인_포함(gender):
    assert found(f"900101-{gender}234567", "RRN") == [(0, 14)]


@pytest.mark.parametrize(
    "text",
    [
        "900101-9234567",  # 성별 코드 9
        "900101-0234567",  # 성별 코드 0
        "901301-1234567",  # 월 13
        "900001-1234567",  # 월 00
        "900132-1234567",  # 일 32
        "900100-1234567",  # 일 00
        "9001011-234567",  # 구분자 위치 오류
        "1900101-1234567",  # 앞에 숫자가 더 붙음
        "900101-12345678",  # 뒤에 숫자가 더 붙음
    ],
    ids=_CASE,
)
def test_RRN_형식_오류는_탐지하지_않는다(text):
    assert found(text, "RRN") == []


# --- PHONE ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "number",
    [
        "010-1234-5678",
        "010-123-4567",
        "01012345678",
        "011-123-4567",
        "010.1234.5678",
        "+82 10-1234-5678",
        "02-123-4567",
        "02-1234-5678",
        "031-123-4567",
        "051-1234-5678",
        "1588-1234",
        "1644-0000",
    ],
    ids=_CASE,
)
def test_PHONE_정탐(number):
    text = f"연락처 {number} 입니다"
    assert found(text, "PHONE") == [(4, 4 + len(number))]


@pytest.mark.parametrize(
    "text",
    [
        "2026-01-02",
        "1234-5678",
        "010-12-3456",
        "020-1234-5678",  # 없는 지역번호
        "010-1234-56789",  # 자리 수 초과
        "9010-1234-5678",  # 앞에 숫자가 붙음
        "수량 15 개",
    ],
    ids=_CASE,
)
def test_PHONE_오탐_방지(text):
    assert found(text, "PHONE") == []


# --- EMAIL ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "email",
    ["test.user@example.com", "a_b+c@mail.example.co.kr", "x-1@sub.test.org"],
    ids=_CASE,
)
def test_EMAIL_정탐(email):
    text = f"메일: {email}, 감사합니다"
    assert found(text, "EMAIL") == [(4, 4 + len(email))]


@pytest.mark.parametrize(
    "text",
    ["user@", "@example.com", "user@example", "골뱅이@ 없음", "a@b.c"],
    ids=_CASE,
)
def test_EMAIL_오탐_방지(text):
    assert found(text, "EMAIL") == []


# --- CARD -------------------------------------------------------------------------
@pytest.mark.parametrize(
    "number",
    [
        "4111111111111111",
        "4111-1111-1111-1111",
        "4111 1111 1111 1111",
        "5500-0000-0000-0004",
    ],
    ids=_CASE,
)
def test_CARD_Luhn_통과(number):
    assert found(f"카드 {number}", "CARD") == [(3, 3 + len(number))]


@pytest.mark.parametrize(
    "text",
    [
        "카드 4111-1111-1111-1112",  # Luhn 실패
        "카드 4111-1111-1111",  # 12자리
        "카드 41111111111111111",  # 17자리
        "카드 4111-1111 1111-1111",  # 구분자 혼용
    ],
    ids=_CASE,
)
def test_CARD_오탐_방지(text):
    assert found(text, "CARD") == []


def test_luhn_검사_함수():
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert not luhn_valid("41a1")


# --- ACCOUNT ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "number",
    ["110-123-456789", "1002-123-456789", "123-45-678901", "3333-01-1234567"],
    ids=_CASE,
)
def test_ACCOUNT_숫자_하이픈_패턴(number):
    text = f"계좌 {number}"
    assert found(text, "ACCOUNT") == [(3, 3 + len(number))]


@pytest.mark.parametrize(
    "text",
    [
        "2026-01-02",  # 8자리
        "12-34",
        "1234567890",  # 하이픈 없음 (앵커 결합은 2단계)
        "1-2-3-4-5-6-7-8-9-10-11",
    ],
    ids=_CASE,
)
def test_ACCOUNT_오탐_방지(text):
    assert found(text, "ACCOUNT") == []


def test_ACCOUNT는_전화번호_주민번호_카드와_겹치면_제외():
    assert types("010-1234-5678") == ["PHONE"]
    assert types("900101-1234567") == ["RRN"]
    assert types("4111-1111-1111-1111") == ["CARD"]


# --- BIRTH_DATE -------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,date",
    [
        ("생년월일: 1990-01-02", "1990-01-02"),
        ("생년월일 1990.1.2", "1990.1.2"),
        ("생일 : 1990년 1월 2일", "1990년 1월 2일"),
        ("출생 19900102", "19900102"),
        ("생년월일 900102", "900102"),
        ("1990.01.02 출생", "1990.01.02"),
    ],
    ids=_CASE,
)
def test_BIRTH_DATE_앵커가_있으면_탐지(text, date):
    start = text.index(date)
    assert found(text, "BIRTH_DATE") == [(start, start + len(date))]


@pytest.mark.parametrize(
    "text",
    [
        "계약일: 2026-01-02",
        "작성일 2026.01.02",
        "발행일 20260102",
        "2026년 1월 2일에 계약을 체결한다",
        "결제일시 2026-01-02 12:34",
        "생년월일 미기재 2026-01-02",  # 앵커와 날짜 사이에 다른 글자
        "생년월일: 1990-13-45",  # 월·일 범위 오류
    ],
    ids=_CASE,
)
def test_BIRTH_DATE_일반_날짜는_탐지하지_않는다(text):
    assert found(text, "BIRTH_DATE") == []


# --- 공통 -------------------------------------------------------------------------
def test_빈_문자열과_일반_문장():
    assert detect_regex("") == []
    assert detect_regex("안녕하세요 오늘 회의는 3시입니다.") == []


def test_여러_유형이_섞인_문장은_시작_순서로_반환():
    text = "홍길동 900101-1234567 / 010-1234-5678 / test@example.com"
    spans = detect_regex(text)
    assert [s.type for s in spans] == ["RRN", "PHONE", "EMAIL"]
    assert [s.start for s in spans] == sorted(s.start for s in spans)
    assert all(isinstance(s, Span) and s.source == "REGEX" for s in spans)
    assert all(text[s.start : s.end] for s in spans)


def test_날짜로_시작하는_숫자_묶음은_계좌가_아니다():
    # OCR이 날짜와 시각 사이 공백을 빠뜨린 경우
    assert [s.type for s in detect_regex("결제일시:2025-03-0912:30:00")] == []
    assert [s.type for s in detect_regex("1999-12-31-1234")] == []
    # 날짜가 아닌 계좌 형태는 그대로 잡는다
    assert [s.type for s in detect_regex("입금 123-456-789012")] == ["ACCOUNT"]
    assert [s.type for s in detect_regex("2025-13-0912")] == ["ACCOUNT"]  # 13월은 날짜가 아님
