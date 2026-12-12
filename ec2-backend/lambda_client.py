"""
lambda_client.py
- 이슈 #32(POST /jobs 업로드·탐지 API Mock Lambda) 구현 모듈
- docs/05-api.md 3.3절 계약에 맞춘 탐지 좌표와 메타데이터를 생성합니다.
- 추후 이슈 #36에서 실제 AWS Lambda(boto3 invoke) 연동으로 교체할 지점입니다.
"""

from collections import Counter
from typing import Any


def _scale_polygon(
    norm_polygon: list[list[float]],
    width: float,
    height: float,
) -> list[list[float]]:
    """0~1 비율 좌표를 현재 페이지(픽셀 또는 PDF 포인트) 좌표로 변환합니다."""
    return [
        [round(x * width, 1), round(y * height, 1)]
        for x, y in norm_polygon
    ]


def invoke_detect_worker(
    file_bytes: bytes,
    file_type: str,
    width: int,
    height: int,
    page_count: int = 1,
) -> dict[str, Any]:
    """
    Lambda DETECT 워커 호출(현재 Mock 구현).
    - 파일 바이트는 RAM에서만 참조하고 디스크에 저장하지 않습니다.
    - 반환값에는 원문 OCR 텍스트를 절대 포함하지 않고 좌표와 유형 정보만 담습니다.
    """
    _ = len(file_bytes)  # 메모리 입력 수신 확인(내용 저장·로깅 금지)

    if file_type == "PDF":
        effective_pages = max(1, min(page_count, 10))
        page_w, page_h = 595.0, 842.0
        pipeline_mode = "HYBRID_PDF" if effective_pages >= 2 else "ELECTRONIC_PDF"
        pages = [
            {
                "page": p,
                "mode": "ELECTRONIC" if p % 2 == 1 else "SCANNED",
                "width": page_w,
                "height": page_h,
            }
            for p in range(1, effective_pages + 1)
        ]

        detections: list[dict[str, Any]] = [
            {
                "id": "d1",
                "page": 1,
                "type": "RRN",
                "source": "REGEX",
                "score": 1.0,
                "polygon": [[102.4, 210.0], [240.5, 210.0], [240.5, 226.2], [102.4, 226.2]],
                "parts": {
                    "back": [[170.1, 210.0], [240.5, 210.0], [240.5, 226.2], [170.1, 226.2]],
                },
            },
            {
                "id": "d2",
                "page": 1,
                "type": "PHONE",
                "source": "REGEX",
                "score": 0.99,
                "polygon": [[102.4, 248.0], [218.0, 248.0], [218.0, 264.0], [102.4, 264.0]],
            },
            {
                "id": "d3",
                "page": 1,
                "type": "NAME",
                "source": "ANCHOR",
                "score": 0.97,
                "polygon": [[102.4, 174.0], [164.0, 174.0], [164.0, 190.0], [102.4, 190.0]],
            },
            {
                "id": "d4",
                "page": 1,
                "type": "ADDRESS",
                "source": "NER",
                "score": 0.94,
                "polygon": [[102.4, 286.0], [340.0, 286.0], [340.0, 302.0], [102.4, 302.0]],
            },
        ]

        target_page = 2 if effective_pages >= 2 else 1
        detections.extend(
            [
                {
                    "id": "d5",
                    "page": target_page,
                    "type": "EMAIL",
                    "source": "REGEX",
                    "score": 1.0,
                    "polygon": [[300.0, 500.0], [440.0, 500.0], [440.0, 515.0], [300.0, 515.0]],
                },
                {
                    "id": "d6",
                    "page": target_page,
                    "type": "FACE",
                    "source": "FACE",
                    "score": 0.98,
                    "polygon": [[72.0, 120.0], [162.0, 120.0], [162.0, 230.0], [72.0, 230.0]],
                },
                {
                    "id": "d7",
                    "page": target_page,
                    "type": "CODE",
                    "source": "CODE",
                    "score": 0.99,
                    "polygon": [[430.0, 680.0], [510.0, 680.0], [510.0, 760.0], [430.0, 760.0]],
                },
            ]
        )

        # 반자동 보정용 단어 단위 텍스트 박스 좌표 (텍스트 내용 미포함)
        text_boxes = [
            {"id": "t1", "page": 1, "polygon": [[80.0, 100.0], [160.0, 100.0], [160.0, 114.0], [80.0, 114.0]]},
            {"id": "t2", "page": 1, "polygon": [[172.0, 100.0], [260.0, 100.0], [260.0, 114.0], [172.0, 114.0]]},
            {"id": "t3", "page": target_page, "polygon": [[80.0, 340.0], [190.0, 340.0], [190.0, 354.0], [80.0, 354.0]]},
        ]
    else:
        img_w = float(max(width, 1))
        img_h = float(max(height, 1))
        pipeline_mode = "IMAGE"
        pages = [
            {
                "page": 1,
                "mode": "IMAGE",
                "width": img_w,
                "height": img_h,
            }
        ]

        detections = [
            {
                "id": "d1",
                "page": 1,
                "type": "RRN",
                "source": "REGEX",
                "score": 1.0,
                "polygon": _scale_polygon([[0.28, 0.34], [0.58, 0.34], [0.58, 0.38], [0.28, 0.38]], img_w, img_h),
                "parts": {
                    "back": _scale_polygon([[0.43, 0.34], [0.58, 0.34], [0.58, 0.38], [0.43, 0.38]], img_w, img_h),
                },
            },
            {
                "id": "d2",
                "page": 1,
                "type": "PHONE",
                "source": "REGEX",
                "score": 0.99,
                "polygon": _scale_polygon([[0.28, 0.42], [0.54, 0.42], [0.54, 0.46], [0.28, 0.46]], img_w, img_h),
            },
            {
                "id": "d3",
                "page": 1,
                "type": "NAME",
                "source": "ANCHOR",
                "score": 0.96,
                "polygon": _scale_polygon([[0.28, 0.27], [0.42, 0.27], [0.42, 0.31], [0.28, 0.31]], img_w, img_h),
            },
            {
                "id": "d4",
                "page": 1,
                "type": "ADDRESS",
                "source": "NER",
                "score": 0.93,
                "polygon": _scale_polygon([[0.28, 0.50], [0.74, 0.50], [0.74, 0.54], [0.28, 0.54]], img_w, img_h),
            },
            {
                "id": "d5",
                "page": 1,
                "type": "FACE",
                "source": "FACE",
                "score": 0.98,
                "polygon": _scale_polygon([[0.08, 0.24], [0.24, 0.24], [0.24, 0.48], [0.08, 0.48]], img_w, img_h),
            },
        ]

        text_boxes = [
            {
                "id": "t1",
                "page": 1,
                "polygon": _scale_polygon([[0.28, 0.18], [0.48, 0.18], [0.48, 0.22], [0.28, 0.22]], img_w, img_h),
            },
            {
                "id": "t2",
                "page": 1,
                "polygon": _scale_polygon([[0.28, 0.58], [0.55, 0.58], [0.55, 0.62], [0.28, 0.62]], img_w, img_h),
            },
        ]

    by_type = dict(Counter(item["type"] for item in detections))
    return {
        "pipeline_mode": pipeline_mode,
        "page_count": len(pages),
        "pages": pages,
        "summary": {
            "detected_count": len(detections),
            "by_type": by_type,
        },
        "detections": detections,
        "text_boxes": text_boxes,
    }