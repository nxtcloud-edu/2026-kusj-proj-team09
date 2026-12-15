"""가족관계증명서의 반복 열을 이용해 저해상도 OCR 누락과 셀 병합을 보정한다."""

import re
from statistics import median

from masking import TextLine
from pii_detector import TextBox, _geometry


def _split_merged_dates(boxes: list[TextBox], lines: list[TextLine]) -> list[TextBox]:
    """표 위치 추정에만 사용할 성명·생년월일 박스를 연도의 첫 글자에서 나눈다."""
    result = []
    for box, line in zip(boxes, lines, strict=True):
        year = re.search(r"(?<!\d)(?:19|20)\d{2}(?:년|\d{4})", box.text)
        if not year or not box.text[: year.start()].strip():
            result.append(box)
            continue
        i = year.start()
        char = line.chars[i]
        if not char:
            result.append(box)
            continue
        tl, tr, br, bl = box.polygon
        result.append(TextBox(box.text[:i], [tl, char[0], char[3], bl], box.offset))
        result.append(TextBox(box.text[i:], [char[0], tr, br, char[3]], box.offset + i))
    return result


def certificate_regions(
    boxes: list[TextBox],
    detections: list[dict],
    bounds: tuple[float, float],
    lines: list[TextLine] | None = None,
) -> list[dict]:
    if not any(re.fullmatch(r"가족관계.명서", "".join(b.text.split())) for b in boxes):
        return detections

    if lines is not None:
        boxes = _split_merged_dates(boxes, lines)
    # 분리된 셀로 열 경계를 추정한다. 제목, 연도, 번호 패턴이 함께 있어야 한다.
    dates, numbers, rows = [], [], []
    for b in boxes:
        value = "".join(b.text.split())
        year = re.search(r"(?:19|20)\d{2}(?:년|\d{4})", value)
        number = re.search(r"\d{5,6}-\d{5,7}$", value)
        _, y, h, left, right = _geometry(b.polygon)
        if year and year.start() == 0 and not number:
            dates.append(left)
        if number:
            rows.append((y, h, right))
            if number.start() == 0:
                numbers.append(left)
    if len(dates) < 2 or len(numbers) < 2:
        return detections

    date_x, rrn_x = median(dates), median(numbers)
    right = median(r for _, _, r in rows)
    height = median(h for _, h, _ in rows)
    if not (height > 0 and date_x < rrn_x < right):
        return detections
    rows = [
        (y, h)
        for y, h, r in rows
        if abs(r - right) < height and 0.5 * height <= h <= 1.5 * height
    ]
    if len(rows) < 2:
        return detections

    # 이름 인식이 괄호만 남거나 완전히 빠져도 같은 열의 다른 행을 기준으로 가린다.
    names = []
    for b in boxes:
        _, y, _, left, end = _geometry(b.polygon)
        if (
            abs(end - date_x) < height
            and left < date_x - height
            and any(abs(y - cy) < height / 2 for cy, _ in rows)
        ):
            names.append(left)
    if len(names) < 2:
        return detections
    name_x = min(names)
    width, limit = bounds

    def rect(x1, y1, x2, y2):
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(width, x2), min(limit, y2)
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]

    cells = []
    for y, h in rows:
        top, bottom = y - h * 0.55, y + h * 0.55
        for kind, start, end in (
            ("NAME", name_x, date_x),
            ("BIRTH_DATE", date_x, rrn_x),
            ("RRN", rrn_x, right),
        ):
            poly = rect(start - 0.1 * h, top, end + 0.1 * h, bottom)
            cell = {"type": kind, "source": "ANCHOR", "score": 0.85, "polygon": poly}
            if kind == "RRN":
                # 6자리와 구분자 다음부터. OCR이 한 자리 이상 빠진 경우를 위해 경계에 여유를 둔다.
                back = rrn_x + (right - rrn_x) * 0.45
                cell["parts"] = {"back": rect(back, top, poly[1][0], bottom)}
            cells.append(cell)

    # 등록기준지 라벨이 오인식돼도 본인 행 위의 주소 값은 독립된 셀이다.
    first_y = min(y for y, _ in rows)
    for b in boxes:
        _, y, h, left, end = _geometry(b.polygon)
        if (
            y < first_y
            and left < date_x
            and end >= rrn_x
            and re.search(r"[동리길로구].*\d", b.text)
        ):
            cells.append(
                {
                    "type": "ADDRESS",
                    "source": "ANCHOR",
                    "score": 0.85,
                    "polygon": rect(
                        left - h * 0.15, y - h * 0.6, end + h * 0.15, y + h * 0.6
                    ),
                }
            )

    def replaced(det):
        x, y, *_ = _geometry(det["polygon"])
        return any(
            p[0][0] <= x <= p[2][0] and p[0][1] <= y <= p[2][1]
            for p in (c["polygon"] for c in cells)
        )

    return [d for d in detections if not replaced(d)] + cells
