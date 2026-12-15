/**
 * mask-controller.js
 * - #43 유형·개별 토글 + #44 마스킹 미리보기 + #45 반자동 보정(text_boxes 표시)
 * - 08. 프론트엔드 UX 4장(미리보기·좌표 변환) & 05. REST API 1.3장(좌표계) 기준
 */

import { resolveMaskColor } from "./state.js";

if (typeof window !== "undefined" && window.pdfjsLib) {
  window.pdfjsLib.GlobalWorkerOptions.workerSrc =
    "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
}

export async function loadPdfDocument(file) {
  if (!window.pdfjsLib) {
    throw new Error("PDF.js 라이브러리가 로드되지 않았습니다.");
  }
  const arrayBuffer = await file.arrayBuffer();
  const loadingTask = window.pdfjsLib.getDocument({ data: arrayBuffer, isEvalSupported: false });
  let doc;
  try {
    doc = await loadingTask.promise;
  } catch (error) {
    await loadingTask.destroy();
    if (error.name === "PasswordException") {
      throw Object.assign(new Error("암호가 설정된 PDF는 처리할 수 없습니다. 암호를 해제한 뒤 다시 업로드해 주세요."), { code: "ENCRYPTED_PDF" });
    }
    if (error.name === "InvalidPDFException" || /invalid pdf structure/i.test(error.message || "")) {
      throw Object.assign(
        new Error("손상되었거나 올바르지 않은 PDF 파일입니다. 다른 파일로 다시 시도해 주세요."),
        { code: "CORRUPTED_FILE" }
      );
    }
    throw error;
  }
  if (doc.numPages > 10) {
    await doc.destroy();
    throw Object.assign(new Error("PDF는 10페이지까지 처리할 수 있습니다."), { code: "TOO_MANY_PAGES" });
  }
  return doc;
}

export function isDetectionActive(detection, state) {
  if (state.toggles.has(detection.id)) {
    return state.toggles.get(detection.id);
  }
  return state.enabledTypes.has(detection.type);
}

export function getEffectivePolygon(detection, rrnMode) {
  if (detection.type === "RRN" && rrnMode === "BACK_ONLY" && detection.parts?.back) {
    return detection.parts.back;
  }
  return detection.polygon;
}

export function getPageDetections(job, pageNumber = 1) {
  if (!job || !Array.isArray(job.detections)) return [];
  return job.detections.filter((det) => (det.page ?? 1) === pageNumber);
}

export function getPageTextBoxes(job, pageNumber = 1) {
  if (!job || !Array.isArray(job.text_boxes)) return [];
  return job.text_boxes.filter((tb) => (tb.page ?? 1) === pageNumber);
}

export function getPageEdits(edits, pageNumber = 1) {
  if (!Array.isArray(edits)) return [];
  return edits.filter((edit) => (edit.page ?? 1) === pageNumber);
}

/**
 * 서버 응답 좌표 -> 원본 기준 좌표 -> 미리보기 화면 Canvas 좌표 배율 계산
 */
