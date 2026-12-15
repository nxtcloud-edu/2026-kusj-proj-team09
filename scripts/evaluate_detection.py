"""#41 합성 데이터셋(`tests/dataset`)으로 유형별 정밀도·재현율을 잰다(#27).

- 각 파일을 Lambda 핸들러(`lambda_function.lambda_handler`)에 그대로 넣어 끝단 결과를 평가한다.
- 정답 라벨(`labels.json`)의 `bbox`와 같은 유형·같은 쪽의 탐지 다각형 외접 사각형을 비교한다.
  정답 상자 면적의 50% 이상을 덮거나 IoU 0.3 이상이면 맞춘 것으로 본다. 정답 하나에는 탐지 하나만 대응한다.
- `bbox`가 없는 라벨(`note`만 있음)은 같은 쪽·같은 유형의 탐지가 있으면 맞춘 것으로 보고 따로 표시한다.
- `bbox` 없이 `note`만 있는 쪽은 정답 목록이 불완전하므로 그 쪽의 남는 탐지는 오탐이 아니라 "미검증"으로 센다.
- 오류 파일(`12_*`)은 기대 오류 코드와 비교한다.
- 미탐 원인을 분류한다: `OCR_MISS`(정답 영역에 텍스트 박스 없음), `NER_THRESHOLD`(임계값을 0.5로 낮추면 잡힘),
  `RULE_MISS`(텍스트는 있으나 규칙·모델이 못 잡음), `DETECTOR_MISS`(얼굴·코드), `LABEL_PLACEHOLDER`(라벨 값이 자리표시자).

출력에는 파일명, 유형, 개수만 찍고 원문 텍스트는 찍지 않는다(데이터는 모두 가상이지만 같은 규칙을 지킨다).

사용법: python scripts/evaluate_detection.py [--json out.json]
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "tests" / "dataset"
sys.path.insert(0, str(ROOT / "lambda-worker"))
os.environ.setdefault("MODEL_DIR", str(ROOT / "lambda-worker" / "models"))

import lambda_function

COVER_RATIO = 0.5
IOU_MIN = 0.3
TEXT_TYPES = {"ORGANIZATION", "OCCUPATION", "MEMBER_ID", "MONEY", "AGE", "BODY_INFO",
              "SCHEDULE", "TRACKING", "LICENSE", "RRN", "PHONE", "EMAIL", "CARD", "ACCOUNT", "BIRTH_DATE", "NAME", "ADDRESS"}
EXPECTED_ERRORS = {
    "12_corrupted.png": "CORRUPTED_FILE",
    "12_encrypted.pdf": "ENCRYPTED_PDF",
    "12_over_11pages.pdf": "TOO_MANY_PAGES",
    "12_fake_extension.jpg": "CORRUPTED_FILE",  # EC2가 먼저 415로 거르지만, 워커에 와도 손상으로 응답해야 한다
}
# 라벨 이름에 들어간 자리표시자. 실제 값이 그려지지 않아 측정할 수 없다(generate_dataset.py의 RRN).
PLACEHOLDER_TYPES = {"07_id_card_mockup.png": {"RRN"}}


def bbox_of(polygon) -> tuple[float, float, float, float]:
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return min(xs), min(ys), max(xs), max(ys)


def overlap(gt, pred) -> tuple[float, float]:
    """(정답 면적 대비 겹친 비율, IoU)."""
    ix = max(0.0, min(gt[2], pred[2]) - max(gt[0], pred[0]))
    iy = max(0.0, min(gt[3], pred[3]) - max(gt[1], pred[1]))
    inter = ix * iy
    ga = max(1e-6, (gt[2] - gt[0]) * (gt[3] - gt[1]))
    pa = max(1e-6, (pred[2] - pred[0]) * (pred[3] - pred[1]))
    return inter / ga, inter / (ga + pa - inter)


def invoke(path: Path, file_type: str) -> dict:
    event = {
        "action": "DETECT",
        "job_id": "00000000-0000-0000-0000-000000000000",
        "file_type": file_type,
        "file_base64": base64.b64encode(path.read_bytes()).decode(),
    }
    return lambda_function.lambda_handler(event, None)


def ner_would_catch(path: Path, gt_box, page: int) -> bool:
    """정답 영역의 글자를 낮은 임계값(0.5) NER로 잡을 수 있는지(미탐 원인 분류용)."""
    import cv2
    import numpy as np
    from image_detector import lines_from_ocr
    from masking import document_from_lines
    from ner_detector import detect_ner
    from ocr_chars import run_ocr

    if path.suffix.lower() == ".pdf":
        return False
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    lines = lines_from_ocr(run_ocr(image))
    text, _ = document_from_lines(lines)
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line.text) + 1
    for span in detect_ner(text, threshold=0.5):
        for line, off in zip(lines, offsets):
            polys = [c for c in line.chars[max(span.start - off, 0) : max(span.end - off, 0)] if c]
            if polys and overlap(gt_box, bbox_of([p for poly in polys for p in poly]))[0] >= COVER_RATIO:
                return True
    return False


def evaluate() -> dict:
    labels = json.loads((DATASET / "labels.json").read_text(encoding="utf-8"))
    tp: dict[str, int] = defaultdict(int)
    fp: dict[str, int] = defaultdict(int)
    fn: dict[str, int] = defaultdict(int)
    note_only: dict[str, int] = defaultdict(int)
    unverified: dict[str, int] = defaultdict(int)
    misses: list[dict] = []
    false_pos: list[dict] = []
    errors: list[dict] = []
    skipped: list[str] = []

    for name, meta in labels.items():
        path = DATASET / "files" / name
        if not path.exists():
            skipped.append(name)
            continue
        resp = invoke(path, meta["file_type"])
        if not resp.get("ok"):
            errors.append({"file": name, "error_code": resp.get("error_code")})
            continue
        preds = [
            {"type": d["type"], "page": d["page"], "box": bbox_of(d["polygon"]), "used": False}
            for d in resp["detections"]
        ]
        text_boxes = [(b["page"], bbox_of(b["polygon"])) for b in resp["text_boxes"]]
        for ann in meta["annotations"]:
            type_, page = ann["type"], ann.get("page", 1)
            if type_ in PLACEHOLDER_TYPES.get(name, set()):
                misses.append({"file": name, "type": type_, "cause": "LABEL_PLACEHOLDER"})
                continue
            if "bbox" not in ann:
                hit = next((p for p in preds if not p["used"] and p["type"] == type_ and p["page"] == page), None)
                if hit:
                    hit["used"] = True
                    tp[type_] += 1
                    note_only[type_] += 1
                else:
                    fn[type_] += 1
                    misses.append({"file": name, "type": type_, "cause": "NO_BBOX_LABEL"})
                continue
            gt = tuple(float(v) for v in ann["bbox"])
            best, best_score = None, 0.0
            for p in preds:
                if p["used"] or p["type"] != type_ or p["page"] != page:
                    continue
                cover, iou = overlap(gt, p["box"])
                if (cover >= COVER_RATIO or iou >= IOU_MIN) and cover + iou > best_score:
                    best, best_score = p, cover + iou
            if best:
                best["used"] = True
                tp[type_] += 1
                continue
            fn[type_] += 1
            if type_ in TEXT_TYPES:
                has_text = any(pg == page and overlap(gt, b)[0] >= 0.3 for pg, b in text_boxes)
                if not has_text:
                    cause = "OCR_MISS"
                elif type_ in {"NAME", "ADDRESS"} and ner_would_catch(path, gt, page):
                    cause = "NER_THRESHOLD"
                else:
                    cause = "RULE_MISS"
            else:
                cause = "DETECTOR_MISS"
            misses.append({"file": name, "type": type_, "cause": cause})
        # bbox 없이 note만 있는 쪽은 정답 목록이 불완전하다(예: "01_shipping_label.png와 동일 내용").
        # 그 쪽의 남은 탐지는 오탐으로 세지 않고 미검증으로 따로 센다.
        partial_pages = {a.get("page", 1) for a in meta["annotations"] if "bbox" not in a}
        for p in preds:
            if p["used"]:
                continue
            if p["page"] in partial_pages:
                unverified[p["type"]] += 1
                continue
            fp[p["type"]] += 1
            false_pos.append({"file": name, "type": p["type"], "page": p["page"]})

    for name in EXPECTED_ERRORS:
        path = DATASET / "files" / name
        if not path.exists():
            continue
        if not any(e["file"] == name for e in errors):
            ftype = "PDF" if name.endswith(".pdf") else "IMAGE"
            resp = invoke(path, ftype)
            errors.append({"file": name, "error_code": resp.get("error_code") if not resp.get("ok") else None})
    for e in errors:
        e["expected"] = EXPECTED_ERRORS.get(e["file"])
        e["match"] = e["expected"] == e["error_code"]

    types = sorted(set(tp) | set(fp) | set(fn) | set(unverified))
    table = []
    for t in types:
        p = tp[t] / (tp[t] + fp[t]) if tp[t] + fp[t] else None
        r = tp[t] / (tp[t] + fn[t]) if tp[t] + fn[t] else None
        table.append({"type": t, "tp": tp[t], "fp": fp[t], "fn": fn[t], "precision": p, "recall": r,
                      "note_only_tp": note_only[t], "unverified": unverified[t]})
    total_tp, total_fp, total_fn = sum(tp.values()), sum(fp.values()), sum(fn.values())
    result = {
        "per_type": table,
        "micro": {
            "tp": total_tp, "fp": total_fp, "fn": total_fn,
            "precision": total_tp / (total_tp + total_fp) if total_tp + total_fp else None,
            "recall": total_tp / (total_tp + total_fn) if total_tp + total_fn else None,
        },
        "misses": misses,
        "false_positives": false_pos,
        "errors": errors,
        "skipped_missing_files": skipped,
    }
    return result


def unverified_total(res: dict) -> list[int]:
    return [row["unverified"] for row in res["per_type"]]


def fmt(v) -> str:
    return "-" if v is None else f"{v:.2f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    import logging

    logging.disable(logging.WARNING)
    res = evaluate()
    print("| 유형 | TP | FP | FN | 정밀도 | 재현율 | 미검증 |")
    print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in res["per_type"]:
        print(
            f"| {row['type']} | {row['tp']} | {row['fp']} | {row['fn']} | {fmt(row['precision'])} "
            f"| {fmt(row['recall'])} | {row['unverified']} |"
        )
    m = res["micro"]
    print(f"| 전체(micro) | {m['tp']} | {m['fp']} | {m['fn']} | {fmt(m['precision'])} | {fmt(m['recall'])} | {sum(unverified_total(res))} |")
    print()
    print("미탐:", ", ".join(f"{x['file']}:{x['type']}({x['cause']})" for x in res["misses"]) or "없음")
    print("오탐:", ", ".join(f"{x['file']}:p{x['page']}:{x['type']}" for x in res["false_positives"]) or "없음")
    print("오류 파일:", ", ".join(f"{e['file']}={e['error_code']}({'일치' if e['match'] else '불일치'})" for e in res["errors"]))
    if res["skipped_missing_files"]:
        print("파일 없음(건너뜀):", ", ".join(res["skipped_missing_files"]))
    if args.json:
        args.json.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
