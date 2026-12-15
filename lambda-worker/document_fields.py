"""문서 추천 및 선택형 마스킹. 문서 밖으로 원문이나 필드 값을 내보내지 않는다."""

import re

from address_detector import address_value
from pii_detector import SOURCE_ANCHOR, SOURCE_REGEX, Span, _geometry, _overlaps

# 위에서부터 제목을 우선하고, 제목이 없으면 서로 다른 단서 두 개를 요구한다.
_PROFILES = {
    "FAMILY": ("가족관계.명서", ("등록기준지", "가족사항", "본인")),
    "ID": ("운전면허증|주민등록증|외국인등록증", ("적성검사", "경찰청장", "면허번호")),
    "RESUME": (
        "이력서|자기소개서|경력증명서|재직증명서",
        ("근무기관", "근무기간", "경력사항", "지원동기"),
    ),
    "SCHOOL": (
        "학생증|성적증명서|재학증명서|학교생활기록부|수험표",
        ("학번", "학과", "학년", "학점"),
    ),
    "FINANCE": (
        "(?:급여|임금)명세서|근로계약서|거래내역서",
        ("기본급", "실수령액", "공제액", "지급총액", "계좌번호", "잔액"),
    ),
    "LEASE": (
        "임대차(?:표준)?계약서|부동산매매계약서",
        ("임대인", "임차인", "보증금", "월세"),
    ),
    "MEDICAL": (
        "진단서|진료확인서|처방전|진료비계산서",
        ("진료과", "병명", "환자등록번호", "진료일", "진단명"),
    ),
    "TRAVEL": (
        "탑승권|전자항공권|예약확인서|승차권",
        ("예약번호", "출발시간", "좌석번호", "도착시간", "항공편"),
    ),
    "SHIPPING": (
        "택배송장|운송장|배송송장",
        ("택배", "송장번호", "운송장번호", "받는분", "보내는분", "인수자", "배송지"),
    ),
}


def recommend(text):
    compact = re.sub(r"\s+", "", text)
    for key, (title, _) in _PROFILES.items():
        if re.search(title, compact[:200]):
            return key
    scores = [
        (sum(word in compact for word in words), key)
        for key, (_, words) in _PROFILES.items()
    ]
    best, second = sorted(scores, reverse=True)[:2]
    return best[1] if best[0] >= 2 and best[0] > second[0] else None


