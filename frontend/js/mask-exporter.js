/**
 * mask-exporter.js
 * - 이슈 #47(이미지 합성과 다운로드) 및 #54(PDF 합성과 다운로드 - 페이지 이미지화) 구현 모듈
 * - 02. 개인정보 보호 설계 4장 & 08. 프론트엔드 UX 8장 기준을 준수합니다.
 * - 미리보기 Canvas를 그대로 저장하지 않고 원본 해상도 이미지 또는 200 DPI 렌더링 새 PDF를 생성합니다.
 */

import { getEffectivePolygon, getPageDetections, getPageEdits, isDetectionActive } from "./mask-controller.js";
import { resolveMaskColor } from "./state.js";

const PDF_DEFAULT_DPI = 200;
const PDF_FALLBACK_DPI = 150;
const PDF_PT_PER_INCH = 72;
const JPEG_EXPORT_QUALITY = 0.92;

function canvasToBlobPromise(canvas, mimeType, quality) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (!blob) {
          reject(new Error("마스킹 결과물 인코딩에 실패했습니다."));
          return;
        }
        resolve(blob);
      },
      mimeType,
      quality
    );
  });
}

function disposeCanvas(canvas) {
  if (!canvas) return;
  canvas.width = 0;
  canvas.height = 0;
}

/**
 * job_id 앞 8자리와 확장자로 안전한 다운로드 파일명을 생성합니다 (#47, #54).
 * 파일명: masked_{job_id 앞 8자리}.{ext}
 */
export function buildMaskedFilename(job, ext) {
  const rawId = String(job?.job_id || "result").replace(/[^a-zA-Z0-9]/g, "");
  const prefix8 = (rawId.slice(0, 8) || "result").toLowerCase();
  const cleanExt = String(ext || "png").toLowerCase();
  return `masked_${prefix8}.${cleanExt}`;
}

/**
 * Blob을 브라우저에서 다운로드하고 즉시 Object URL을 해제합니다 (#47, #54).
 */
export function triggerBlobDownload(blob, filename) {
  const objectUrl = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  } finally {
    setTimeout(() => {
      URL.revokeObjectURL(objectUrl);
    }, 1000);
  }
}

/**
 * 켜진 탐지 영역과 보정 영역을 선택된 불투명도 100% 단색으로 완전히 덮어씁니다.
 * - 이미지: 탐지 영역은 사본->원본 배율(detScale), 보정 영역은 원본 1:1 배율(editScale=1)
 * - PDF: 탐지·보정 모두 pt 기준이므로 동일한 렌더링 배율(scale) 사용
 */
