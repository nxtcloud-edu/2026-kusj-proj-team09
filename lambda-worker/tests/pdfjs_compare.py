"""pdf_coords(pypdfium2) 글자 좌표와 PDF.js 텍스트 항목 위치(viewport.transform 적용)를 비교한다.

PDF.js는 `getTextContent()` 항목의 transform과 `page.getViewport({scale: 1})`의 transform으로
화면 좌표 시작점·끝점을 계산한다(`pdfjs_check/dump.mjs`). 실제 캔버스 렌더링 픽셀 비교가 아니라
PDF.js가 화면에 글자를 놓는 좌표 계산을 그대로 쓰는 방식이다.

비교 지표(pt)
- start: pdf_coords 항목 첫 글자 baseline origin 과 PDF.js 시작점의 거리
- end: 항목 마지막 글자의 진행 방향 끝 위치와 PDF.js 끝점의 거리
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pypdfium2 as pdfium
from pdf_coords import extract_page_chars, page_size

CHECK_DIR = Path(__file__).resolve().parent / "pdfjs_check"


def pdfjs_ready() -> bool:
    return shutil.which("node") is not None and (CHECK_DIR / "node_modules" / "pdfjs-dist").exists()


def dump_pdfjs(pdf_path: Path) -> list[dict]:
    out = subprocess.run(
        ["node", "dump.mjs", str(pdf_path)],
        cwd=CHECK_DIR,
        capture_output=True,
        check=True,
        timeout=120,
    )
    return json.loads(out.stdout.decode("utf-8"))


def compare(pdf_bytes: bytes, pdf_path: Path) -> list[dict]:
    """페이지별 비교 결과. 항목마다 start/end 오차(pt)를 담는다. 텍스트 내용은 담지 않는다."""
    pdf_path.write_bytes(pdf_bytes)
    js_pages = dump_pdfjs(pdf_path)
    results = []
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        assert len(doc) == len(js_pages)
        for index, js in enumerate(js_pages):
            page = doc[index]
            chars = extract_page_chars(page)
            width, height = page_size(page)
            rotation = page.get_rotation()
            page.close()
            flat = "".join(c.char for c in chars)
            size_err = max(abs(width - js["width"]), abs(height - js["height"]))
            errs, cursor, unmatched = [], 0, 0
            for item in js["items"]:
                text = item["str"]
                pos = flat.find(text, cursor)
                if pos < 0:
                    unmatched += 1
                    continue
                cursor = pos + len(text)
                first, last = chars[pos], chars[pos + len(text) - 1]
                # 진행 방향: PDF.js 시작점 -> 끝점
                dx, dy = item["end"][0] - item["start"][0], item["end"][1] - item["start"][1]
                norm = math.hypot(dx, dy) or 1.0
                ux, uy = dx / norm, dy / norm
                proj = max(p[0] * ux + p[1] * uy for p in last.polygon)
                adv = proj - (last.origin[0] * ux + last.origin[1] * uy)
                end_xy = (last.origin[0] + adv * ux, last.origin[1] + adv * uy)
                start_err = math.dist(first.origin, item["start"])
                end_err = math.dist(end_xy, item["end"])
                errs.append((start_err, end_err))
            results.append(
                {
                    "page": index + 1,
                    "rotation": rotation,
                    "size_err": size_err,
                    "items": len(errs),
                    "unmatched": unmatched,
                    "max_start": max((e[0] for e in errs), default=0.0),
                    "max_end": max((e[1] for e in errs), default=0.0),
                }
            )
    finally:
        doc.close()
    return results
