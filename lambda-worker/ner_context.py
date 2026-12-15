"""한 글자로 분할된 OCR 영역을 다시 판정한다. 원문과 좌표는 수정하지 않는다."""

import re
from dataclasses import dataclass, replace
from itertools import pairwise

from document_fields import _FIELD, _HEADERS
from pii_detector import SOURCE_NER, Span, _geometry, _is_anchor_only

_HANGUL = re.compile(r"[가-힣]{1,12}")
_MASKED = re.compile(r"[*○●〇×Xx]+[가-힣]?")
_PERSON = re.compile(r"(?:성명|이름|수취인|받는분|담당자|대표자|보내는분)\s*[:：]?\s*$")


@dataclass(frozen=True)
class _Part:
    text: str
    offset: int
    y: float
    height: float
    left: float
    right: float


def _neighbor(a, b):
    """인접한 두 박스의 수직 겹침, 글자 크기, 간격을 확인한다."""
    big, small = max(a.height, b.height), min(a.height, b.height)
    if small <= 0 or small < 0.7 * big:
        return False
    overlap = (big + small) / 2 - abs(a.y - b.y)
    return overlap >= 0.7 * small and -0.3 * small <= b.left - a.right <= 0.85 * big


def _runs(boxes):
    """원문에서 연속된 박스만 연결해 다른 열이나 중간 라벨을 건너뛰지 않는다."""
    run = []
    for box in boxes:
        word = box.text.strip()
        if (
            not _HANGUL.fullmatch(word)
            or _is_anchor_only(word)
            or _FIELD.fullmatch(word)
            or _HEADERS.fullmatch(word)
        ):
            if len(run) > 1:
                yield run
            run = []
            continue
        _, y, h, l, r = _geometry(box.polygon)
        part = _Part(word, box.offset + box.text.index(word), y, h, l, r)
        if run and (
            not _neighbor(run[-1], part) or min(len(run[-1].text), len(word)) > 1
        ):
            if len(run) > 1:
                yield run
            run = []
        run.append(part)
    if len(run) > 1:
        yield run


def _restored(run, detect, supported, anchored):
    joined = "".join(p.text for p in run)
    if (
        _is_anchor_only(joined)
        or _FIELD.fullmatch(joined)
        or _HEADERS.fullmatch(joined)
    ):
        return
    # 원문 줄바꿈과 여백은 그대로 두고 추론용 문자마다 원문 위치만 기록한다.
    offsets = [p.offset + i for p in run for i in range(len(p.text))]
    loose = {b.offset for a, b in pairwise(run) if b.left - a.right > 0.3 * a.height}
    # 명시된 이름 칸에서는 성씨 단독으로 해석하지 말고 라벨까지 함께 판정한다.
    prefix = "성명: " if offsets[0] in anchored else ""
    for s in detect(prefix + joined):
        if s.start < len(prefix):
            continue
        s = replace(s, start=s.start - len(prefix), end=s.end - len(prefix))
        if s.type not in ("NAME", "ADDRESS") or s.end - s.start < 2:
            continue
        start, end = offsets[s.start], offsets[s.end - 1] + 1
        if end - start == s.end - s.start:
            continue
        # 표에서 떨어진 두 글자만으로 이름을 새로 만들지 않는다.
        if (
            s.type == "NAME"
            and s.end - s.start == 2
            and start not in anchored
            and (
                (
                    s.confidence < 0.9
                    and not supported.intersection(offsets[s.start : s.end])
                )
                or offsets[s.end - 1] in loose
            )
        ):
            continue
        yield Span(start, end, s.type, SOURCE_NER, s.confidence)


def contextual_entities(text, boxes, candidates, detect, shipping, anchors):
    """한 글자의 독립 근거를 확인하고, 판정이 불확실한 보호 대상은 검토 점수로 남긴다."""
    anchored = {s.start for s in anchors if s.type == "NAME"}
    supported = {s.start for s in candidates if s.type == "NAME"}
    surnames = {
        text[s.start] for s in candidates if s.type == "NAME" and s.end - s.start >= 2
    }
    single_document = len(text.strip()) == 1
    for s in candidates:
        if s.type not in ("NAME", "ADDRESS"):
            continue
        if s.end - s.start != 1 or not _HANGUL.fullmatch(text[s.start : s.end]):
            yield s
            continue
        before = text[max(0, s.start - 24) : s.start].split("\n")[-1]
        after = text[s.end : s.end + 12].split("\n")[0]
        if s.type == "ADDRESS" and re.search(
            r"(?:주소|배송지|거주지)\s*[:：]\s*$", before
        ):
            yield replace(s, confidence=min(s.confidence, 0.8))
            continue
        if s.type == "NAME":
            hidden = _MASKED.match(after)
            if hidden:
                yield replace(s, end=s.end + hidden.end())
                continue
            if _PERSON.search(before) or re.match(r"\s*(?:씨|님)(?![가-힣])", after):
                yield replace(s, confidence=min(s.confidence, 0.8))
                continue
        # 송장에는 이미 수취인 성만 남겨 출력하는 양식이 있다.
        repeated = s.type == "NAME" and text[s.start] in surnames
        if (
            (shipping or repeated or single_document)
            and not before.strip()
            and not after.strip()
        ):
            yield replace(s, confidence=min(s.confidence, 0.8))
    for run in _runs(boxes):
        yield from _restored(run, detect, supported, anchored)