function paintSolidMasks(
  ctx,
  state,
  pageNumber,
  detScaleX,
  detScaleY,
  editScaleX = detScaleX,
  editScaleY = detScaleY
) {
  const fillColor = resolveMaskColor(state?.maskColor);

  ctx.save();
  ctx.globalCompositeOperation = "source-over";
  ctx.globalAlpha = 1;
  ctx.fillStyle = fillColor;
  ctx.strokeStyle = fillColor;

  // 1. 자동 탐지 결과 중 현재 활성화된 영역만 불투명 단색 채우기
  const detections = getPageDetections(state.job, pageNumber);
  detections.forEach((det) => {
    if (!isDetectionActive(det, state)) return;
    const polygon = getEffectivePolygon(det, state.rrnMode);
    if (!Array.isArray(polygon) || polygon.length < 3) return;

    ctx.beginPath();
    ctx.moveTo(polygon[0][0] * detScaleX, polygon[0][1] * detScaleY);
    for (let i = 1; i < polygon.length; i++) {
      ctx.lineTo(polygon[i][0] * detScaleX, polygon[i][1] * detScaleY);
    }
    ctx.closePath();
    ctx.fill();
  });

  // 2. 사용자 수동/반자동 보정 영역(edits)도 불투명 단색으로 덮어쓰기
  const pageEdits = getPageEdits(state.edits, pageNumber);
  pageEdits.forEach((edit) => {
    if (edit.kind === "POLYGON" && Array.isArray(edit.polygon) && edit.polygon.length >= 3) {
      ctx.beginPath();
      ctx.moveTo(edit.polygon[0][0] * editScaleX, edit.polygon[0][1] * editScaleY);
      for (let i = 1; i < edit.polygon.length; i++) {
        ctx.lineTo(edit.polygon[i][0] * editScaleX, edit.polygon[i][1] * editScaleY);
      }
      ctx.closePath();
      ctx.fill();
    } else if (edit.kind === "RECT" && edit.rect) {
      const { x, y, w, h } = edit.rect;
      ctx.fillRect(x * editScaleX, y * editScaleY, w * editScaleX, h * editScaleY);
    } else if (edit.kind === "STROKE" && Array.isArray(edit.points) && edit.points.length > 0) {
      ctx.beginPath();
      ctx.moveTo(edit.points[0][0] * editScaleX, edit.points[0][1] * editScaleY);
      for (let i = 1; i < edit.points.length; i++) {
        ctx.lineTo(edit.points[i][0] * editScaleX, edit.points[i][1] * editScaleY);
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.lineWidth = (edit.radius || 8) * 2 * editScaleX;
      ctx.stroke();
    }
  });

  ctx.restore();
}

/**
 * #47: 원본 해상도로 이미지를 합성하고 원본과 같은 형식(PNG 또는 JPEG 0.92)의 Blob을 생성합니다.
 */
export async function exportMaskedImageBlob(state) {
  const bitmap = state.originalBitmap;
  if (!bitmap) {
    throw new Error("합성할 원본 이미지가 메모리에 없습니다.");
  }

  const origW = bitmap.width;
  const origH = bitmap.height;

  // 서버가 반환한 사본 크기(pages[0].width/height) -> 원본 픽셀 배율 계산
  const pageInfo = state.job?.pages?.[0];
  const copyW = pageInfo?.width || state.analysis?.analysisWidth || origW;
  const copyH = pageInfo?.height || state.analysis?.analysisHeight || origH;
  const copyToOrigX = origW / copyW;
  const copyToOrigY = origH / copyH;

  const isJpeg =
    state.originalFile?.type === "image/jpeg" ||
    /\.jpe?g$/i.test(state.originalFile?.name || "");
  const mimeType = isJpeg ? "image/jpeg" : "image/png";
  const ext = isJpeg ? "jpg" : "png";
  const quality = isJpeg ? JPEG_EXPORT_QUALITY : undefined;

  const exportCanvas = document.createElement("canvas");
  exportCanvas.width = origW;
  exportCanvas.height = origH;

  try {
    const ctx = exportCanvas.getContext("2d");
    // 원본 크기 Canvas에 원본 그대로 그리기 (재인코딩을 통해 EXIF 메타데이터 제거)
    ctx.drawImage(bitmap, 0, 0, origW, origH);

    // 탐지 영역은 사본->원본 배율, 사용자 보정 영역(edits)은 원본 1:1 좌표로 불투명 단색 덮어쓰기
    paintSolidMasks(ctx, state, 1, copyToOrigX, copyToOrigY, 1, 1);

    const blob = await canvasToBlobPromise(exportCanvas, mimeType, quality);
    return { blob, ext };
  } finally {
    disposeCanvas(exportCanvas);
  }
}

function dataUrlToUint8Array(dataUrl) {
  const base64Part = dataUrl.split(",")[1] || "";
  const binaryString = atob(base64Part);
  const len = binaryString.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    bytes[i] = binaryString.charCodeAt(i);
  }
  return bytes;
}

/**
 * 지정 DPI로 PDF 각 페이지를 렌더링해 불투명 단색 마스킹을 칠한 뒤 새 PDF Blob을 만듭니다.
 */
