/**
 * app.js
 * - #42 업로드 UI + #43 유형·개별 토글 + #44 마스킹 미리보기
 * - #45 반자동 보정 + #46 수동 보정·통합 Undo/Redo
 * - #47/#54 이미지·PDF 합성 다운로드 + #53 24시간 결과 보관 + #48 작업 이력·삭제 UI
 */

import {
  appState,
  getOrCreateClientId,
  isDisclaimerAccepted,
  resetWorkState,
  resolveMaskColor,
  saveDisclaimerAccepted,
} from "./state.js";
import { consumeWaybillIntent } from "./waybill.js";
import { prepareAnalysisPayload } from "./file-processor.js";
import { fetchMaskTypes, postDetectionJob } from "./api.js";
import {
  detectionGroup,
  getPageDetections,
  isDetectionActive,
  loadPdfDocument,
  renderPreviewCanvas,
} from "./mask-controller.js";
import { exportAndDownloadMaskedResult } from "./mask-exporter.js";
import {
  loadAndRenderJobHistory,
  resetStorageUi,
  saveMaskedResultFor24Hours,
} from "./storage-history.js";
import {
  attachCanvasEditor,
  canRedo,
  canUndo,
  pushUndoSnapshot,
  redoEdit,
  undoEdit,
} from "./mask-editor.js";

const els = {
  btnRetryWaybill: document.getElementById("btn-retry-waybill"),
  errorBanner: document.getElementById("error-banner"),
  errorTitle: document.getElementById("error-title"),
  errorMessage: document.getElementById("error-message"),

  disclaimerSection: document.getElementById("disclaimer-section"),
  chkDisclaimer: document.getElementById("chk-disclaimer"),
  btnAcceptDisclaimer: document.getElementById("btn-accept-disclaimer"),

  uploadSection: document.getElementById("upload-section"),
  dropZone: document.getElementById("drop-zone"),
  fileInput: document.getElementById("file-input"),
  btnSelectFile: document.getElementById("btn-select-file"),
  fileSummary: document.getElementById("file-summary"),
  selectedFileName: document.getElementById("selected-file-name"),
  selectedFileMeta: document.getElementById("selected-file-meta"),
  btnClearFile: document.getElementById("btn-clear-file"),

  btnSelectAllTypes: document.getElementById("btn-select-all-types"),
  btnDeselectAllTypes: document.getElementById("btn-deselect-all-types"),
  chkTypeRrn: document.getElementById("chk-type-rrn"),
  rrnModeGroup: document.getElementById("rrn-mode-group"),
  maskTypeGrid: document.getElementById("mask-type-grid"),

  typeCount: document.getElementById("type-count"),
  pickerLabel: document.getElementById("picker-label"),
  btnStartDetect: document.getElementById("btn-start-detect"),
  loadingOverlay: document.getElementById("loading-overlay"),

  resultSection: document.getElementById("result-section"),
  btnNewFile: document.getElementById("btn-new-file"),
  resultMetaBadge: document.getElementById("result-meta-badge"),
  pdfPageControls: document.getElementById("pdf-page-controls"),
  btnPrevPage: document.getElementById("btn-prev-page"),
  pageIndicator: document.getElementById("page-indicator"),
  btnNextPage: document.getElementById("btn-next-page"),
  btnHoldOriginal: document.getElementById("btn-hold-original"),
  btnDownloadMasked: document.getElementById("btn-download-masked"),
  btnSaveResult: document.getElementById("btn-save-result"),
  storageStatusBar: document.getElementById("storage-status-bar"),
  storageStatusText: document.getElementById("storage-status-text"),
  storageProgressFill: document.getElementById("storage-progress-fill"),

  btnToolSelect: document.getElementById("btn-tool-select"),
  btnToolRect: document.getElementById("btn-tool-rect"),
  btnToolBrush: document.getElementById("btn-tool-brush"),
  btnMaskColorDark: document.getElementById("btn-mask-color-dark"),
  btnMaskColorLight: document.getElementById("btn-mask-color-light"),
  brushSizeWrap: document.getElementById("brush-size-wrap"),
  inputBrushSize: document.getElementById("input-brush-size"),
  brushSizeValue: document.getElementById("brush-size-value"),
  btnToggleTextBoxes: document.getElementById("btn-toggle-textboxes"),
  btnZoomOut: document.getElementById("btn-zoom-out"),
  btnZoomReset: document.getElementById("btn-zoom-reset"),
  btnZoomIn: document.getElementById("btn-zoom-in"),
  btnUndo: document.getElementById("btn-undo"),
  btnRedo: document.getElementById("btn-redo"),

  canvasViewport: document.getElementById("canvas-viewport"),
  previewCanvas: document.getElementById("preview-canvas"),
  canvasHint: document.querySelector(".canvas-hint"),
  resultTypeList: document.getElementById("result-type-list"),
  btnResultSelectAll: document.getElementById("btn-result-select-all"),
  btnResultDeselectAll: document.getElementById("btn-result-deselect-all"),
  detectionItemList: document.getElementById("detection-item-list"),
  activeCountBadge: document.getElementById("active-count-badge"),

  aboutLink: document.getElementById("about-link"),
  btnHistory: document.getElementById("btn-history"),
  historySection: document.getElementById("history-section"),
  btnCloseHistory: document.getElementById("btn-close-history"),
  btnRefreshHistory: document.getElementById("btn-refresh-history"),
  historyCountBadge: document.getElementById("history-count-badge"),
  historyList: document.getElementById("history-list"),
};