_LABELS = {
    "ORGANIZATION": r"회사명|근무기관|직장명|소속기관|소속(?=\s*(?:[:：]|$))|학교명|출신학교|의료기관명|병원명",
    "OCCUPATION": "직위|직급|직업|직책|소속부서|부서명|학과",
    "MEMBER_ID": "학번|사번|사원번호|직원번호|회원번호|수험번호",
    "MONEY": "기본급|실수령액|월급|연봉|지급총액|공제액|급여액|상여금|잔액|보증금|월세|계약금|차임|거래금액",
    "SCHEDULE": "입사일|퇴사일|근무기간|계약기간|계약일|진료일|진료일시|예약일시|출발시간|도착시간|지급일|예약시간",
    "AGE": "나이|연령",
    "BODY_INFO": "신장|체중|몸무게|키",
}
_FIELD = re.compile(
    r"(?<![가-힣])(?:"
    + "|".join(f"(?P<{k}>{v})" for k, v in _LABELS.items())
    + r")(?![가-힣])"
)
_AMOUNT = r"(?:[₩￦]\s*)?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[억만천]\s*\d*)*\s*원"
_DAY = r"(?:19|20)\d{2}\s*(?:[./-]|년)\s*\d{1,2}\s*(?:[./-]|월)\s*\d{1,2}(?:\s*일)?"
_CLOCK = r"(?:(?:오전|오후)\s*)?(?:[01]?\d|2[0-3])(?::[0-5]\d|시(?:\s*\d{1,2}분)?)"
_UNITS = {
    "AGE": r"(?<!\d)(?:만\s*)?[1-9]\d{0,2}\s*(?:세|살)(?![가-힣])",
    "BODY_INFO": r"(?<![\d.])\d{1,3}(?:\.\d+)?\s*(?:kg|cm|㎏|㎝)(?![A-Za-z])",
    "MONEY": r"(?<![\d,])" + _AMOUNT,
    "SCHEDULE": rf"(?:{_DAY}(?:\s*{_CLOCK})?|(?<!\d){_CLOCK})(?!\d)",
}
_PATTERNS = {k: re.compile(v, re.IGNORECASE) for k, v in _UNITS.items()}
_VALUES = {
    "MEMBER_ID": re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,29}[A-Za-z0-9]"),
    "MONEY": re.compile(
        r"(?:금\s*)?(?:"
        + _AMOUNT
        + r"|[₩￦]?\s*\d+(?:,\d{3})*|[일이삼사오육칠팔구십백천만억]+원정?)"
    ),
    "SCHEDULE": re.compile(
        rf"{_UNITS['SCHEDULE']}(?:\s*[~∼–-]\s*{_UNITS['SCHEDULE']})?"
    ),
    "AGE": re.compile(r"(?:만\s*)?\d{1,3}\s*[세살]?"),
    "BODY_INFO": re.compile(r"\d{1,3}(?:\.\d+)?(?:\s*(?:kg|cm|㎏|㎝))?", re.IGNORECASE),
    "ORGANIZATION": re.compile(r"[가-힣A-Za-z㈜(][가-힣A-Za-z0-9·&().㈜ ]{1,49}"),
    "OCCUPATION": re.compile(r"[가-힣A-Za-z][가-힣A-Za-z0-9· ]{0,25}"),
}
_ROLES = re.compile(
    r".*(?:사원|대리|과장|차장|부장|팀장|임원|대표|이사|연구원|교수|교사|학생|개발자|엔지니어|의사|간호사|변호사|공무원|회사원|자영업자|무직)"
)
_HEADERS = re.compile(
    r"성명|이름|주민등록번호|전화번호|연락처|생년월일|주소|구분|비고|발급일|서명|담당업무"
)


def _valid(kind, value):
    return (
        _VALUES[kind].fullmatch(value)
        and not _FIELD.fullmatch(value)
        and not _HEADERS.fullmatch(value)
        and (kind != "MEMBER_ID" or any(c.isdigit() for c in value))
    )


def _fields(boxes):
    """한 줄의 여러 라벨과 분리된 오른쪽 값, 표 머리글 바로 아래의 값들을 연결."""
    for b in boxes:
        labels = list(_FIELD.finditer(b.text))
        for i, label in enumerate(labels):
            kind = label.lastgroup
            end = labels[i + 1].start() if i + 1 < len(labels) else len(b.text)
            raw = b.text[label.end() : end]
            value = raw.strip(" :：\t|")
            if value:
                if _valid(kind, value):
                    start = b.offset + label.end() + raw.index(value)
                    yield Span(start, start + len(value), kind, SOURCE_ANCHOR, 0.93)
                continue
            if len(labels) > 1 or b.text[: label.start()].strip():
                continue
            x, y, h, left, right = _geometry(b.polygon)
            if h <= 0:
                continue
            across, below = [], []
            for other in boxes:
                if other is b or not other.text.strip():
                    continue
                cx, cy, _, l, r = _geometry(other.polygon)
                if abs(cy - y) < 0.55 * h and -0.2 * h <= l - right < 8 * h:
                    across.append((l, other))
                elif (
                    0.7 * h < cy - y < 12 * h
                    and (abs(l - left) < h or abs(x - cx) < h)
                    and l - h <= x <= r + h
                ):
                    below.append((cy, other))
            # 오른쪽에 다른 제목이 있으면 건너뛰어 다른 열을 값으로 쓰지 않는다.
            prev = y
            for pos, other in sorted(across, key=lambda a: a[0])[:1] + sorted(
                below, key=lambda a: a[0]
            ):
                row = abs(_geometry(other.polygon)[1] - y) < 0.55 * h
                value = other.text.strip()
                if not row and pos - prev > 3 * h:
                    break
                if not _valid(kind, value):
                    if row:
                        continue
                    break
                start = other.offset + other.text.index(value)
                yield Span(
                    start, start + len(value), kind, SOURCE_ANCHOR, 0.9 if row else 0.79
                )
                if row:
                    break
                prev = pos