async function renderPdfAtDpi(state, dpi, onProgress) {
  const pdfLib = window.PDFLib;
  if (!pdfLib || !pdfLib.PDFDocument) {
    throw new Error("pdf-lib 라이브러리가 로드되지 않았습니다.");
  }
  if (!state.pdfDoc) {
    throw new Error("합성할 원본 PDF 문서가 메모리에 없습니다.");
  }

  const totalPages = state.job?.page_count || state.pdfDoc.numPages || 1;
  const scale = dpi / PDF_PT_PER_INCH;
  const outDoc = await pdfLib.PDFDocument.create();

  for (let pageNum = 1; pageNum <= totalPages; pageNum++) {
    if (typeof onProgress === "function") {
      onProgress(pageNum, totalPages, dpi);
    }

    const page = await state.pdfDoc.getPage(pageNum);
    // 서버 좌표계 기준인 회전 적용 뷰포트(pt) 확보
    const ptViewport = page.getViewport({ scale: 1 });
    const renderViewport = page.getViewport({ scale });

    const pageCanvas = document.createElement("canvas");
    pageCanvas.width = Math.max(1, Math.round(renderViewport.width));
    pageCanvas.height = Math.max(1, Math.round(renderViewport.height));

    try {
      const ctx = pageCanvas.getContext("2d");
      await page.render({ canvasContext: ctx, viewport: renderViewport }).promise;

      // PDF 좌표(pt) -> 현재 렌더링 픽셀 배율(scale)로 불투명 단색 마스킹 칠하기
      paintSolidMasks(ctx, state, pageNum, scale, scale, scale, scale);

      const jpegDataUrl = pageCanvas.toDataURL("image/jpeg", JPEG_EXPORT_QUALITY);
      const jpegBytes = dataUrlToUint8Array(jpegDataUrl);
      const embeddedJpeg = await outDoc.embedJpg(jpegBytes);

      // 원래 페이지 크기(pt)로 새 페이지를 생성하고 이미지 1장만 삽입(원본 텍스트·메타데이터 미포함)
      const outPage = outDoc.addPage([ptViewport.width, ptViewport.height]);
      outPage.drawImage(embeddedJpeg, {
        x: 0,
        y: 0,
        width: ptViewport.width,
        height: ptViewport.height,
      });
    } finally {
      // 페이지마다 Canvas 메모리를 즉시 해제
      disposeCanvas(pageCanvas);
      if (typeof page.cleanup === "function") {
        page.cleanup();
      }
    }
  }

  const pdfBytes = await outDoc.save();
  return new Blob([pdfBytes], { type: "application/pdf" });
}

/**
 * #54: PDF 각 페이지를 200 DPI로 렌더링·마스킹한 뒤 새 PDF Blob을 생성합니다.
 * 메모리 부족 시 150 DPI로 자동 재시도합니다.
 */
export async function exportMaskedPdfBlob(state, onProgress) {
  try {
    const blob = await renderPdfAtDpi(state, PDF_DEFAULT_DPI, onProgress);
    return { blob, ext: "pdf", usedDpi: PDF_DEFAULT_DPI };
  } catch (err) {
    // 모바일 기기 등에서 200 DPI 메모리 부족(OOM/Canvas 크기 한도) 시 150 DPI로 재시도
    const blob = await renderPdfAtDpi(state, PDF_FALLBACK_DPI, onProgress);
    return { blob, ext: "pdf", usedDpi: PDF_FALLBACK_DPI };
  }
}

/**
 * 현재 작업(이미지 또는 PDF)의 최종 마스킹 결과물을 생성하고 즉시 다운로드합니다 (#47, #54).
 */
export async function exportAndDownloadMaskedResult(state, onProgress) {
  if (!state?.job) {
    throw new Error("다운로드할 탐지 결과가 없습니다.");
  }

  if (state.job.file_type === "PDF") {
    const { blob, ext } = await exportMaskedPdfBlob(state, onProgress);
    const filename = buildMaskedFilename(state.job, ext);
    triggerBlobDownload(blob, filename);
    return filename;
  }

  const { blob, ext } = await exportMaskedImageBlob(state);
  const filename = buildMaskedFilename(state.job, ext);
  triggerBlobDownload(blob, filename);
  return filename;
}