let preparedPayload = null;
let selectionVersion = 0;
let isHoldingOriginal = false;
let typeLabelMap = {};
let previousViewBeforeHistory = "upload";
let activeTool = "select"; // "select" | "rect" | "brush"
let brushDiameter = 18;
let showTextBoxes = false;
const ZOOM_STEPS = [1, 1.25, 1.5, 2, 2.5];
let zoomIndex = 0;

const TOOL_HINTS = {
  select: "탐지된 영역을 눌러 가림을 바꾸세요. 일반 글자는 '글자 표시'를 켜서 선택할 수 있습니다.",
  selectText: "점선 글자를 누르거나 드래그해 추가로 가릴 수 있습니다.",
  rect: "드래그한 영역을 사각형으로 가립니다.",
  brush: "가릴 부분을 문질러 칠하세요.",
};

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function localizeErrorMessage(message) {
  const raw = String(message || "").trim();
  if (!raw || raw === "Failed to fetch") {
    return "서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.";
  }
  if (/invalid pdf structure/i.test(raw)) {
    return "손상되었거나 올바르지 않은 PDF 파일입니다. 다른 파일로 다시 시도해 주세요.";
  }
  if (/password/i.test(raw)) {
    return "암호가 설정된 PDF 파일은 처리할 수 없습니다. 암호를 해제한 뒤 업로드해 주세요.";
  }
  return raw;
}

function showError(code, message) {
  els.errorBanner.dataset.code = code || "";
  els.errorTitle.textContent = "확인이 필요합니다";
  els.errorMessage.textContent = localizeErrorMessage(message);
  els.errorBanner.classList.remove("hidden");
  els.errorBanner.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function setLoading(busy) {
  els.loadingOverlay.classList.toggle("hidden", !busy);
  document.querySelector("main").inert = busy;
  document.querySelector("header").inert = busy;
}

function clearError() {
  els.btnRetryWaybill.classList.add("hidden");
  els.errorBanner.classList.add("hidden");
  els.errorMessage.textContent = "";
}

function unlockUploadSection() {
  els.uploadSection.inert = false;
  els.btnSelectFile.disabled = false;
  els.pickerLabel.textContent = "파일 찾기";
  els.disclaimerSection.classList.add("hidden");
  if (document.activeElement === document.body) els.btnSelectFile.focus({ preventScroll: true });
}

function syncUploadTypeControls() {
  const count = appState.enabledTypes.size;
  els.typeCount.textContent = count + "개";
  document.getElementById("mask-warning").classList.toggle("hidden", count > 0);
  els.btnSelectAllTypes.disabled = count === appState.maskTypesMeta.length;
  els.btnDeselectAllTypes.disabled = count === 0;
  const rrnEnabled = appState.enabledTypes.has("RRN");
  els.chkTypeRrn.checked = rrnEnabled;
  els.rrnModeGroup.querySelectorAll("input").forEach((radio) => {
    radio.disabled = !rrnEnabled;
    radio.checked = radio.value === appState.rrnMode;
  });

  els.maskTypeGrid.querySelectorAll('input[type="checkbox"]').forEach((chk) => {
    chk.checked = appState.enabledTypes.has(chk.value);
  });
}

function syncTextBoxToggleUi() {
  const isTextSelectActive = showTextBoxes && activeTool === "select";
  if (els.btnToggleTextBoxes) {
    els.btnToggleTextBoxes.classList.toggle("is-active", isTextSelectActive);
    els.btnToggleTextBoxes.setAttribute("aria-pressed", String(isTextSelectActive));
  }
  els.previewCanvas.classList.toggle("allow-text-select", isTextSelectActive);
  if (els.canvasHint) {
    els.canvasHint.textContent =
      activeTool === "select"
        ? (isTextSelectActive ? TOOL_HINTS.selectText : TOOL_HINTS.select)
        : (TOOL_HINTS[activeTool] || TOOL_HINTS.select);
  }
}

function applyCanvasZoom(preserveCenter = false) {
  const canvas = els.previewCanvas;
  const vp = els.canvasViewport;
  const zoom = ZOOM_STEPS[zoomIndex] || 1;

  if (els.btnZoomReset) els.btnZoomReset.textContent = `${Math.round(zoom * 100)}%`;
  if (els.btnZoomOut) els.btnZoomOut.disabled = zoomIndex <= 0;
  if (els.btnZoomIn) els.btnZoomIn.disabled = zoomIndex >= ZOOM_STEPS.length - 1;

  const baseLogicalW = Number(canvas.dataset.baseWidth) || canvas.width;
  const baseLogicalH = Number(canvas.dataset.baseHeight) || canvas.height;
  if (!baseLogicalW || !baseLogicalH) return;

  const prevRect = preserveCenter && vp ? canvas.getBoundingClientRect() : null;
  const centerXRatio =
    prevRect && prevRect.width ? (vp.scrollLeft + vp.clientWidth / 2) / prevRect.width : 0.5;
  const centerYRatio =
    prevRect && prevRect.height ? (vp.scrollTop + vp.clientHeight / 2) / prevRect.height : 0.5;

  if (zoom <= 1) {
    canvas.classList.remove("is-zoomed");
    canvas.style.width = "";
    canvas.style.height = "";
    if (vp) vp.scrollTo(0, 0);
  } else {
    const availW = Math.max(240, (vp?.clientWidth || 760) - 8);
    const maxH = Math.max(360, window.innerHeight - 330);
    const fitScale = Math.min(availW / baseLogicalW, maxH / baseLogicalH, 1);
    const baseW = baseLogicalW * fitScale;
    const baseH = baseLogicalH * fitScale;
    canvas.classList.add("is-zoomed");
    canvas.style.width = `${Math.round(baseW * zoom)}px`;
    canvas.style.height = `${Math.round(baseH * zoom)}px`;

    if (preserveCenter && vp) {
      const nextRect = canvas.getBoundingClientRect();
      vp.scrollLeft = Math.max(0, centerXRatio * nextRect.width - vp.clientWidth / 2);
      vp.scrollTop = Math.max(0, centerYRatio * nextRect.height - vp.clientHeight / 2);
    }
  }
}

function setActiveTool(tool) {
  activeTool = tool;
  [els.btnToolSelect, els.btnToolRect, els.btnToolBrush].forEach((btn) => {
    if (!btn) return;
    btn.setAttribute("aria-pressed", String(btn.dataset.tool === tool));
    btn.classList.toggle("is-active", btn.dataset.tool === tool);
  });

  els.brushSizeWrap?.classList.toggle("hidden", tool !== "brush");
  els.previewCanvas.classList.remove("tool-select", "tool-rect", "tool-brush");
  els.previewCanvas.classList.add(`tool-${tool}`);
  syncTextBoxToggleUi();

  if (appState.job) return refreshResultView();
}

function updateUndoRedoButtons() {
  if (els.btnUndo) els.btnUndo.disabled = !canUndo(appState);
  if (els.btnRedo) els.btnRedo.disabled = !canRedo(appState);
}

async function renderUploadMaskTypes() {
  const maskTypes = await fetchMaskTypes();
  appState.maskTypesMeta = maskTypes;
  typeLabelMap = { QR: "QR 코드", BARCODE: "바코드" };
  appState.enabledTypes.clear();

  els.maskTypeGrid.innerHTML = "";

  maskTypes.forEach((item) => {
    typeLabelMap[item.code] = item.label;
    if (item.default_selected) {
      appState.enabledTypes.add(item.code);
    }

    if (item.code === "RRN") return;

    const wrapper = document.createElement("div");
    wrapper.className = "type-item";

    const label = document.createElement("label");
    label.className = "checkbox-label";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = item.code;
    checkbox.checked = Boolean(item.default_selected);

    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        appState.enabledTypes.add(item.code);
      } else {
        appState.enabledTypes.delete(item.code);
      }
      syncUploadTypeControls();
    });

    const span = document.createElement("span");
    span.textContent = item.label;

    label.appendChild(checkbox);
    label.appendChild(span);
    wrapper.appendChild(label);
    els.maskTypeGrid.appendChild(wrapper);
  });

  syncUploadTypeControls();
}

