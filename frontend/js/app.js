/**
 * app.js
 * - #42 업로드 UI + #43 마스킹 유형 선택과 토글(결과 화면 즉시 반영) 통합 컨트롤러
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
  renderPreviewCanvas,
} from "./mask-controller.js";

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
  btnHoldOriginal: document.getElementById("btn-hold-original"),
  previewCanvas: document.getElementById("preview-canvas"),
  resultTypeList: document.getElementById("result-type-list"),
  btnResultSelectAll: document.getElementById("btn-result-select-all"),
  btnResultDeselectAll: document.getElementById("btn-result-deselect-all"),
  detectionItemList: document.getElementById("detection-item-list"),
  activeCountBadge: document.getElementById("active-count-badge"),

  btnHistory: document.getElementById("btn-history"),
};

// 현재 선택되어 분석 준비가 끝난 사본 페이로드
let preparedPayload = null;
// "원본 보기" 버튼을 누르고 있는지 여부
let isHoldingOriginal = false;
// 유형 코드 -> 한국어 라벨 조회용 맵
let typeLabelMap = {};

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

/**
 * 업로드 화면의 모든 유형 체크박스와 주민번호 라디오 UI를 appState와 동기화합니다.
 */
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

/**
 * GET /api/v1/mask-types 결과를 바탕으로 업로드 화면의 마스킹 유형 체크박스를 렌더링합니다.
 */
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

    // RRN은 상단 전용 박스(뒷자리만/전체 옵션 포함)에서 제어하므로 그리드에는 제외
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

/**
 * 업로드 화면의 [전체 선택] / [전체 해제] 동작 처리 (#43)
 */
function setAllUploadTypes(selectAll) {
  appState.enabledTypes.clear();
  if (selectAll) {
    appState.maskTypesMeta.forEach((item) => appState.enabledTypes.add(item.code));
  }
  syncUploadTypeControls();
}

/**
 * 결과 화면의 Canvas와 우측 패널(유형별 토글 + 개별 탐지 목록)을 최신 상태로 다시 그립니다.
 * - 서버 요청 없이 브라우저 메모리에서만 즉시 반영됩니다.
 */