def _form_amounts(boxes):
    """PDF 양식에서 기존 인쇄 문구 위에 별도 텍스트로 입력한 금액."""
    values = [b for b in boxes if re.fullmatch(r"\s*\d{1,3}(?:,\d{3})+\s*", b.text)]
    if not values:
        return
    for label in boxes:
        compact = "".join(label.text.split())
        if "원정" not in compact or not re.search(
            "보증금|계약금|월세|잔금|중도금|차임", compact
        ):
            continue
        _, y, h, left, right = _geometry(label.polygon)
        for value in values:
            x, cy, _, _, _ = _geometry(value.polygon)
            if left < x < right and abs(cy - y) <= h / 2:
                yield Span(
                    value.offset,
                    value.offset + len(value.text),
                    "MONEY",
                    SOURCE_ANCHOR,
                    0.8,
                )


def _whole_word(text, s):
    """NER가 단어 일부만 잡았을 때(예: 한국정보보호학회 중 보호학회) 공백 경계까지 넓힌다."""
    stop = " \t\n:：|"
    start, end = s.start, s.end
    while start > 0 and text[start - 1] not in stop:
        start -= 1
    while end < len(text) and text[end] not in stop:
        end += 1
    return Span(start, end, s.type, s.source, s.confidence)


def extended_fields(text, boxes, entities):
    fields = [*_fields(boxes), *_form_amounts(boxes)]
    flat = text.replace("\n", "|")
    for kind, pattern in _PATTERNS.items():
        for m in pattern.finditer(flat):
            if kind == "BODY_INFO" and not re.search(
                r"신장|체중|몸무게|키", text[max(0, m.start() - 12) : m.start()]
            ):
                continue
            fields.append(Span(m.start(), m.end(), kind, SOURCE_REGEX, 0.9))
    for s in entities:
        word = text[s.start : s.end]
        if (
            s.type == "ORGANIZATION"
            and len(word) > 1
            and not _HEADERS.fullmatch(word)
            or s.type == "OCCUPATION"
            and _ROLES.fullmatch(word)
        ):
            fields.append(_whole_word(text, s) if s.type == "ORGANIZATION" else s)
        elif s.type == "DT" and re.fullmatch(r"(?:19|20)\d\d년(?:\s*\d{1,2}월)?", word):
            if re.search(
                "입사|근무|졸업|계약|예약|출발", text[max(0, s.start - 12) : s.end + 12]
            ):
                fields.append(Span(s.start, s.end, "SCHEDULE", s.source, s.confidence))
        elif s.type == "QT" and re.fullmatch(
            r"\d{1,2}학년\s*\d{1,2}반\s*\d{1,2}번", word
        ):
            fields.append(Span(s.start, s.end, "MEMBER_ID", s.source, s.confidence))
        elif s.type in ("QT", "DT", "TI"):
            # 수량·날짜 토큰은 쉼표나 연도에서 자주 끊긴다. 검증된 전체 값으로 확장한다.
            for i, f in enumerate(fields):
                if (
                    f.source == SOURCE_REGEX
                    and f.type in _UNITS
                    and (s.type == "QT") == (f.type != "SCHEDULE")
                    and _overlaps(s, f)
                ):
                    fields[i] = Span(
                        f.start, f.end, f.type, "NER", min(s.confidence, f.confidence)
                    )
    return fields


_DASHES = str.maketrans("–—−‐‑－", "------")
_SHIP_PHONE = re.compile(r"(?<!\d)0\d{1,2}-\d{3,4}-\d{4}(?!\d)")
_ROAD = re.compile(r"[가-힣0-9]+(?:로|길|동)\s*\d+(?:-\d+)?")
_TRACKING = re.compile(r"(?<!\d)(?:\d{4}-\d{4}-\d{4}|\d{12})(?!\d)")