function setAllUploadTypes(selectAll) {
  appState.enabledTypes.clear();
  if (selectAll) {
    appState.maskTypesMeta.forEach((item) => appState.enabledTypes.add(item.code));
  }
  syncUploadTypeControls();
}

function updatePageControls() {
  const totalPages = appState.job?.page_count || appState.pdfDoc?.numPages || 1;
  if (appState.job?.file_type === "PDF" && totalPages > 1) {
    els.pdfPageControls.classList.remove("hidden");
    els.pageIndicator.textContent = `${appState.currentPage} / ${totalPages} 페이지`;
    els.btnPrevPage.disabled = appState.currentPage <= 1;
    els.btnNextPage.disabled = appState.currentPage >= totalPages;
  } else {
    els.pdfPageControls.classList.add("hidden");
  }
}

// Presets add masks on the current page without resetting other pages or manual edits.
const presets = {
  ID: ["신분증", "NAME RRN LICENSE BIRTH_DATE ADDRESS FACE CODE"],
  FAMILY: ["가족관계증명서", "NAME RRN BIRTH_DATE ADDRESS"],
  SHIPPING: ["택배 송장", "NAME ADDRESS PHONE CODE TRACKING"],
  FINANCE: ["금융·급여", "NAME RRN ACCOUNT CARD MEMBER_ID MONEY ORGANIZATION SCHEDULE"],
  SCHOOL: ["학생·학교", "NAME FACE ORGANIZATION MEMBER_ID OCCUPATION AGE BIRTH_DATE CODE"],
  RESUME: ["블라인드 채용", "NAME FACE ORGANIZATION OCCUPATION MEMBER_ID ADDRESS AGE BIRTH_DATE BODY_INFO MONEY SCHEDULE"],
  MEDICAL: ["의료 문서", "NAME RRN BIRTH_DATE ORGANIZATION AGE BODY_INFO MEMBER_ID SCHEDULE CODE"],
  TRAVEL: ["여행·예약", "NAME SCHEDULE CODE ADDRESS MEMBER_ID"],
  LEASE: ["부동산 계약", "NAME PHONE RRN ACCOUNT ADDRESS ORGANIZATION MONEY SCHEDULE"],
};
const presetSelect = document.getElementById("document-preset");
const presetButton = document.getElementById("apply-preset");
const needsReview = (det) => det.score < 0.85;
let selectedPage = null;