function refreshResultView() {
  if (!appState.job) return;

  // 1. 미리보기 Canvas 다시 그리기
  renderPreviewCanvas(els.previewCanvas, appState, {
    pageNumber: 1,
    showOriginal: isHoldingOriginal,
    typeLabels: typeLabelMap,
  });

  const detections = getPageDetections(appState.job, 1);

  // 유형별 탐지 건수 집계
  const countsByType = {};
  detections.forEach((det) => {
    countsByType[det.type] = (countsByType[det.type] || 0) + 1;
  });

  // 2. 우측 [유형별 토글] 목록 렌더링
  els.resultTypeList.innerHTML = "";
  appState.maskTypesMeta.forEach((meta) => {
    const count = countsByType[meta.code] || 0;
    // 현재 문서에서 1건 이상 탐지된 유형만 우선 표시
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

    // 유형 토글 시: 네트워크 요청 없이 해당 유형의 개별 오버라이드를 정리하고 즉시 재렌더링
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        appState.enabledTypes.add(meta.code);
      } else {
        appState.enabledTypes.delete(meta.code);
      }
      // 유형 전체를 켜고 끌 때는 해당 유형에 걸려있던 개별 오버라이드를 초기화해 직관적으로 반영
      detections.forEach((det) => {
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

    // 주민등록번호(RRN)인 경우 결과 화면에서도 즉시 [뒷자리만 / 전체] 전환 가능 (#43)
    if (meta.code === "RRN") {
      const sub = document.createElement("div");
      sub.className = "result-rrn-sub";

      const modes = [
        { value: "BACK_ONLY", label: "뒷자리만" },
        { value: "FULL", label: "전체" },
      ];
      modes.forEach((m) => {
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

  // 3. 우측 [탐지 결과 개별 선택] 목록 렌더링 (유형 설정보다 우선)
  els.detectionItemList.innerHTML = "";
  let activeTotal = 0;
  const seqByType = {};

  detections.forEach((det) => {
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

    // 개별 켜기·끄기: appState.toggles에 저장해 유형 설정보다 우선 적용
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

  els.activeCountBadge.textContent = `${activeTotal} / ${detections.length} 적용`;
}

/**
 * 결과 화면으로 전환해 미리보기와 토글 패널을 표시합니다.
 */
function openResultScreen(badgeText) {
  els.uploadSection.classList.add("hidden");
  els.resultSection.classList.remove("hidden");
  els.resultMetaBadge.textContent = badgeText;
  refreshResultView();
}

/**
 * 파일 선택 및 사본 생성 처리 (#42)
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

    els.selectedFileName.textContent = file.name;
    if (payload.fileType === "IMAGE" && payload.analysis) {
      const a = payload.analysis;
      els.selectedFileMeta.textContent =
        `이미지 (${a.originalWidth}×${a.originalHeight}px, 원본 ${formatBytes(file.size)}) → ` +
        `EXIF 제거 사본 (${a.analysisWidth}×${a.analysisHeight}px, ${formatBytes(a.copySize)})`;
    } else {
      els.selectedFileMeta.textContent = `PDF 문서 (${formatBytes(file.size)}) · 원본 그대로 전송`;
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

/**
 * 실제 서버(POST /api/v1/jobs) 탐지 요청
 */
async function handleStartDetection() {
  if (!preparedPayload) return;
  clearError();
  els.loadingOverlay.classList.remove("hidden");
  els.btnStartDetect.disabled = true;

  try {
    const jobResponse = await postDetectionJob(preparedPayload.uploadBlob);
    appState.job = jobResponse;
    preparedPayload = null;
    openResultScreen(`탐지 완료 (${jobResponse.summary?.detected_count ?? 0}건)`);
  } catch (err) {
    els.btnStartDetect.disabled = false;
    showError(err.code, err.message);
  } finally {
    els.loadingOverlay.classList.add("hidden");
  }
}

/**
 * 로컬 Mock 데이터로 결과 화면(#43 유형 토글·개별 토글·주민번호 뒷자리만) 즉시 진입
 */
async function handleMockPreview() {
  clearError();
  resetWorkState();
  const { bitmap, mockJob } = await createMockTestSession();
  appState.originalBitmap = bitmap;
  appState.job = mockJob;
  openResultScreen("로컬 Mock 샘플 (네트워크 요청 없음)");
}

/**
 * 페이지 초기화 및 이벤트 등록
 */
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

  // 업로드 화면: 전체 선택 / 전체 해제 버튼
  els.btnSelectAllTypes.addEventListener("click", () => setAllUploadTypes(true));
  els.btnDeselectAllTypes.addEventListener("click", () => setAllUploadTypes(false));

  // 결과 화면: 전체 선택 / 전체 해제 버튼 (개별 토글 오버라이드도 함께 초기화해 즉시 반영)
  const setAllResultTypes = (selectAll) => {
    setAllUploadTypes(selectAll);
    appState.toggles.clear();
    refreshResultView();
  };
  els.btnResultSelectAll?.addEventListener("click", () => setAllResultTypes(true));
  els.btnResultDeselectAll?.addEventListener("click", () => setAllResultTypes(false));

  // 업로드 화면: 주민등록번호 체크박스 및 모드 라디오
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

  // 결과 화면: Canvas 위 탐지 영역 직접 클릭 시 개별 켜기·끄기 (#43)
  els.previewCanvas.addEventListener("click", (e) => {
    if (!appState.job) return;
    const rect = els.previewCanvas.getBoundingClientRect();
    const scaleToCanvasX = els.previewCanvas.width / rect.width;
    const scaleToCanvasY = els.previewCanvas.height / rect.height;
    const canvasX = (e.clientX - rect.left) * scaleToCanvasX;
    const canvasY = (e.clientY - rect.top) * scaleToCanvasY;

    const hit = hitTestDetection(canvasX, canvasY, els.previewCanvas, appState, 1);
    if (hit) {
      const current = isDetectionActive(hit, appState);
      appState.toggles.set(hit.id, !current);
      refreshResultView();
    }
  });

  // 결과 화면: "원본 보기" 누르고 있는 동안만 검은 채우기 임시 해제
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

  // 새 파일 버튼 (메모리 정리 후 업로드 화면 복귀)
  els.btnNewFile.addEventListener("click", () => {
    clearSelectedFile();
    els.resultSection.classList.add("hidden");
    els.uploadSection.classList.remove("hidden");
  });

  els.btnHistory.addEventListener("click", () => {
    showError("INFO", "작업 이력 화면은 다음 이슈(#46)에서 연결됩니다.");
  });

  window.addEventListener("beforeunload", (e) => {
    if (appState.originalFile || appState.job) {
      e.preventDefault();
    }
  });
}

init();