# 송장에서 독립된 한 줄로 인쇄된 분류번호만 허용한다. 상품명 안의 품번은 제외한다.
_ROUTE = re.compile(r"(?:\d[A-Z]\d{2}-\d[a-zA-Z]|[A-Z]-\d{2})")


def shipping_spans(boxes):
    spans = []
    for box in boxes:
        value = box.text.translate(_DASHES)
        if _ROUTE.fullmatch(value.strip()):
            spans.append(
                Span(
                    box.offset, box.offset + len(value), "TRACKING", SOURCE_ANCHOR, 0.81
                )
            )
        for pattern, kind in ((_SHIP_PHONE, "PHONE"), (_TRACKING, "TRACKING")):
            for m in pattern.finditer(value):
                spans.append(
                    Span(
                        box.offset + m.start(),
                        box.offset + m.end(),
                        kind,
                        SOURCE_ANCHOR,
                        0.86,
                    )
                )
        name = re.match(r"[가-힣*○]{2,5}(?=\s*/\s*0\d{1,2}-)", value)
        if name:
            spans.append(
                Span(box.offset, box.offset + name.end(), "NAME", SOURCE_ANCHOR, 0.82)
            )
    return spans


def shipping_regions(boxes, detections):
    """송장 복사본에서 흩어진 주소와 연락처를 OCR 줄 단위로 보정한다."""
    result = []
    phones = []
    for box in boxes:
        value = box.text.translate(_DASHES).strip()
        if _SHIP_PHONE.search(value):
            phones.append(box)
        if (
            address_value(value) == value
            and _ROAD.search(value)
            and re.search(r"구|시|군|읍|면|리|\(", value)
        ):
            result.append((box, "ADDRESS"))
        elif _TRACKING.fullmatch(value) or re.fullmatch(
            r"(?:운[송승]장번호|\d{1,2}년)\s*\d{4}-\d{4}-\d{4}", value
        ):
            result.append((box, "TRACKING"))
    for phone in phones:
        _, y, h, x, _ = _geometry(phone.polygon)
        for b in boxes:
            _, cy, _, l, _ = _geometry(b.polygon)
            if abs(l - x) > h:
                continue
            value = b.text.strip()
            if 0.5 * h < y - cy < 1.65 * h and re.fullmatch(r"[가-힣*○]{2,5}", value):
                result.append((b, "NAME"))
            if 1.25 * h < cy - y < 3.1 * h and re.search(
                r"\d+\s*[층호]|빌딩|아파트|타워", value
            ):
                result.append((b, "ADDRESS"))
            if 1.6 * h < y - cy < 3 * h and re.search(r"[가-힣]+\d+\s+\d+-\d+", value):
                result.append((b, "ADDRESS"))
    # 한 줄에 이름/전화/추가 번호가 같이 있으면 문자열 위치에 맞춰 부분 가림한다.
    for phone in phones:
        value = phone.text.translate(_DASHES)
        if re.fullmatch(r"[\d /-]+", value) and not _TRACKING.search(value):
            result.append((phone, "PHONE"))
    kept = list(detections)
    seen = set()
    for box, kind in result:
        if box.offset in seen:
            continue
        seen.add(box.offset)
        _, y, h, left, right = _geometry(box.polygon)

        def redundant(d, kind=kind, left=left, right=right, y=y, h=h):
            cx, cy, *_ = _geometry(d["polygon"])
            return (
                d["type"] in {kind, "ACCOUNT", "ORGANIZATION", "NAME", "ADDRESS"}
                and left <= cx <= right
                and abs(cy - y) < h * 0.45
            )

        kept = [d for d in kept if not redundant(d)]
        kept.append(
            {"type": kind, "polygon": box.polygon, "source": "ANCHOR", "score": 0.82}
        )
    return kept