function additionalMasks() {
  const types = presets[presetSelect.value]?.[1].split(" ") || [];
  return getPageDetections(appState.job, appState.currentPage)
    .filter((det) => types.includes(det.type) && !isDetectionActive(det, appState));
}

function updatePresetPanel(items) {
  const page = appState.job.pages.find((p) => p.page === appState.currentPage);
  if (page !== selectedPage) {
    selectedPage = page;
    presetSelect.replaceChildren(new Option("문서 종류 선택", ""));
    for (const [key, [label]] of Object.entries(presets)) {
      presetSelect.add(new Option(label + (page?.preset === key ? " · 추천" : ""), key));
    }
    presetSelect.value = page?.preset || "";
  }
  const extra = additionalMasks();
  const names = [...new Set(extra.map((d) => typeLabelMap[d.type] || d.type))];
  presetButton.disabled = !extra.length;
  document.getElementById("preset-info").textContent = !presetSelect.value
    ? "기존 선택은 유지됩니다."
    : extra.length
      ? names.join(", ") + " · " + extra.length + "건 추가 가능"
      : "추가로 가릴 탐지 항목이 없습니다.";
  const count = items.filter(needsReview).length;
  const warnings = [];
  if (count) warnings.push("항목별 목록에서 확인 필요 " + count + "건을 검토하세요.");
  if (presetSelect.value === "MEDICAL") warnings.push("진단명과 환자번호는 직접 확인하세요.");
  if (presetSelect.value === "TRAVEL") warnings.push("예약번호와 좌석은 직접 확인하세요.");
  if (presetSelect.value === "SHIPPING") warnings.push("송장번호와 상세주소 누락을 확인하세요.");
  document.getElementById("review-warning").textContent = warnings.join(" ");
}
presetSelect.addEventListener("change", () => updatePresetPanel(getPageDetections(appState.job, appState.currentPage)));
presetButton.addEventListener("click", () => {
  const extra = additionalMasks();
  if (!extra.length) return;
  pushUndoSnapshot(appState);
  extra.forEach((det) => appState.toggles.set(det.id, true));
  refreshResultView();
});