export function getCoordScale(state, pageNumber, canvasWidth, canvasHeight) {
  const job = state.job;
  const pageInfo = job?.pages?.find((p) => p.page === pageNumber) || job?.pages?.[0];

  if (job?.file_type === "IMAGE" && state.originalBitmap) {
    const origW = state.originalBitmap.width;
    const origH = state.originalBitmap.height;
    const copyW = pageInfo?.width || state.analysis?.analysisWidth || origW;
    const copyH = pageInfo?.height || state.analysis?.analysisHeight || origH;

    const copyToOrigX = origW / copyW;
    const copyToOrigY = origH / copyH;
    const origToScreenX = canvasWidth / origW;
    const origToScreenY = canvasHeight / origH;

    return {
      scaleX: copyToOrigX * origToScreenX,
      scaleY: copyToOrigY * origToScreenY,
      origToScreenX,
      origToScreenY,
    };
  }

  const refWidth = pageInfo?.width || canvasWidth;
  const refHeight = pageInfo?.height || canvasHeight;
  const scaleX = canvasWidth / refWidth;
  const scaleY = canvasHeight / refHeight;

  return {
    scaleX,
    scaleY,
    origToScreenX: scaleX,
    origToScreenY: scaleY,
  };
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function tracePolygon(ctx, polygon, scaleX, scaleY, maxW = Infinity, maxH = Infinity) {
  if (!Array.isArray(polygon) || polygon.length < 3) return;
  const x0 = clamp(polygon[0][0] * scaleX, 1, maxW - 1);
  const y0 = clamp(polygon[0][1] * scaleY, 1, maxH - 1);
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  for (let i = 1; i < polygon.length; i++) {
    const xi = clamp(polygon[i][0] * scaleX, 1, maxW - 1);
    const yi = clamp(polygon[i][1] * scaleY, 1, maxH - 1);
    ctx.lineTo(xi, yi);
  }
  ctx.closePath();
}

function isPointInPolygon(px, py, polygon) {
  if (!Array.isArray(polygon) || polygon.length < 3) return false;
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const xi = polygon[i][0];
    const yi = polygon[i][1];
    const xj = polygon[j][0];
    const yj = polygon[j][1];

    const intersect =
      yi > py !== yj > py && px < ((xj - xi) * (py - yi)) / (yj - yi + 1e-9) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function polygonArea(poly) {
  if (!Array.isArray(poly) || poly.length < 3) return 0;
  let sum = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    sum += poly[j][0] * poly[i][1] - poly[i][0] * poly[j][1];
  }
  return Math.abs(sum) / 2;
}

export function detectionGroup(det) {
  if (det.type === "CODE" && (det.kind === "QR" || det.kind === "BARCODE")) {
    return det.kind;
  }
  return det.type;
}

export function hitTestDetections(canvasX, canvasY, canvas, state, pageNumber = 1) {
  const detections = getPageDetections(state.job, pageNumber);
  if (detections.length === 0) return [];

  const { scaleX, scaleY } = getCoordScale(state, pageNumber, canvas.width, canvas.height);
  const pageX = canvasX / scaleX;
  const pageY = canvasY / scaleY;

  const hits = [];
  for (let i = detections.length - 1; i >= 0; i--) {
    const det = detections[i];
    const polygon = getEffectivePolygon(det, state.rrnMode);
    if (isPointInPolygon(pageX, pageY, polygon)) {
      hits.push({ det, area: polygonArea(polygon) });
    }
  }
  return hits.sort((a, b) => a.area - b.area).map((hit) => hit.det);
}

function renderTextBoxHints(ctx, job, pageNumber, scaleX, scaleY) {
  const textBoxes = getPageTextBoxes(job, pageNumber);
  if (textBoxes.length === 0) return;

  ctx.save();
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = "rgba(100, 116, 139, 0.45)";
  ctx.lineWidth = 1;
  textBoxes.forEach((tb) => {
    tracePolygon(ctx, tb.polygon, scaleX, scaleY);
    ctx.stroke();
  });
  ctx.restore();
}

function renderUserEdits(ctx, edits, pageNumber, origToScreenX, origToScreenY, showOriginal, maskFill) {
  const pageEdits = getPageEdits(edits, pageNumber);
  pageEdits.forEach((edit) => {
    ctx.save();
    if (edit.kind === "POLYGON" && Array.isArray(edit.polygon)) {
      tracePolygon(ctx, edit.polygon, origToScreenX, origToScreenY);
      if (!showOriginal) {
        ctx.fillStyle = maskFill;
        ctx.fill();
      }
      ctx.strokeStyle = "#4A6B22";
      ctx.lineWidth = 2;
      ctx.stroke();
    } else if (edit.kind === "RECT" && edit.rect) {
      const { x, y, w, h } = edit.rect;
      if (!showOriginal) {
        ctx.fillStyle = maskFill;
        ctx.fillRect(x * origToScreenX, y * origToScreenY, w * origToScreenX, h * origToScreenY);
      }
      ctx.strokeStyle = "#4A6B22";
      ctx.lineWidth = 2;
      ctx.strokeRect(x * origToScreenX, y * origToScreenY, w * origToScreenX, h * origToScreenY);
    } else if (edit.kind === "STROKE" && Array.isArray(edit.points) && edit.points.length > 0) {
      ctx.beginPath();
      ctx.moveTo(edit.points[0][0] * origToScreenX, edit.points[0][1] * origToScreenY);
      for (let i = 1; i < edit.points.length; i++) {
        ctx.lineTo(edit.points[i][0] * origToScreenX, edit.points[i][1] * origToScreenY);
      }
      if (edit.points.length === 1) {
        ctx.lineTo(edit.points[0][0] * origToScreenX + 0.1, edit.points[0][1] * origToScreenY);
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.lineWidth = (edit.radius || 8) * 2 * origToScreenX;
      ctx.strokeStyle = showOriginal ? "rgba(74, 107, 34, 0.45)" : maskFill;
      ctx.stroke();
    }
    ctx.restore();
  });
}

const previewRequests = new WeakMap();
const MAX_PREVIEW_PIXELS = 8_000_000;

function clampRenderScale(baseW, baseH, requestedScale) {
  const target = Math.max(1, Number(requestedScale) || 1);
  const basePixels = Math.max(1, baseW * baseH);
  const maxScale = Math.sqrt(MAX_PREVIEW_PIXELS / basePixels);
  return Math.max(1, Math.min(target, maxScale));
}

export async function renderPreviewCanvas(canvas, state, options = {}) {
  const request = Symbol();
  previewRequests.set(canvas, request);
  const {
    pageNumber = 1,
    showOriginal = false,
    typeLabels = {},
    showTextBoxes = false,
    renderScale = 1,
    preserveFrame = false,
  } = options;
  const ctx = canvas.getContext("2d");
  const maxDisplayWidth = 760;

  if (state.originalBitmap) {
    const bitmap = state.originalBitmap;
    const ratio = bitmap.width > maxDisplayWidth ? maxDisplayWidth / bitmap.width : 1;
    const baseW = Math.round(bitmap.width * ratio);
    const baseH = Math.round(bitmap.height * ratio);
    const safeScale = clampRenderScale(baseW, baseH, renderScale);
    canvas.dataset.baseWidth = String(baseW);
    canvas.dataset.baseHeight = String(baseH);
    canvas.width = Math.round(baseW * safeScale);
    canvas.height = Math.round(baseH * safeScale);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  } else if (state.pdfDoc) {
    const doc = state.pdfDoc;
    const buffer = document.createElement("canvas");
    // 원본 보기 해제 시 다음 PDF 렌더를 기다리는 동안에도 원본을 숨긴다.
    if (!preserveFrame) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    const page = await doc.getPage(pageNumber);
    if (previewRequests.get(canvas) !== request || state.pdfDoc !== doc) return false;
    const unscaledViewport = page.getViewport({ scale: 1 });
    const baseScale = unscaledViewport.width > maxDisplayWidth ? maxDisplayWidth / unscaledViewport.width : 1.2;
    const baseW = Math.round(unscaledViewport.width * baseScale);
    const baseH = Math.round(unscaledViewport.height * baseScale);
    const safeScale = clampRenderScale(baseW, baseH, renderScale);
    const viewport = page.getViewport({ scale: baseScale * safeScale });

    buffer.width = Math.round(viewport.width);
    buffer.height = Math.round(viewport.height);
    await page.render({ canvasContext: buffer.getContext("2d"), viewport }).promise;
    if (previewRequests.get(canvas) !== request || state.pdfDoc !== doc) return false;
    canvas.dataset.baseWidth = String(baseW);
    canvas.dataset.baseHeight = String(baseH);
    canvas.width = buffer.width;
    canvas.height = buffer.height;
    ctx.drawImage(buffer, 0, 0);
  } else {
    const pageInfo = state.job?.pages?.[pageNumber - 1] || { width: 595, height: 842 };
    const baseW = Math.round(pageInfo.width);
    const baseH = Math.round(pageInfo.height);
    const safeScale = clampRenderScale(baseW, baseH, renderScale);
    canvas.dataset.baseWidth = String(baseW);
    canvas.dataset.baseHeight = String(baseH);
    canvas.width = Math.round(baseW * safeScale);
    canvas.height = Math.round(baseH * safeScale);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  const { scaleX, scaleY, origToScreenX, origToScreenY } = getCoordScale(
    state,
    pageNumber,
    canvas.width,
    canvas.height
  );
  const maskFill = resolveMaskColor(state.maskColor);

  // 반자동 보정용 클릭·스냅 대상 text_boxes 가이드 표시 (#45)
  if (!showOriginal && showTextBoxes) {
    renderTextBoxHints(ctx, state.job, pageNumber, scaleX, scaleY);
  }

  // 자동 탐지 영역 렌더링
  const detections = getPageDetections(state.job, pageNumber);
  detections.forEach((det) => {
    const active = isDetectionActive(det, state);
    const targetPolygon = getEffectivePolygon(det, state.rrnMode);

    ctx.save();
    if (active) {
      tracePolygon(ctx, targetPolygon, scaleX, scaleY, canvas.width, canvas.height);
      if (!showOriginal) {
        ctx.fillStyle = maskFill;
        ctx.fill();
      }
      ctx.strokeStyle = "#4A6B22";
      ctx.lineWidth = 2;
      ctx.stroke();

      if (det.type === "RRN" && state.rrnMode === "BACK_ONLY" && det.parts?.back) {
        tracePolygon(ctx, det.polygon, scaleX, scaleY, canvas.width, canvas.height);
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = "rgba(74, 107, 34, 0.55)";
        ctx.lineWidth = 1.2;
        ctx.stroke();
      }
    } else {
      tracePolygon(ctx, det.polygon, scaleX, scaleY, canvas.width, canvas.height);
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = "#f97316";
      ctx.lineWidth = 2;
      ctx.stroke();

      const labelText = typeLabels[detectionGroup(det)] || det.type;
      ctx.setLineDash([]);
      ctx.font = '700 12px "Pretendard Variable", "Pretendard", sans-serif';
      const textWidth = ctx.measureText(labelText).width;
      const lx = clamp(det.polygon[0][0] * scaleX, 2, Math.max(2, canvas.width - textWidth - 10));
      const ly = Math.max(16, det.polygon[0][1] * scaleY - 4);
      ctx.fillStyle = "#f97316";
      ctx.fillRect(lx, ly - 14, textWidth + 8, 16);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(labelText, lx + 4, ly - 2);
    }
    ctx.restore();
  });

  // 사용자 보정 영역(POLYGON, RECT, STROKE) 렌더링
  renderUserEdits(ctx, state.edits, pageNumber, origToScreenX, origToScreenY, showOriginal, maskFill);
  return true;
}