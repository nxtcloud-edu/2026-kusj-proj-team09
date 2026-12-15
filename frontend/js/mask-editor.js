/**
 * mask-editor.js
 * - 이슈 #45(반자동 보정: 후보 클릭, 텍스트 박스 클릭, 드래그 스냅 50%+)
 * - 이슈 #46(수동 보정: 박스 RECT, 브러시 STROKE, 통합 Undo/Redo, Pointer Events, 원본 좌표 저장)
 */

import {
  getCoordScale,
  getPageTextBoxes,
  hitTestDetections,
  polygonArea,
  isDetectionActive,
} from "./mask-controller.js";
import { resolveMaskColor } from "./state.js";

const MAX_UNDO_HISTORY = 50;
const DRAG_THRESHOLD_PX = 6; // CSS 픽셀 기준
const SNAP_OVERLAP_THRESHOLD = 0.5; // 드래그 영역과 50% 이상 겹치는 텍스트 박스 자동 선택

function cloneEdits(edits) {
  return (edits || []).map((edit) => {
    if (edit.kind === "POLYGON") {
      return { ...edit, polygon: edit.polygon.map(([x, y]) => [x, y]) };
    }
    if (edit.kind === "RECT") {
      return { ...edit, rect: { ...edit.rect } };
    }
    if (edit.kind === "STROKE") {
      return { ...edit, points: edit.points.map(([x, y]) => [x, y]) };
    }
    return { ...edit };
  });
}

function captureSnapshot(state) {
  return {
    enabledTypes: new Set(state.enabledTypes),
    rrnMode: state.rrnMode,
    toggles: new Map(state.toggles),
    edits: cloneEdits(state.edits),
  };
}

function applySnapshot(state, snapshot) {
  state.enabledTypes = new Set(snapshot.enabledTypes);
  state.rrnMode = snapshot.rrnMode;
  state.toggles = new Map(snapshot.toggles);
  state.edits = cloneEdits(snapshot.edits);
}

/**
 * 토글·반자동·수동 변경 직전에 현재 상태를 통합 Undo 스택에 저장합니다 (#46).
 */
export function pushUndoSnapshot(state) {
  state.undoStack.push(captureSnapshot(state));
  if (state.undoStack.length > MAX_UNDO_HISTORY) {
    state.undoStack.shift();
  }
  state.redoStack = [];
}

export function canUndo(state) {
  return Array.isArray(state.undoStack) && state.undoStack.length > 0;
}

export function canRedo(state) {
  return Array.isArray(state.redoStack) && state.redoStack.length > 0;
}

export function undoEdit(state) {
  if (!canUndo(state)) return false;
  state.redoStack.push(captureSnapshot(state));
  const prev = state.undoStack.pop();
  applySnapshot(state, prev);
  return true;
}

export function redoEdit(state) {
  if (!canRedo(state)) return false;
  state.undoStack.push(captureSnapshot(state));
  const next = state.redoStack.pop();
  applySnapshot(state, next);
  return true;
}