async function refreshResultView({ preserveFrame = false } = {}) {
  if (!appState.job) return;

  updatePageControls();
  updateUndoRedoButtons();
  syncUploadTypeControls();

  const rendered = await renderPreviewCanvas(els.previewCanvas, appState, {
    pageNumber: appState.currentPage,
    showOriginal: isHoldingOriginal,
    typeLabels: typeLabelMap,
    showTextBoxes: showTextBoxes && activeTool === "select",
    renderScale: ZOOM_STEPS[zoomIndex] || 1,
    preserveFrame,
  });
  if (!rendered || !appState.job) return;
  applyCanvasZoom(false);

  const allDetections = appState.job.detections || [];
  const countsByType = {};
  const activeByType = {};
  allDetections.forEach((det) => {
    const group = detectionGroup(det);
    if (isDetectionActive(det, appState)) activeByType[group] = (activeByType[group] || 0) + 1;
    countsByType[group] = (countsByType[group] || 0) + 1;
  });

  const focused = document.activeElement;
  const focusKey = focused.closest(".editor-sidebar") ? focused.dataset.focusKey : null;
  els.resultTypeList.textContent = allDetections.length ? "" : "탐지된 정보가 없습니다. 사각형이나 브러시로 직접 가릴 수 있습니다.";
  els.btnResultSelectAll.disabled = allDetections.every((det) => isDetectionActive(det, appState));
  els.btnResultDeselectAll.disabled = !allDetections.some((det) => isDetectionActive(det, appState));
  const resultTypes = appState.maskTypesMeta.flatMap((meta) => {
    if (meta.code !== "CODE") return [meta];
    return [meta, { code: "QR", label: typeLabelMap.QR }, { code: "BARCODE", label: typeLabelMap.BARCODE }];
  });
  resultTypes.forEach((meta) => {
    const count = countsByType[meta.code] || 0;
    if (count === 0) return;

    const row = document.createElement("div");
    row.className = "result-type-row";

    const mainLine = document.createElement("div");
    mainLine.className = "result-type-row__main";

    const label = document.createElement("label");
    label.className = "checkbox-label";

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    const activeCount = activeByType[meta.code] || 0;
    checkbox.dataset.focusKey = "type-" + meta.code;
    checkbox.checked = activeCount === count;
    checkbox.indeterminate = activeCount > 0 && activeCount < count;

    checkbox.addEventListener("change", () => {
      pushUndoSnapshot(appState);
      const subtype = meta.code === "QR" || meta.code === "BARCODE";
      if (!subtype) {
        if (checkbox.checked) appState.enabledTypes.add(meta.code);
        else appState.enabledTypes.delete(meta.code);
      }
      allDetections.forEach((det) => {
        if (detectionGroup(det) !== meta.code) return;
        if (subtype) appState.toggles.set(det.id, checkbox.checked);
        else appState.toggles.delete(det.id);
      });
      refreshResultView();
    });

    const text = document.createElement("span");
    text.textContent = meta.label;

    const pill = document.createElement("span");
    pill.className = "count-pill";
    pill.textContent = `${activeCount} / ${count}`;

    label.appendChild(checkbox);
    label.appendChild(text);
    mainLine.appendChild(label);
    mainLine.appendChild(pill);
    row.appendChild(mainLine);

    if (meta.code === "RRN") {
      const sub = document.createElement("div");
      sub.className = "result-rrn-sub";

      [
        { value: "BACK_ONLY", label: "뒷자리만" },
        { value: "FULL", label: "전체" },
      ].forEach((m) => {
        const rLabel = document.createElement("label");
        rLabel.className = "radio-label";
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = "resultRrnMode";
        radio.value = m.value;
        radio.checked = appState.rrnMode === m.value;
        radio.dataset.focusKey = "rrn-" + m.value;
        radio.disabled = activeCount === 0;
        radio.addEventListener("change", () => {
          if (radio.checked) {
            pushUndoSnapshot(appState);
            appState.rrnMode = m.value;
            refreshResultView();
          }
        });
        const rSpan = document.createElement("span");
        rSpan.textContent = m.label;
        rLabel.appendChild(radio);
        rLabel.appendChild(rSpan);
        sub.appendChild(rLabel);
      });
      row.appendChild(sub);
    }

    els.resultTypeList.appendChild(row);
  });

  const pageDetections = getPageDetections(appState.job, appState.currentPage);
  updatePresetPanel(pageDetections);
  els.detectionItemList.textContent = pageDetections.length ? "" : "이 페이지에서 찾은 정보가 없습니다.";
  let activeTotal = 0;
  const seqByType = {};

  pageDetections.forEach((det) => {
    const group = detectionGroup(det);
    seqByType[group] = (seqByType[group] || 0) + 1;
    const active = isDetectionActive(det, appState);
    if (active) activeTotal += 1;

    const itemRow = document.createElement("div");
    itemRow.className = `detection-row ${active ? "" : "is-off"}`;

    const label = document.createElement("label");
    label.className = "checkbox-label";

    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.dataset.focusKey = "item-" + det.id;
    chk.checked = active;

    chk.addEventListener("change", () => {
      pushUndoSnapshot(appState);
      appState.toggles.set(det.id, chk.checked);
      refreshResultView();
    });

    const title = document.createElement("span");
    const typeName = typeLabelMap[group] || group;
    title.textContent = `${typeName} #${seqByType[group]}`;

    const stateTag = document.createElement("span");
    stateTag.className = "text-muted";
    stateTag.textContent = active ? "적용" : "해제";

    if (needsReview(det)) {
      itemRow.classList.add("needs-review");
      stateTag.classList.add("review-label");
      stateTag.textContent = "확인 필요 · " + stateTag.textContent;
    }
    label.appendChild(chk);
    label.appendChild(title);
    itemRow.appendChild(label);
    itemRow.appendChild(stateTag);
    els.detectionItemList.appendChild(itemRow);
  });

  if (focusKey) {
    document.querySelector(`[data-focus-key="${CSS.escape(focusKey)}"]`)?.focus({ preventScroll: true });
  }
  els.activeCountBadge.textContent = `${activeTotal} / ${pageDetections.length} 적용`;
}

async function openResultScreen(badgeText) {
  els.historySection.classList.add("hidden");
  els.uploadSection.classList.add("hidden");
  els.resultSection.classList.remove("hidden");
  els.resultMetaBadge.textContent = badgeText;
  document.querySelector('.panel-switch [data-panel="types"]').click();
  window.scrollTo(0, 0);
  showTextBoxes = false;
  zoomIndex = 0;
  applyCanvasZoom(false);
  resetStorageUi(els);
  await setActiveTool("select");
}

async function handleFileSelected(file) {
  if (!file || !isDisclaimerAccepted()) return;
  clearSelectedFile();
  const version = selectionVersion;
  els.aboutLink.target = "_blank";
  els.aboutLink.setAttribute("aria-label", "서비스 소개 (새 탭)");
  els.pickerLabel.textContent = "파일 확인 중…";

  try {
    const payload = await prepareAnalysisPayload(file);
    if (version !== selectionVersion) {
      payload.originalBitmap?.close();
      return;
    }
    const pdfDoc = payload.fileType === "PDF" ? await loadPdfDocument(file) : null;
    if (version !== selectionVersion) {
      await pdfDoc?.destroy();
      return;
    }
    appState.pdfDoc = pdfDoc;
    appState.originalFile = file;
    appState.originalBitmap = payload.originalBitmap;
    appState.analysis = payload.analysis;
    preparedPayload = payload;

    els.selectedFileName.textContent = file.name;
    if (payload.fileType === "IMAGE" && payload.analysis) {
      const a = payload.analysis;
      els.selectedFileMeta.textContent = `${a.originalWidth} × ${a.originalHeight}px · ${formatBytes(file.size)}`;
    } else {
      els.selectedFileMeta.textContent = `PDF · ${pdfDoc.numPages}페이지 · ${formatBytes(file.size)}`;
    }

    els.pickerLabel.textContent = "파일 변경";
    els.fileSummary.classList.remove("hidden");
    els.btnStartDetect.disabled = false;
  } catch (err) {
    if (version !== selectionVersion) return;
    clearSelectedFile();
    showError(err.code, err.message);
  }
}

