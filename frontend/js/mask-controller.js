/**
 * mask-controller.js
 * - #43 유형·개별 토글 + #44 마스킹 미리보기 + #45 반자동 보정(text_boxes 표시)
 * - 08. 프론트엔드 UX 4장(미리보기·좌표 변환) & 05. REST API 1.3장(좌표계) 기준
 */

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
      throw Object.assign(new Error("암호를 해제한 PDF를 선택해 주세요."), { code: "ENCRYPTED_PDF" });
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

function tracePolygon(ctx, polygon, scaleX, scaleY) {
  if (!Array.isArray(polygon) || polygon.length < 3) return;
  ctx.beginPath();
  ctx.moveTo(polygon[0][0] * scaleX, polygon[0][1] * scaleY);
  for (let i = 1; i < polygon.length; i++) {
    ctx.lineTo(polygon[i][0] * scaleX, polygon[i][1] * scaleY);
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

export function hitTestDetection(canvasX, canvasY, canvas, state, pageNumber = 1) {
  const detections = getPageDetections(state.job, pageNumber);
  if (detections.length === 0) return null;

  const { scaleX, scaleY } = getCoordScale(state, pageNumber, canvas.width, canvas.height);
  const pageX = canvasX / scaleX;
  const pageY = canvasY / scaleY;

  for (let i = detections.length - 1; i >= 0; i--) {
    const det = detections[i];
    if (isPointInPolygon(pageX, pageY, det.polygon)) {
      return det;
    }
  }
  return null;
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

function renderUserEdits(ctx, edits, pageNumber, origToScreenX, origToScreenY, showOriginal) {
  const pageEdits = getPageEdits(edits, pageNumber);
  pageEdits.forEach((edit) => {
    ctx.save();
    if (edit.kind === "POLYGON" && Array.isArray(edit.polygon)) {
      tracePolygon(ctx, edit.polygon, origToScreenX, origToScreenY);
      if (!showOriginal) {
        ctx.fillStyle = "#000000";
        ctx.fill();
      }
      ctx.strokeStyle = "#3b82f6";
      ctx.lineWidth = 2;
      ctx.stroke();
    } else if (edit.kind === "RECT" && edit.rect) {
      const { x, y, w, h } = edit.rect;
      if (!showOriginal) {
        ctx.fillStyle = "#000000";
        ctx.fillRect(x * origToScreenX, y * origToScreenY, w * origToScreenX, h * origToScreenY);
      }
      ctx.strokeStyle = "#3b82f6";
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
      ctx.strokeStyle = showOriginal ? "rgba(59, 130, 246, 0.45)" : "#000000";
      ctx.stroke();
    }
    ctx.restore();
  });
}

const previewRequests = new WeakMap();

export async function renderPreviewCanvas(canvas, state, options = {}) {
  const request = Symbol();
  previewRequests.set(canvas, request);
  const { pageNumber = 1, showOriginal = false, typeLabels = {}, showTextBoxes = true } = options;
  const ctx = canvas.getContext("2d");
  const maxDisplayWidth = 760;

  if (state.originalBitmap) {
    const bitmap = state.originalBitmap;
    const ratio = bitmap.width > maxDisplayWidth ? maxDisplayWidth / bitmap.width : 1;
    canvas.width = Math.round(bitmap.width * ratio);
    canvas.height = Math.round(bitmap.height * ratio);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  } else if (state.pdfDoc) {
    const doc = state.pdfDoc;
    const buffer = document.createElement("canvas");
    // 원본 보기 해제 시 다음 PDF 렌더를 기다리는 동안에도 원본을 숨긴다.
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const page = await doc.getPage(pageNumber);
    if (previewRequests.get(canvas) !== request || state.pdfDoc !== doc) return false;
    const unscaledViewport = page.getViewport({ scale: 1 });
    const scale = unscaledViewport.width > maxDisplayWidth ? maxDisplayWidth / unscaledViewport.width : 1.2;
    const viewport = page.getViewport({ scale });

    buffer.width = Math.round(viewport.width);
    buffer.height = Math.round(viewport.height);
    await page.render({ canvasContext: buffer.getContext("2d"), viewport }).promise;
    if (previewRequests.get(canvas) !== request || state.pdfDoc !== doc) return false;
    canvas.width = buffer.width;
    canvas.height = buffer.height;
    ctx.drawImage(buffer, 0, 0);
  } else {
    const pageInfo = state.job?.pages?.[pageNumber - 1] || { width: 595, height: 842 };
    canvas.width = Math.round(pageInfo.width);
    canvas.height = Math.round(pageInfo.height);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  const { scaleX, scaleY, origToScreenX, origToScreenY } = getCoordScale(
    state,
    pageNumber,
    canvas.width,
    canvas.height
  );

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
      tracePolygon(ctx, targetPolygon, scaleX, scaleY);
      if (!showOriginal) {
        ctx.fillStyle = "#000000";
        ctx.fill();
      }
      ctx.strokeStyle = "#22c55e";
      ctx.lineWidth = 2;
      ctx.stroke();

      if (det.type === "RRN" && state.rrnMode === "BACK_ONLY" && det.parts?.back) {
        tracePolygon(ctx, det.polygon, scaleX, scaleY);
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = "rgba(34, 197, 94, 0.55)";
        ctx.lineWidth = 1.2;
        ctx.stroke();
      }
    } else {
      tracePolygon(ctx, det.polygon, scaleX, scaleY);
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = "#f97316";
      ctx.lineWidth = 2;
      ctx.stroke();

      const labelText = typeLabels[det.type] || det.type;
      const lx = det.polygon[0][0] * scaleX;
      const ly = Math.max(16, det.polygon[0][1] * scaleY - 4);
      ctx.setLineDash([]);
      ctx.font = "bold 12px sans-serif";
      const textWidth = ctx.measureText(labelText).width;
      ctx.fillStyle = "#f97316";
      ctx.fillRect(lx, ly - 14, textWidth + 8, 16);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(labelText, lx + 4, ly - 2);
    }
    ctx.restore();
  });

  // 사용자 보정 영역(POLYGON, RECT, STROKE) 렌더링
  renderUserEdits(ctx, state.edits, pageNumber, origToScreenX, origToScreenY, showOriginal);
  return true;
}

/**
 * 로컬 Mock 테스트 세션 생성기 (#43~#47 검증용, text_boxes 포함)
 */
export async function createMockTestSession() {
  const origWidth = 1640;
  const origHeight = 1000;
  const copyRatio = 0.5;
  const copyWidth = Math.round(origWidth * copyRatio);
  const copyHeight = Math.round(origHeight * copyRatio);

  const offCanvas = document.createElement("canvas");
  offCanvas.width = origWidth;
  offCanvas.height = origHeight;
  const ctx = offCanvas.getContext("2d");

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, origWidth, origHeight);
  ctx.strokeStyle = "#cbd5e1";
  ctx.lineWidth = 4;
  ctx.strokeRect(40, 40, origWidth - 80, origHeight - 80);

  ctx.fillStyle = "#0f172a";
  ctx.font = "bold 46px Malgun Gothic, sans-serif";
  ctx.fillText("가상 민감정보 마스킹 미리보기 검증 문서 (고해상도 원본 1640×1000)", 96, 136);

  ctx.font = "38px Malgun Gothic, sans-serif";

  const drawField = (label, value, x, y) => {
    ctx.fillStyle = "#334155";
    ctx.fillText(label, x, y);
    const valX = x + 290;
    ctx.fillStyle = "#0f172a";
    ctx.fillText(value, valX, y);
    const w = ctx.measureText(value).width;
    return [
      [(valX - 8) * copyRatio, (y - 42) * copyRatio],
      [(valX + w + 8) * copyRatio, (y - 42) * copyRatio],
      [(valX + w + 8) * copyRatio, (y + 12) * copyRatio],
      [(valX - 8) * copyRatio, (y + 12) * copyRatio],
    ];
  };

  ctx.fillStyle = "#334155";
  ctx.fillText("주민등록번호:", 96, 265);
  const rrnFrontText = "[앞자리 6자리]-";
  const rrnBackText = "[뒷자리 7자리]";
  const rrnStartX = 386;
  ctx.fillStyle = "#0f172a";
  ctx.fillText(rrnFrontText, rrnStartX, 265);
  const frontW = ctx.measureText(rrnFrontText).width;
  const backStartX = rrnStartX + frontW;
  ctx.fillText(rrnBackText, backStartX, 265);
  const backW = ctx.measureText(rrnBackText).width;

  const rrnFullPoly = [
    [(rrnStartX - 8) * copyRatio, (265 - 42) * copyRatio],
    [(backStartX + backW + 8) * copyRatio, (265 - 42) * copyRatio],
    [(backStartX + backW + 8) * copyRatio, (265 + 12) * copyRatio],
    [(rrnStartX - 8) * copyRatio, (265 + 12) * copyRatio],
  ];
  const rrnBackPoly = [
    [(backStartX - 4) * copyRatio, (265 - 42) * copyRatio],
    [(backStartX + backW + 8) * copyRatio, (265 - 42) * copyRatio],
    [(backStartX + backW + 8) * copyRatio, (265 + 12) * copyRatio],
    [(backStartX - 4) * copyRatio, (265 + 12) * copyRatio],
  ];

  const namePoly = drawField("성명:", "홍테스트", 96, 385);
  const phonePoly1 = drawField("휴대전화:", "010-0000-1234", 96, 505);
  const phonePoly2 = drawField("비상연락처:", "02-0000-5678", 96, 625);
  const emailPoly = drawField("이메일:", "sample.user@example.com", 96, 745);
  const birthPoly = drawField("생년월일:", "1999-05-15", 96, 865);

  const faceX = 1180;
  const faceY = 230;
  const faceW = 320;
  const faceH = 400;
  ctx.fillStyle = "#e2e8f0";
  ctx.fillRect(faceX, faceY, faceW, faceH);
  ctx.strokeStyle = "#94a3b8";
  ctx.strokeRect(faceX, faceY, faceW, faceH);
  ctx.fillStyle = "#f1c27d";
  ctx.beginPath();
  ctx.arc(faceX + 160, faceY + 150, 72, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "#475569";
  ctx.font = "28px sans-serif";
  ctx.fillText("가짜 얼굴 영역", faceX + 70, faceY + 340);

  const facePoly = [
    [faceX * copyRatio, faceY * copyRatio],
    [(faceX + faceW) * copyRatio, faceY * copyRatio],
    [(faceX + faceW) * copyRatio, (faceY + faceH) * copyRatio],
    [faceX * copyRatio, (faceY + faceH) * copyRatio],
  ];

  // 반자동 보정(#45) 테스트용 추가 텍스트 박스 3건 (우측 하단)
  ctx.font = "28px Malgun Gothic, sans-serif";
  const drawTextBox = (id, text, x, y) => {
    ctx.fillStyle = "#334155";
    ctx.fillText(text, x, y);
    const w = ctx.measureText(text).width;
    return {
      id,
      page: 1,
      polygon: [
        [(x - 6) * copyRatio, (y - 30) * copyRatio],
        [(x + w + 6) * copyRatio, (y - 30) * copyRatio],
        [(x + w + 6) * copyRatio, (y + 10) * copyRatio],
        [(x - 6) * copyRatio, (y + 10) * copyRatio],
      ],
    };
  };

  const mockTextBoxes = [
    drawTextBox("tb1", "부서코드: SEC-2026", 1120, 710),
    drawTextBox("tb2", "문서번호: DOC-0091", 1120, 775),
    drawTextBox("tb3", "검토부서: 보안검증팀", 1120, 840),
  ];

  ctx.fillStyle = "#475569";
  const editPrefix = "추가 비고(수동 보정 영역 예시): ";
  const editSecret = "사내 보안 등급 1급";
  ctx.fillText(editPrefix + editSecret, 96, 935);
  const editStartX = Math.floor(96 + ctx.measureText(editPrefix).width - 6);
  const editWidth = Math.ceil(ctx.measureText(editSecret).width + 12);

  const bitmap = await createImageBitmap(offCanvas);
  offCanvas.width = 0;
  offCanvas.height = 0;

  const mockJob = {
    job_id: "mock-0000-4400-0000-000000000044",
    status: "COMPLETED",
    file_type: "IMAGE",
    pipeline_mode: "IMAGE",
    page_count: 1,
    pages: [{ page: 1, mode: "IMAGE", width: copyWidth, height: copyHeight }],
    summary: {
      detected_count: 7,
      by_type: { RRN: 1, NAME: 1, PHONE: 2, EMAIL: 1, BIRTH_DATE: 1, FACE: 1 },
    },
    detections: [
      { id: "d1", page: 1, type: "RRN", source: "REGEX", score: 1.0, polygon: rrnFullPoly, parts: { back: rrnBackPoly } },
      { id: "d2", page: 1, type: "NAME", source: "ANCHOR", score: 0.96, polygon: namePoly },
      { id: "d3", page: 1, type: "PHONE", source: "REGEX", score: 1.0, polygon: phonePoly1 },
      { id: "d4", page: 1, type: "PHONE", source: "REGEX", score: 1.0, polygon: phonePoly2 },
      { id: "d5", page: 1, type: "EMAIL", source: "REGEX", score: 1.0, polygon: emailPoly },
      { id: "d6", page: 1, type: "BIRTH_DATE", source: "ANCHOR", score: 0.92, polygon: birthPoly },
      { id: "d7", page: 1, type: "FACE", source: "FACE", score: 0.98, polygon: facePoly },
    ],
    text_boxes: mockTextBoxes,
    expires_at: new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString(),
  };

  const sampleEdits = [
    {
      id: "e1",
      page: 1,
      kind: "RECT",
      rect: { x: editStartX, y: 904, w: editWidth, h: 42 },
    },
  ];

  return {
    bitmap,
    analysis: {
      originalWidth: origWidth,
      originalHeight: origHeight,
      analysisWidth: copyWidth,
      analysisHeight: copyHeight,
      scaleX: origWidth / copyWidth,
      scaleY: origHeight / copyHeight,
      copySize: 180000,
    },
    mockJob,
    sampleEdits,
  };
}