function createEditId(prefix) {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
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

/**
 * Sutherland-Hodgman 클리핑으로 다각형과 드래그 사각형의 교차 다각형을 계산합니다.
 */
function clipPolygonToRect(polygon, minX, minY, maxX, maxY) {
  const clipEdge = (pts, isInside, intersect) => {
    if (pts.length === 0) return [];
    const output = [];
    let prev = pts[pts.length - 1];
    let prevIn = isInside(prev);
    for (const curr of pts) {
      const currIn = isInside(curr);
      if (currIn) {
        if (!prevIn) output.push(intersect(prev, curr));
        output.push(curr);
      } else if (prevIn) {
        output.push(intersect(prev, curr));
      }
      prev = curr;
      prevIn = currIn;
    }
    return output;
  };

  let clipped = polygon;
  clipped = clipEdge(
    clipped,
    ([x]) => x >= minX,
    ([x1, y1], [x2, y2]) => [minX, y1 + ((y2 - y1) * (minX - x1)) / (x2 - x1 || 1e-9)]
  );
  clipped = clipEdge(
    clipped,
    ([x]) => x <= maxX,
    ([x1, y1], [x2, y2]) => [maxX, y1 + ((y2 - y1) * (maxX - x1)) / (x2 - x1 || 1e-9)]
  );
  clipped = clipEdge(
    clipped,
    ([, y]) => y >= minY,
    ([x1, y1], [x2, y2]) => [x1 + ((x2 - x1) * (minY - y1)) / (y2 - y1 || 1e-9), minY]
  );
  clipped = clipEdge(
    clipped,
    ([, y]) => y <= maxY,
    ([x1, y1], [x2, y2]) => [x1 + ((x2 - x1) * (maxY - y1)) / (y2 - y1 || 1e-9), maxY]
  );
  return clipped;
}

/**
 * 서버 기준(이미지 사본 px / PDF pt) 텍스트 박스 좌표를 원본 저장 좌표(이미지 원본 px / PDF pt)로 변환합니다.
 */
function convertServerPolygonToOriginal(polygon, scaleInfo) {
  const copyToOrigX = scaleInfo.scaleX / (scaleInfo.origToScreenX || 1);
  const copyToOrigY = scaleInfo.scaleY / (scaleInfo.origToScreenY || 1);
  return polygon.map(([x, y]) => [x * copyToOrigX, y * copyToOrigY]);
}

function getTextBoxUniqueKey(tb, idx, pageNumber) {
  if (tb.id) return String(tb.id);
  const p0 = tb.polygon?.[0] || [0, 0];
  return `tb_p${pageNumber}_${idx}_${Math.round(p0[0])}_${Math.round(p0[1])}`;
}

function isTextBoxAlreadyEdited(state, pageNumber, tbKey) {
  return state.edits.some(
    (edit) => (edit.page ?? 1) === pageNumber && edit.sourceTextBoxKey === tbKey
  );
}

// 미리보기에 그린 순서의 역순으로 검사해 맨 위의 보정 하나만 제거한다.
function removeHitEdit(ctx, state, pageNumber, point, { origToScreenX, origToScreenY }) {
  const x = point.x / origToScreenX;
  const y = point.y / origToScreenY;
  for (let i = state.edits.length - 1; i >= 0; i--) {
    const edit = state.edits[i];
    if ((edit.page ?? 1) !== pageNumber) continue;

    if (edit.kind === "POLYGON") {
      if (!isPointInPolygon(x, y, edit.polygon)) continue;
    } else if (edit.kind === "RECT") {
      const r = edit.rect;
      if (x < r.x || x > r.x + r.w || y < r.y || y > r.y + r.h) continue;
    } else if (edit.kind === "STROKE" && edit.points.length) {
      // 브러시의 외접 사각형이 아닌 실제 칠한 획만 선택한다.
      const path = new Path2D();
      const [[sx, sy]] = edit.points;
      path.moveTo(sx * origToScreenX, sy * origToScreenY);
      for (let j = 1; j < edit.points.length; j++) {
        const [px, py] = edit.points[j];
        path.lineTo(px * origToScreenX, py * origToScreenY);
      }
      if (edit.points.length === 1) path.lineTo(sx * origToScreenX + 0.1, sy * origToScreenY);
      ctx.save();
      ctx.lineCap = ctx.lineJoin = "round";
      ctx.lineWidth = (edit.radius || 8) * 2 * origToScreenX;
      const hit = ctx.isPointInStroke(path, point.x, point.y);
      ctx.restore();
      if (!hit) continue;
    } else {
      continue;
    }

    pushUndoSnapshot(state);
    state.edits.splice(i, 1);
    return true;
  }
  return false;
}

/**
 * 클릭 위치에 해당하는 text_box를 찾습니다 (#45).
 */
function findHitTextBox(canvasX, canvasY, canvas, state, pageNumber) {
  const textBoxes = getPageTextBoxes(state.job, pageNumber);
  if (textBoxes.length === 0) return null;

  const scaleInfo = getCoordScale(state, pageNumber, canvas.width, canvas.height);
  const serverX = canvasX / scaleInfo.scaleX;
  const serverY = canvasY / scaleInfo.scaleY;

  for (let i = textBoxes.length - 1; i >= 0; i--) {
    const tb = textBoxes[i];
    if (isPointInPolygon(serverX, serverY, tb.polygon)) {
      return { tb, key: getTextBoxUniqueKey(tb, i, pageNumber), scaleInfo };
    }
  }
  return null;
}

/**
 * 드래그 영역과 면적 50% 이상 겹치는 text_box 목록을 반환합니다 (#45).
 */
function findSnappedTextBoxes(dragRectCanvas, canvas, state, pageNumber) {
  const textBoxes = getPageTextBoxes(state.job, pageNumber);
  if (textBoxes.length === 0) return [];

  const scaleInfo = getCoordScale(state, pageNumber, canvas.width, canvas.height);
  const minX = dragRectCanvas.x / scaleInfo.scaleX;
  const minY = dragRectCanvas.y / scaleInfo.scaleY;
  const maxX = (dragRectCanvas.x + dragRectCanvas.w) / scaleInfo.scaleX;
  const maxY = (dragRectCanvas.y + dragRectCanvas.h) / scaleInfo.scaleY;

  const matched = [];
  textBoxes.forEach((tb, idx) => {
    const area = polygonArea(tb.polygon);
    if (area <= 0) return;

    const clipped = clipPolygonToRect(tb.polygon, minX, minY, maxX, maxY);
    const overlapArea = polygonArea(clipped);
    if (overlapArea / area >= SNAP_OVERLAP_THRESHOLD) {
      const key = getTextBoxUniqueKey(tb, idx, pageNumber);
      if (!isTextBoxAlreadyEdited(state, pageNumber, key)) {
        matched.push({ tb, key, scaleInfo });
      }
    }
  });
  return matched;
}

function getCanvasPoint(canvas, event) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: ((event.clientX - rect.left) * canvas.width) / (rect.width || 1),
    y: ((event.clientY - rect.top) * canvas.height) / (rect.height || 1),
  };
}