function clearSelectedFile() {
  selectedPage = null;
  selectionVersion++;
  els.aboutLink.removeAttribute("target");
  els.aboutLink.removeAttribute("aria-label");
  els.pickerLabel.textContent = "파일 찾기";
  resetWorkState();
  showTextBoxes = false;
  zoomIndex = 0;
  delete els.previewCanvas.dataset.baseWidth;
  delete els.previewCanvas.dataset.baseHeight;
  els.previewCanvas.width = 0;
  els.previewCanvas.height = 0;
  applyCanvasZoom(false);
  syncTextBoxToggleUi();
  els.selectedFileName.textContent = "";
  els.selectedFileMeta.textContent = "";
  isHoldingOriginal = false;
  preparedPayload = null;
  els.fileInput.value = "";
  els.fileSummary.classList.add("hidden");
  els.btnStartDetect.disabled = true;
  clearError();
}

async function handleStartDetection() {
  if (!preparedPayload || els.btnStartDetect.disabled) return;
  clearError();
  setLoading(true);
  els.btnStartDetect.disabled = true;

  try {
    const jobResponse = await postDetectionJob(preparedPayload.uploadBlob);
    appState.job = jobResponse;
    appState.currentPage = 1;
    preparedPayload = null;
    await openResultScreen(`${jobResponse.summary?.detected_count ?? jobResponse.detections?.length ?? 0}건 탐지`);
  } catch (err) {
    els.btnStartDetect.disabled = false;
    showError(err.code, err.message);
  } finally {
    setLoading(false);
  }
}

