/**
 * app.js
 * - #42 업로드 UI + #43 유형·개별 토글 + #44 마스킹 미리보기(PDF 페이지 이동, 좌표 스케일, 구분 표시)
 */

import {
  appState,
  getOrCreateClientId,
  isDisclaimerAccepted,
  resetWorkState,
  saveDisclaimerAccepted,
} from "./state.js";
import { prepareAnalysisPayload } from "./file-processor.js";
import { fetchMaskTypes, postDetectionJob } from "./api.js";
import {
  createMockTestSession,
  getPageDetections,
  hitTestDetection,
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

// DOM 요소 참조 모음
const els = {
  errorBanner: document.getElementById("error-banner"),
  errorTitle: document.getElementById("error-title"),
  errorMessage: document.getElementById("error-message"),

  disclaimerSection: document.getElementById("disclaimer-section"),
  chkDisclaimer: document.getElementById("chk-disclaimer"),
  btnAcceptDisclaimer: document.getElementById("btn-accept-disclaimer"),

  uploadSection: document.getElementById("upload-section"),
  lockBadge: document.getElementById("lock-badge"),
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

  btnMockPreview: document.getElementById("btn-mock-preview"),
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
  previewCanvas: document.getElementById("preview-canvas"),
  resultTypeList: document.getElementById("result-type-list"),
  btnResultSelectAll: document.getElementById("btn-result-select-all"),
  btnResultDeselectAll: document.getElementById("btn-result-deselect-all"),
  detectionItemList: document.getElementById("detection-item-list"),
  activeCountBadge: document.getElementById("active-count-badge"),

  btnHistory: document.getElementById("btn-history"),

  btnSaveResult: document.getElementById("btn-save-result"),
  storageStatusBar: document.getElementById("storage-status-bar"),
  storageStatusText: document.getElementById("storage-status-text"),
  storageProgressFill: document.getElementById("storage-progress-fill"),

  historySection: document.getElementById("history-section"),
  btnCloseHistory: document.getElementById("btn-close-history"),
  btnRefreshHistory: document.getElementById("btn-refresh-history"),
  historyCountBadge: document.getElementById("history-count-badge"),
  historyList: document.getElementById("history-list"),
};

let preparedPayload = null;
let isHoldingOriginal = false;
let typeLabelMap = {};
let previousViewBeforeHistory = "upload";

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function showError(code, message) {
  els.errorTitle.textContent = code ? `오류 (${code})` : "안내";
  els.errorMessage.textContent = message;
  els.errorBanner.classList.remove("hidden");
  els.errorBanner.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function clearError() {
  els.errorBanner.classList.add("hidden");
  els.errorMessage.textContent = "";
}

function unlockUploadSection() {
  els.uploadSection.classList.remove("is-locked");
  els.uploadSection.setAttribute("aria-disabled", "false");
  els.btnSelectFile.disabled = false;
  els.lockBadge.textContent = "동의 완료";
  els.lockBadge.classList.remove("badge--warn");
  els.lockBadge.classList.add("badge--ok");
  els.disclaimerSection.classList.add("hidden");
}

function syncUploadTypeControls() {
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

async function renderUploadMaskTypes() {
  const maskTypes = await fetchMaskTypes();
  appState.maskTypesMeta = maskTypes;
  typeLabelMap = {};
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

/**
 * PDF 멀티 페이지 이동 컨트롤 UI 갱신 (#44)
 */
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

/**
 * 결과 화면의 Canvas와 우측 패널(유형별 건수·토글 + 현재 페이지 개별 탐지 목록)을 최신 상태로 갱신합니다.
 */
async function refreshResultView() {
  if (!appState.job) return;

  updatePageControls();

  // 1. 미리보기 Canvas 비동기 렌더링 (이미지 또는 PDF.js 페이지)
  await renderPreviewCanvas(els.previewCanvas, appState, {
    pageNumber: appState.currentPage,
    showOriginal: isHoldingOriginal,
    typeLabels: typeLabelMap,
  });

  // 전체 문서 기준 유형별 탐지 건수 집계 (#44: 유형별 탐지 건수 표시)
  const allDetections = appState.job.detections || [];
  const countsByType = {};
  allDetections.forEach((det) => {
    countsByType[det.type] = (countsByType[det.type] || 0) + 1;
  });

  // 2. 우측 [유형별 토글 및 건수] 목록 렌더링
  els.resultTypeList.innerHTML = "";
  appState.maskTypesMeta.forEach((meta) => {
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
    checkbox.checked = appState.enabledTypes.has(meta.code);

    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        appState.enabledTypes.add(meta.code);
      } else {
        appState.enabledTypes.delete(meta.code);
      }
      allDetections.forEach((det) => {
        if (det.type === meta.code) {
          appState.toggles.delete(det.id);
        }
      });
      syncUploadTypeControls();
      refreshResultView();
    });

    const text = document.createElement("span");
    text.textContent = meta.label;

    const pill = document.createElement("span");
    pill.className = "count-pill";
    pill.textContent = `${count}건`;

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
        radio.disabled = !appState.enabledTypes.has("RRN");
        radio.addEventListener("change", () => {
          if (radio.checked) {
            appState.rrnMode = m.value;
            syncUploadTypeControls();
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

  // 3. 현재 페이지의 [탐지 결과 개별 선택] 목록 렌더링
  const pageDetections = getPageDetections(appState.job, appState.currentPage);
  els.detectionItemList.innerHTML = "";
  let activeTotal = 0;
  const seqByType = {};

  pageDetections.forEach((det) => {
    seqByType[det.type] = (seqByType[det.type] || 0) + 1;
    const active = isDetectionActive(det, appState);
    if (active) activeTotal += 1;

    const itemRow = document.createElement("div");
    itemRow.className = `detection-row ${active ? "" : "is-off"}`;

    const label = document.createElement("label");
    label.className = "checkbox-label";

    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = active;

    chk.addEventListener("change", () => {
      appState.toggles.set(det.id, chk.checked);
      refreshResultView();
    });

    const title = document.createElement("span");
    const typeName = typeLabelMap[det.type] || det.type;
    title.textContent = `${typeName} #${seqByType[det.type]}`;

    const stateTag = document.createElement("span");
    stateTag.className = "text-muted";
    stateTag.textContent = active ? "적용" : "해제";

    label.appendChild(chk);
    label.appendChild(title);
    itemRow.appendChild(label);
    itemRow.appendChild(stateTag);
    els.detectionItemList.appendChild(itemRow);
  });

  els.activeCountBadge.textContent = `${activeTotal} / ${pageDetections.length} 적용`;
}

async function openResultScreen(badgeText) {
  els.historySection.classList.add("hidden");
  els.uploadSection.classList.add("hidden");
  els.resultSection.classList.remove("hidden");
  els.resultMetaBadge.textContent = badgeText;
  resetStorageUi(els);
  await refreshResultView();
}

/**
 * 파일 선택 및 사본 생성 처리 (#42 + #44 PDF.js 로드)
 */
async function handleFileSelected(file) {
  if (!file) return;
  clearError();
  resetWorkState();
  preparedPayload = null;
  els.btnStartDetect.disabled = true;

  try {
    const payload = await prepareAnalysisPayload(file);
    appState.originalFile = file;
    appState.originalBitmap = payload.originalBitmap;
    appState.analysis = payload.analysis;
    preparedPayload = payload;

    // PDF인 경우 미리보기 렌더링을 위해 PDF.js로 원본 문서도 메모리에 로드
    if (payload.fileType === "PDF") {
      appState.pdfDoc = await loadPdfDocument(file);
    }

    els.selectedFileName.textContent = file.name;
    if (payload.fileType === "IMAGE" && payload.analysis) {
      const a = payload.analysis;
      els.selectedFileMeta.textContent =
        `이미지 (${a.originalWidth}×${a.originalHeight}px, 원본 ${formatBytes(file.size)}) → ` +
        `EXIF 제거 사본 (${a.analysisWidth}×${a.analysisHeight}px, ${formatBytes(a.copySize)})`;
    } else {
      const pages = appState.pdfDoc?.numPages ?? "?";
      els.selectedFileMeta.textContent = `PDF 문서 (${pages}페이지, ${formatBytes(file.size)}) · 원본 그대로 전송`;
    }

    els.fileSummary.classList.remove("hidden");
    els.btnStartDetect.disabled = false;
  } catch (err) {
    els.fileInput.value = "";
    els.fileSummary.classList.add("hidden");
    showError(err.code, err.message);
  }
}

function clearSelectedFile() {
  resetWorkState();
  preparedPayload = null;
  els.fileInput.value = "";
  els.fileSummary.classList.add("hidden");
  els.btnStartDetect.disabled = true;
  clearError();
}

async function handleStartDetection() {
  if (!preparedPayload) return;
  clearError();
  els.loadingOverlay.classList.remove("hidden");
  els.btnStartDetect.disabled = true;

  try {
    const jobResponse = await postDetectionJob(preparedPayload.uploadBlob);
    appState.job = jobResponse;
    appState.currentPage = 1;
    preparedPayload = null;
    await openResultScreen(`탐지 완료 (총 ${jobResponse.summary?.detected_count ?? 0}건)`);
  } catch (err) {
    els.btnStartDetect.disabled = false;
    showError(err.code, err.message);
  } finally {
    els.loadingOverlay.classList.add("hidden");
  }
}

/**
 * 로컬 Mock 데이터로 미리보기·좌표 스케일(축소 사본 -> 원본)·구분 표시 검증
 */
async function handleMockPreview() {
  clearError();
  resetWorkState();
  const { bitmap, analysis, mockJob, sampleEdits } = await createMockTestSession();
  appState.originalBitmap = bitmap;
  appState.analysis = analysis;
  appState.job = mockJob;
  appState.edits = sampleEdits;
  appState.currentPage = 1;
  await openResultScreen("Mock 미리보기 (0.5배 축소 사본 좌표 → 원본 일치 검증)");
}

async function init() {
  getOrCreateClientId();

  if (isDisclaimerAccepted()) {
    unlockUploadSection();
  } else {
    els.chkDisclaimer.addEventListener("change", () => {
      els.btnAcceptDisclaimer.disabled = !els.chkDisclaimer.checked;
    });
    els.btnAcceptDisclaimer.addEventListener("click", () => {
      saveDisclaimerAccepted();
      unlockUploadSection();
    });
  }

  await renderUploadMaskTypes();

  // 업로드 화면: 전체 선택 / 전체 해제
  els.btnSelectAllTypes.addEventListener("click", () => setAllUploadTypes(true));
  els.btnDeselectAllTypes.addEventListener("click", () => setAllUploadTypes(false));

  // 결과 화면: 전체 선택 / 전체 해제
  const setAllResultTypes = (selectAll) => {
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
  els.btnSelectFile.addEventListener("click", (e) => {
    e.stopPropagation();
    els.fileInput.click();
  });
  els.dropZone.addEventListener("click", () => {
    if (isDisclaimerAccepted()) els.fileInput.click();
  });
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

  els.btnClearFile.addEventListener("click", clearSelectedFile);
  els.btnStartDetect.addEventListener("click", handleStartDetection);
  els.btnMockPreview.addEventListener("click", handleMockPreview);

  // PDF 페이지 이동 버튼 (#44)
  els.btnPrevPage.addEventListener("click", () => {
    if (appState.currentPage > 1) {
      appState.currentPage -= 1;
      refreshResultView();
    }
  });
  els.btnNextPage.addEventListener("click", () => {
    const totalPages = appState.job?.page_count || appState.pdfDoc?.numPages || 1;
    if (appState.currentPage < totalPages) {
      appState.currentPage += 1;
      refreshResultView();
    }
  });

  // Canvas 위 탐지 영역 직접 클릭 시 개별 켜기·끄기
  els.previewCanvas.addEventListener("click", (e) => {
    if (!appState.job) return;
    const rect = els.previewCanvas.getBoundingClientRect();
    const scaleToCanvasX = els.previewCanvas.width / rect.width;
    const scaleToCanvasY = els.previewCanvas.height / rect.height;
    const canvasX = (e.clientX - rect.left) * scaleToCanvasX;
    const canvasY = (e.clientY - rect.top) * scaleToCanvasY;

    const hit = hitTestDetection(canvasX, canvasY, els.previewCanvas, appState, appState.currentPage);
    if (hit) {
      const current = isDetectionActive(hit, appState);
      appState.toggles.set(hit.id, !current);
      refreshResultView();
    }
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
  els.btnHoldOriginal.addEventListener("pointerdown", startHold);
  window.addEventListener("pointerup", endHold);
  els.btnHoldOriginal.addEventListener("pointerleave", endHold);

  // 결과 합성 및 다운로드 (#47 이미지 원본 해상도, #54 PDF 200 DPI 새 PDF 생성)
  els.btnDownloadMasked?.addEventListener("click", async () => {
    if (!appState.job) return;
    clearError();
    els.btnDownloadMasked.disabled = true;
    els.loadingOverlay.classList.remove("hidden");
    const prevLoadingText = document.getElementById("loading-text").textContent;

    try {
      document.getElementById("loading-text").textContent =
        appState.job.file_type === "PDF"
          ? "PDF 페이지를 이미지화하여 마스킹 결과를 생성하는 중입니다..."
          : "원본 해상도로 마스킹 이미지를 합성하는 중입니다...";

      await exportAndDownloadMaskedResult(appState, (pageNum, totalPages, dpi) => {
        document.getElementById("loading-text").textContent =
          `PDF 페이지 합성 중 (${pageNum} / ${totalPages} 페이지 · ${dpi} DPI)...`;
      });
    } catch (err) {
      showError("EXPORT_ERROR", err.message || "결과물 생성 중 오류가 발생했습니다.");
    } finally {
      document.getElementById("loading-text").textContent = prevLoadingText;
      els.loadingOverlay.classList.add("hidden");
      els.btnDownloadMasked.disabled = false;
    }
  });

  // 새 파일 버튼
  els.btnNewFile.addEventListener("click", () => {
    clearSelectedFile();
    els.resultSection.classList.add("hidden");
    els.uploadSection.classList.remove("hidden");
  });

  // 24시간 결과 보관 업로드 (#53: 기본 보관 안 함, 버튼 클릭 시에만 Presigned POST 업로드)
  els.btnSaveResult?.addEventListener("click", () => {
    saveMaskedResultFor24Hours(appState, els, showError);
  });

  // 작업 이력 화면 열기 / 새로고침 / 닫기 (#48)
  const openHistoryScreen = async () => {
    if (!els.historySection.classList.contains("hidden")) {
      await loadAndRenderJobHistory(els, { showError, clearError });
      return;
    }
    previousViewBeforeHistory = els.resultSection.classList.contains("hidden") ? "upload" : "result";
    els.uploadSection.classList.add("hidden");
    els.resultSection.classList.add("hidden");
    els.historySection.classList.remove("hidden");
    await loadAndRenderJobHistory(els, { showError, clearError });
  };

  els.btnHistory?.addEventListener("click", openHistoryScreen);
  els.btnRefreshHistory?.addEventListener("click", () => {
    loadAndRenderJobHistory(els, { showError, clearError });
  });
  els.btnCloseHistory?.addEventListener("click", () => {
    clearError();
    els.historySection.classList.add("hidden");
    if (previousViewBeforeHistory === "result" && appState.job) {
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
}

init();