function normalizeRect(p1, p2) {
  return {
    x: Math.min(p1.x, p2.x),
    y: Math.min(p1.y, p2.y),
    w: Math.abs(p2.x - p1.x),
    h: Math.abs(p2.y - p1.y),
  };
}

/**
 * 미리보기 Canvas에 마우스·터치 통합(Pointer Events) 반자동·수동 보정 인터랙션을 연결합니다.
 */
export function attachCanvasEditor({
  canvas,
  state,
  getTool,
  getBrushDiameter,
  isTextBoxSelectionEnabled = () => false,
  onStateMutated,
}) {
  const ctx = canvas.getContext("2d");
  const snapshotCanvas = document.createElement("canvas");
  const snapshotCtx = snapshotCanvas.getContext("2d");

  let activePointerId = null;
  let startPt = null;
  let startClientX, startClientY;
  let currentPt = null;
  let brushPointsCanvas = [];
  let isDragging = false;
  let lastSelection = null;
  let hasBaseSnapshot = false;

  const captureBaseCanvas = () => {
    snapshotCanvas.width = canvas.width;
    snapshotCanvas.height = canvas.height;
    snapshotCtx.clearRect(0, 0, snapshotCanvas.width, snapshotCanvas.height);
    snapshotCtx.drawImage(canvas, 0, 0);
    hasBaseSnapshot = true;
  };

  const restoreBaseCanvas = () => {
    if (!hasBaseSnapshot) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(snapshotCanvas, 0, 0);
  };

  const drawLivePreview = (tool) => {
    restoreBaseCanvas();
    ctx.save();
    const maskFill = resolveMaskColor(state.maskColor);

    if (tool === "select" && startPt && currentPt) {
      const r = normalizeRect(startPt, currentPt);
      ctx.fillStyle = "rgba(74, 107, 34, 0.16)";
      ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.strokeStyle = "#4A6B22";
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(r.x, r.y, r.w, r.h);
    } else if (tool === "rect" && startPt && currentPt) {
      const r = normalizeRect(startPt, currentPt);
      ctx.fillStyle = maskFill;
      ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.strokeStyle = "#4A6B22";
      ctx.lineWidth = 2;
      ctx.strokeRect(r.x, r.y, r.w, r.h);
    } else if (tool === "brush" && brushPointsCanvas.length > 0) {
      const diameter = getBrushDiameter();
      ctx.beginPath();
      ctx.moveTo(brushPointsCanvas[0].x, brushPointsCanvas[0].y);
      for (let i = 1; i < brushPointsCanvas.length; i++) {
        ctx.lineTo(brushPointsCanvas[i].x, brushPointsCanvas[i].y);
      }
      if (brushPointsCanvas.length === 1) {
        ctx.lineTo(brushPointsCanvas[0].x + 0.1, brushPointsCanvas[0].y);
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.lineWidth = diameter;
      ctx.strokeStyle = maskFill;
      ctx.stroke();
    }

    ctx.restore();
  };

  const resetPointer = () => {
    activePointerId = null;
    startPt = null;
    currentPt = null;
    brushPointsCanvas = [];
    isDragging = false;
    hasBaseSnapshot = false;
  };

  canvas.addEventListener("pointerdown", (e) => {
    if (!state.job) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;

    const tool = getTool();
    const allowTextBoxes = Boolean(isTextBoxSelectionEnabled());
    const allowNativePan = tool === "select" && !allowTextBoxes;

    if (!allowNativePan) {
      e.preventDefault();
    }
    activePointerId = e.pointerId;
    if (!allowNativePan && typeof canvas.setPointerCapture === "function") {
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        // 일부 환경에서 캡처 미지원 시 무시
      }
    }

    hasBaseSnapshot = false;
    if (!allowNativePan) {
      captureBaseCanvas();
    }
    startPt = getCanvasPoint(canvas, e);
    startClientX = e.clientX;
    startClientY = e.clientY;
    currentPt = startPt;
    isDragging = false;

    if (tool === "brush") {
      brushPointsCanvas = [startPt];
      drawLivePreview("brush");
    }
  });

  canvas.addEventListener("pointermove", (e) => {
    if (activePointerId !== e.pointerId || !startPt) return;

    const tool = getTool();
    const allowTextBoxes = Boolean(isTextBoxSelectionEnabled());
    const allowNativePan = tool === "select" && !allowTextBoxes;
    if (!allowNativePan) {
      e.preventDefault();
    }

    const pt = getCanvasPoint(canvas, e);
    currentPt = pt;
    const dist = Math.hypot(e.clientX - startClientX, e.clientY - startClientY);
    if (dist >= DRAG_THRESHOLD_PX) {
      isDragging = true;
    }

    if (tool === "brush") {
      const last = brushPointsCanvas[brushPointsCanvas.length - 1];
      if (!last || Math.hypot(pt.x - last.x, pt.y - last.y) >= 2) {
        brushPointsCanvas.push(pt);
      }
      drawLivePreview("brush");
    } else if (tool === "rect" || (tool === "select" && allowTextBoxes && isDragging)) {
      drawLivePreview(tool);
    }
  });

  const finishInteraction = (e, canceled = false) => {
    if (activePointerId !== e.pointerId || !startPt) return;
    if (typeof canvas.releasePointerCapture === "function") {
      try {
        canvas.releasePointerCapture(e.pointerId);
      } catch {
        // 무시
      }
    }

    const tool = getTool();
    const pageNumber = state.currentPage || 1;
    const scaleInfo = getCoordScale(state, pageNumber, canvas.width, canvas.height);

    if (canceled) {
      restoreBaseCanvas();
      resetPointer();
      return;
    }

    let mutated = false;

    if (tool === "select") {
      const allowTextBoxes = Boolean(isTextBoxSelectionEnabled());
      if (!isDragging && removeHitEdit(ctx, state, pageNumber, startPt, scaleInfo)) {
        mutated = true;
      } else if (!isDragging) {
        // 1) 탐지 후보(꺼진 항목 포함) 클릭 -> 켜기/끄기 토글 (#45)
        const hits = hitTestDetections(startPt.x, startPt.y, canvas, state, pageNumber);
        const hitTb = allowTextBoxes ? findHitTextBox(startPt.x, startPt.y, canvas, state, pageNumber) : null;
        // 큰 코드 아래의 OCR 보정 영역도 클릭할 수 있게 한다.
        if (hitTb && hits[0]?.type === "CODE" &&
            polygonArea(hitTb.tb.polygon) < polygonArea(hits[0].polygon) / 2) {
          hits.unshift(null);
        }
        const now = performance.now();
        const repeat = lastSelection && now - lastSelection.time < 900 &&
          lastSelection.page === pageNumber &&
          Math.hypot(startClientX - lastSelection.x, startClientY - lastSelection.y) < DRAG_THRESHOLD_PX &&
          hits.length > 1 && hits.length === lastSelection.hits.length &&
          hits.every((det, index) => det === lastSelection.hits[index]);
        const index = repeat ? (lastSelection.index + 1) % hits.length : 0;
        lastSelection = { time: now, page: pageNumber, x: startClientX, y: startClientY, hits, index };
        const hitDet = hits[index];
        if (hitDet) {
          pushUndoSnapshot(state);
          const currentActive = isDetectionActive(hitDet, state);
          state.toggles.set(hitDet.id, !currentActive);
          mutated = true;
        } else if (allowTextBoxes && hitTb && !isTextBoxAlreadyEdited(state, pageNumber, hitTb.key)) {
          // 2) 텍스트 박스 클릭 -> POLYGON 보정 영역 추가 (#45)
          pushUndoSnapshot(state);
          state.edits.push({
            id: createEditId("poly"),
            page: pageNumber,
            kind: "POLYGON",
            polygon: convertServerPolygonToOriginal(hitTb.tb.polygon, hitTb.scaleInfo),
            sourceTextBoxKey: hitTb.key,
          });
          mutated = true;
        }
      } else if (allowTextBoxes && currentPt) {
        // 3) 드래그 스냅 -> 50% 이상 겹치는 텍스트 박스 일괄 추가 (#45)
        const dragRect = normalizeRect(startPt, currentPt);
        const snapped = findSnappedTextBoxes(dragRect, canvas, state, pageNumber);
        if (snapped.length > 0) {
          pushUndoSnapshot(state);
          snapped.forEach((item) => {
            state.edits.push({
              id: createEditId("poly"),
              page: pageNumber,
              kind: "POLYGON",
              polygon: convertServerPolygonToOriginal(item.tb.polygon, item.scaleInfo),
              sourceTextBoxKey: item.key,
            });
          });
          mutated = true;
        } else {
          restoreBaseCanvas();
        }
      } else {
        restoreBaseCanvas();
      }
    } else if (tool === "rect" && currentPt) {
      // 수동 박스 도구 -> 화면 좌표를 원본 좌표로 변환해 RECT 저장 (#46)
      const r = normalizeRect(startPt, currentPt);
      if (r.w >= 4 && r.h >= 4) {
        pushUndoSnapshot(state);
        state.edits.push({
          id: createEditId("rect"),
          page: pageNumber,
          kind: "RECT",
          rect: {
            x: r.x / scaleInfo.origToScreenX,
            y: r.y / scaleInfo.origToScreenY,
            w: r.w / scaleInfo.origToScreenX,
            h: r.h / scaleInfo.origToScreenY,
          },
        });
        mutated = true;
      } else {
        restoreBaseCanvas();
      }
    } else if (tool === "brush" && brushPointsCanvas.length > 0) {
      // 수동 브러시 도구 -> 화면 좌표를 원본 좌표로 변환해 STROKE 저장 (#46)
      const origPoints = brushPointsCanvas.map((p) => [
        p.x / scaleInfo.origToScreenX,
        p.y / scaleInfo.origToScreenY,
      ]);
      // 단일 탭도 점(원형)으로 정확히 그려지도록 미세 보정점 추가
      if (origPoints.length === 1) {
        origPoints.push([origPoints[0][0] + 0.05, origPoints[0][1]]);
      }
      const origRadius = getBrushDiameter() / 2 / (scaleInfo.origToScreenX || 1);

      pushUndoSnapshot(state);
      state.edits.push({
        id: createEditId("stroke"),
        page: pageNumber,
        kind: "STROKE",
        points: origPoints,
        radius: origRadius,
      });
      mutated = true;
    }

    resetPointer();
    if (mutated && typeof onStateMutated === "function") {
      onStateMutated();
    }
  };

  canvas.addEventListener("pointerup", (e) => finishInteraction(e, false));
  canvas.addEventListener("pointercancel", (e) => finishInteraction(e, true));
}