async function tryWaybill() {
  if (!isDisclaimerAccepted()) return;
  clearError();
  setLoading(true);
  try {
    const response = await fetch("./waybill.png", { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw new Error("waybill unavailable");
    const file = new File([await response.blob()], "가상 택배 송장.png", { type: "image/png" });
    await handleFileSelected(file);
    if (!preparedPayload) throw new Error("invalid waybill");
    // Use the regular detector, including its error UI and manual retry button.
    await handleStartDetection();
  } catch {
    showError("WAYBILL_ERROR", "가상 송장을 불러오지 못했습니다. 다시 시도하거나 내 파일을 선택하세요.");
    els.btnRetryWaybill.classList.remove("hidden");
  } finally {
    setLoading(false);
  }
}

async function init() {
  getOrCreateClientId();
  els.uploadSection.inert = true;
  let uploadReady = false;
  let pendingWaybill = consumeWaybillIntent();
  if (pendingWaybill) els.btnAcceptDisclaimer.textContent = "동의하고 가상 송장 분석하기";
  els.btnRetryWaybill.addEventListener("click", tryWaybill);

  const prepareUpload = () => {
    unlockUploadSection();
    if (pendingWaybill) {
      pendingWaybill = false;
      tryWaybill();
    }
  };
  const onConsentAccepted = () => {
    els.uploadSection.classList.remove("hidden");
    if (uploadReady) {
      prepareUpload();
    } else {
      els.disclaimerSection.classList.add("hidden");
      els.pickerLabel.textContent = "준비 중…";
      if (pendingWaybill) setLoading(true);
    }
  };

  if (isDisclaimerAccepted()) {
    onConsentAccepted();
  } else {
    els.chkDisclaimer.addEventListener("change", () => {
      els.btnAcceptDisclaimer.disabled = !els.chkDisclaimer.checked;
    });
    els.btnAcceptDisclaimer.addEventListener("click", () => {
      saveDisclaimerAccepted();
      onConsentAccepted();
      window.scrollTo(0, 0);
    });
  }

  const sidebar = document.querySelector(".editor-sidebar");
  const switches = sidebar.querySelectorAll(".panel-switch button");
  switches.forEach((button) => button.addEventListener("click", () => {
    sidebar.dataset.panel = button.dataset.panel;
    switches.forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
  }));

  // 업로드 화면: 전체 선택 / 전체 해제
  els.btnSelectAllTypes.addEventListener("click", () => setAllUploadTypes(true));
  els.btnDeselectAllTypes.addEventListener("click", () => setAllUploadTypes(false));

  // 결과 화면: 전체 선택 / 전체 해제 (통합 Undo 포함)
  const setAllResultTypes = (selectAll) => {
    pushUndoSnapshot(appState);
    setAllUploadTypes(selectAll);
    appState.toggles.clear();
    refreshResultView();
  };
  els.btnResultSelectAll?.addEventListener("click", () => setAllResultTypes(true));
  els.btnResultDeselectAll?.addEventListener("click", () => setAllResultTypes(false));

  // 주민등록번호 체크박스 및 모드
  els.chkTypeRrn.addEventListener("change", () => {
    if (els.chkTypeRrn.checked) {
      appState.enabledTypes.add("RRN");
    } else {
      appState.enabledTypes.delete("RRN");
    }
    syncUploadTypeControls();
  });

  els.rrnModeGroup.querySelectorAll("input").forEach((radio) => {
    radio.addEventListener("change", () => {
      if (radio.checked) {
        appState.rrnMode = radio.value;
      }
    });
  });

  // 파일 선택 & 드래그 앤 드롭
  els.btnSelectFile.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", (e) => handleFileSelected(e.target.files?.[0]));
  els.dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (isDisclaimerAccepted()) els.dropZone.classList.add("is-dragover");
  });
  els.dropZone.addEventListener("dragleave", () => els.dropZone.classList.remove("is-dragover"));
  els.dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    els.dropZone.classList.remove("is-dragover");
    if (isDisclaimerAccepted()) handleFileSelected(e.dataTransfer?.files?.[0]);
  });

  els.btnClearFile.addEventListener("click", () => {
    clearSelectedFile();
    els.btnSelectFile.focus();
  });
  els.btnStartDetect.addEventListener("click", handleStartDetection);

  // PDF 페이지 이동 버튼 (#44)
  els.btnPrevPage.addEventListener("click", () => {
    if (appState.currentPage > 1) {
      appState.currentPage -= 1;
      els.canvasViewport?.scrollTo(0, 0);
      refreshResultView();
    }
  });
  els.btnNextPage.addEventListener("click", () => {
    const totalPages = appState.job?.page_count || appState.pdfDoc?.numPages || 1;
    if (appState.currentPage < totalPages) {
      appState.currentPage += 1;
      els.canvasViewport?.scrollTo(0, 0);
      refreshResultView();
    }
  });

  // 보정 도구 선택 및 브러시 굵기 조절 (#45, #46)
  els.btnToolSelect?.addEventListener("click", () => setActiveTool("select"));
  els.btnToolRect?.addEventListener("click", () => setActiveTool("rect"));
  els.btnToolBrush?.addEventListener("click", () => setActiveTool("brush"));

  // 일반 글자 점선 박스 표시 토글 (기본 숨김)
  els.btnToggleTextBoxes?.addEventListener("click", () => {
    if (activeTool !== "select") {
      showTextBoxes = true;
      setActiveTool("select");
      return;
    }
    showTextBoxes = !showTextBoxes;
    syncTextBoxToggleUi();
    if (appState.job) refreshResultView();
  });

  // 미리보기 확대 / 축소 / 원래 크기 버튼
  els.btnZoomIn?.addEventListener("click", () => {
    if (zoomIndex < ZOOM_STEPS.length - 1) {
      zoomIndex += 1;
      applyCanvasZoom(true);
      if (appState.job) refreshResultView({ preserveFrame: true });
    }
  });
  els.btnZoomOut?.addEventListener("click", () => {
    if (zoomIndex > 0) {
      zoomIndex -= 1;
      applyCanvasZoom(true);
      if (appState.job) refreshResultView({ preserveFrame: true });
    }
  });
  els.btnZoomReset?.addEventListener("click", () => {
    if (zoomIndex !== 0) {
      zoomIndex = 0;
      applyCanvasZoom(false);
      if (appState.job) refreshResultView({ preserveFrame: true });
    }
  });
  window.addEventListener("resize", () => {
    if (appState.job) applyCanvasZoom(false);
  });

  // 마스킹 색상 2종(짙은 차콜 / 밝은 회색, 불투명도 100% 고정) 전환
  const maskColorButtons = [els.btnMaskColorDark, els.btnMaskColorLight].filter(Boolean);
  const syncMaskColorButtons = () => {
    const activeColor = resolveMaskColor(appState.maskColor);
    maskColorButtons.forEach((btn) => {
      const isSelected = btn.dataset.maskColor === activeColor;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-pressed", String(isSelected));
    });
  };
  maskColorButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      appState.maskColor = resolveMaskColor(btn.dataset.maskColor);
      syncMaskColorButtons();
      if (appState.job) refreshResultView();
    });
  });
  syncMaskColorButtons();

  els.inputBrushSize?.addEventListener("input", () => {
    brushDiameter = Number(els.inputBrushSize.value) || 18;
    if (els.brushSizeValue) {
      els.brushSizeValue.textContent = `${brushDiameter}px`;
    }
  });

  // 통합 Undo / Redo 버튼 및 단축키 (Ctrl+Z, Ctrl+Y, Ctrl+Shift+Z) (#46)
  const triggerUndo = () => {
    if (undoEdit(appState)) refreshResultView();
  };
  const triggerRedo = () => {
    if (redoEdit(appState)) refreshResultView();
  };
  els.btnUndo?.addEventListener("click", triggerUndo);
  els.btnRedo?.addEventListener("click", triggerRedo);

  window.addEventListener("keydown", (e) => {
    if (els.resultSection.classList.contains("hidden") || !els.loadingOverlay.classList.contains("hidden")
      || els.btnUndo.closest("[inert]")) return;
    if (!(e.ctrlKey || e.metaKey)) return;
    const key = e.key.toLowerCase();
    if (key === "z" && !e.shiftKey) {
      e.preventDefault();
      triggerUndo();
    } else if (key === "y" || (key === "z" && e.shiftKey)) {
      e.preventDefault();
      triggerRedo();
    }
  });

  // Canvas 포인터 기반 반자동·수동 보정 엔진 연결 (#45, #46)
  attachCanvasEditor({
    canvas: els.previewCanvas,
    state: appState,
    getTool: () => activeTool,
    getBrushDiameter: () => brushDiameter,
    isTextBoxSelectionEnabled: () => showTextBoxes && activeTool === "select",
    onStateMutated: () => {
      refreshResultView();
    },
  });

  // "원본 보기" 누르고 있는 동안만 채우기 끄기 (#44)
  const startHold = () => {
    isHoldingOriginal = true;
    refreshResultView();
  };
  const endHold = () => {
    if (!isHoldingOriginal) return;
    isHoldingOriginal = false;
    refreshResultView();
  };
  els.btnHoldOriginal.addEventListener("keydown", (event) => {
    if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      if (!event.repeat) startHold();
    }
  });
  els.btnHoldOriginal.addEventListener("keyup", (event) => {
    if (event.key === " " || event.key === "Enter") endHold();
  });
  els.btnHoldOriginal.addEventListener("blur", endHold);
  els.btnHoldOriginal.addEventListener("pointerdown", startHold);
  window.addEventListener("pointerup", endHold);
  window.addEventListener("pointercancel", endHold);
  window.addEventListener("blur", endHold);
  els.btnHoldOriginal.addEventListener("pointerleave", endHold);

  // 결과 합성 및 다운로드 (#47, #54)
  els.btnDownloadMasked?.addEventListener("click", async () => {
    if (!appState.job) return;
    clearError();
    els.btnDownloadMasked.disabled = true;
    setLoading(true);
    const loadingTextEl = document.getElementById("loading-text");
    const prevLoadingText = loadingTextEl.textContent;

    try {
      loadingTextEl.textContent =
        appState.job.file_type === "PDF"
          ? "PDF를 만들고 있습니다…"
          : "이미지를 만들고 있습니다…";

      await exportAndDownloadMaskedResult(appState, (pageNum, totalPages) => {
        loadingTextEl.textContent = `PDF 만드는 중 · ${pageNum} / ${totalPages}페이지`;
      });
    } catch (err) {
      showError("EXPORT_ERROR", err.message || "결과물 생성 중 오류가 발생했습니다.");
    } finally {
      loadingTextEl.textContent = prevLoadingText;
      setLoading(false);
      els.btnDownloadMasked.disabled = false;
    }
  });

  // 24시간 결과 보관 업로드 (#53)
  els.btnSaveResult?.addEventListener("click", async () => {
    clearError();
    const layout = els.resultSection.querySelector(".editor-layout");
    const tools = document.getElementById("edit-toolbar");
    const toolbar = els.resultSection.querySelector(".editor-toolbar");
    const controls = [layout, tools, toolbar, els.btnHistory];
    controls.forEach((control) => (control.inert = true));
    try {
      await saveMaskedResultFor24Hours(appState, els);
    } finally {
      controls.forEach((control) => (control.inert = false));
    }
  });

  // 새 파일 버튼
  els.btnNewFile.addEventListener("click", () => {
    clearSelectedFile();
    els.resultSection.classList.add("hidden");
    els.uploadSection.classList.remove("hidden");
    els.btnSelectFile.focus();
  });

  // 작업 이력 화면 열기 / 새로고침 / 닫기 (#48)
  const openHistoryScreen = async () => {
    els.btnHistory.classList.add("hidden");
    els.disclaimerSection.classList.add("hidden");
    previousViewBeforeHistory = els.resultSection.classList.contains("hidden") ? "upload" : "result";
    els.uploadSection.classList.add("hidden");
    els.resultSection.classList.add("hidden");
    els.historySection.classList.remove("hidden");
    els.btnCloseHistory.focus();
    await loadAndRenderJobHistory(els, { showError, clearError });
  };

  els.btnHistory?.addEventListener("click", openHistoryScreen);
  els.btnRefreshHistory?.addEventListener("click", () => {
    loadAndRenderJobHistory(els, { showError, clearError });
  });
  els.btnCloseHistory?.addEventListener("click", () => {
    clearError();
    els.historySection.classList.add("hidden");
    els.btnHistory.classList.remove("hidden");
    els.btnHistory.focus();
    if (!isDisclaimerAccepted()) {
      els.disclaimerSection.classList.remove("hidden");
    } else if (previousViewBeforeHistory === "result" && appState.job) {
      els.resultSection.classList.remove("hidden");
    } else {
      els.uploadSection.classList.remove("hidden");
    }
  });

  window.addEventListener("beforeunload", (e) => {
    if (appState.originalFile || appState.job) {
      e.preventDefault();
    }
  });

  await renderUploadMaskTypes();
  uploadReady = true;
  if (isDisclaimerAccepted()) prepareUpload();
}

init();