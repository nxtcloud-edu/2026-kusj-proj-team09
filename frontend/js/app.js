/**
 * app.js
 * - 면책 동의, 파일 드래그 앤 드롭, 분석용 사본 생성, 탐지 요청 흐름을 제어하는 메인 스크립트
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

  chkTypeRrn: document.getElementById("chk-type-rrn"),
  rrnModeGroup: document.getElementById("rrn-mode-group"),
  maskTypeGrid: document.getElementById("mask-type-grid"),

  btnStartDetect: document.getElementById("btn-start-detect"),
  loadingOverlay: document.getElementById("loading-overlay"),
  loadingText: document.getElementById("loading-text"),

  resultPlaceholder: document.getElementById("result-preview-placeholder"),
  jobResultSummary: document.getElementById("job-result-summary"),
  btnNewFile: document.getElementById("btn-new-file"),
  btnHistory: document.getElementById("btn-history"),
};

// 현재 선택되어 분석 준비가 끝난 사본 페이로드 임시 보관
let preparedPayload = null;

/**
 * 바이트 크기를 읽기 쉬운 문자열(KB, MB)로 변환합니다.
 */
function formatBytes(bytes) {
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

/**
 * 상단 오류 배너를 표시합니다.
 */
function showError(code, message) {
  els.errorTitle.textContent = code ? `오류 (${code})` : "안내";
  els.errorMessage.textContent = message;
  els.errorBanner.classList.remove("hidden");
  els.errorBanner.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/**
 * 상단 오류 배너를 숨깁니다.
 */
function clearError() {
  els.errorBanner.classList.add("hidden");
  els.errorMessage.textContent = "";
}

/**
 * 면책 동의 완료 시 업로드 영역의 잠금을 해제합니다.
 */
function unlockUploadSection() {
  els.uploadSection.classList.remove("is-locked");
  els.uploadSection.setAttribute("aria-disabled", "false");
  els.btnSelectFile.disabled = false;
  els.lockBadge.textContent = "동의 완료";
  els.lockBadge.classList.remove("badge--warn");
  els.lockBadge.classList.add("badge--ok");

  // 이미 동의한 상태라면 면책 동의 카드는 접어 업로드에 집중할 수 있게 함
  els.disclaimerSection.classList.add("hidden");
}

/**
 * 마스킹 유형 체크박스 목록을 화면에 렌더링하고 appState.enabledTypes와 동기화합니다.
 */
async function renderMaskTypes() {
  const maskTypes = await fetchMaskTypes();
  els.maskTypeGrid.innerHTML = "";

  maskTypes.forEach((item) => {
    if (item.default_selected) {
      appState.enabledTypes.add(item.code);
    } else {
      appState.enabledTypes.delete(item.code);
    }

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
}

/**
 * 사용자가 선택한 파일을 검증하고 분석용 사본까지 즉시 생성해 UI에 요약 정보를 표시합니다.
 */
async function handleFileSelected(file) {
  if (!file) return;
  clearError();

  // 이전 파일의 비트맵 및 메모리 정리
  resetWorkState();
  preparedPayload = null;
  els.btnStartDetect.disabled = true;

  try {
    // 매직 바이트·크기 검사 + EXIF 제거 및 4MB 이하 사본 생성
    const payload = await prepareAnalysisPayload(file);

    appState.originalFile = file;
    appState.originalBitmap = payload.originalBitmap;
    appState.analysis = payload.analysis;
    preparedPayload = payload;

    // 화면에 선택된 파일과 사본 변환 결과 표시 (원본 파일명은 브라우저 화면에만 표시)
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

/**
 * 선택된 파일과 분석용 사본 상태를 초기화합니다.
 */
function clearSelectedFile() {
  resetWorkState();
  preparedPayload = null;
  els.fileInput.value = "";
  els.fileSummary.classList.add("hidden");
  els.btnStartDetect.disabled = true;
  clearError();
}

/**
 * "개인정보 탐지 시작" 버튼 클릭 시 POST /api/v1/jobs 호출을 수행합니다.
 */
async function handleStartDetection() {
  if (!preparedPayload) return;
  clearError();

  els.loadingOverlay.classList.remove("hidden");
  els.btnStartDetect.disabled = true;

  try {
    // multipart/form-data의 파일명은 반드시 "upload"로 전송됨
    const jobResponse = await postDetectionJob(preparedPayload.uploadBlob);
    appState.job = jobResponse;

    // 전송 완료 후 더 이상 필요 없는 사본 Blob 참조 해제
    preparedPayload = null;

    // #43 미리보기 에디터 구현 전까지 탐지 성공 결과를 요약 표시
    els.uploadSection.classList.add("hidden");
    els.resultPlaceholder.classList.remove("hidden");
    els.jobResultSummary.innerHTML = `
      <p><strong>작업 ID:</strong> ${jobResponse.job_id}</p>
      <p><strong>파일 유형 / 모드:</strong> ${jobResponse.file_type} (${jobResponse.pipeline_mode})</p>
      <p><strong>탐지된 개인정보 건수:</strong> 총 ${jobResponse.summary?.detected_count ?? 0}건</p>
      <p class="text-muted">다음 단계(#43 미리보기·보정 에디터)에서 이 좌표를 Canvas 위에 렌더링합니다.</p>
    `;
  } catch (err) {
    els.btnStartDetect.disabled = false;
    showError(err.code, err.message);
  } finally {
    els.loadingOverlay.classList.add("hidden");
  }
}

/**
 * 페이지 초기화 및 이벤트 리스너 등록
 */
async function init() {
  // 1. 최초 접속 시 익명 client_id(UUID v4) 확보
  getOrCreateClientId();

  // 2. 면책 동의 상태 복원 및 이벤트 연결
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

  // 3. 기본 마스킹 유형 목록 렌더링
  await renderMaskTypes();

  // 주민등록번호 체크박스 및 모드(뒷자리만/전체) 연동
  els.chkTypeRrn.addEventListener("change", () => {
    const checked = els.chkTypeRrn.checked;
    if (checked) {
      appState.enabledTypes.add("RRN");
    } else {
      appState.enabledTypes.delete("RRN");
    }
    els.rrnModeGroup.querySelectorAll("input").forEach((radio) => {
      radio.disabled = !checked;
    });
  });

  els.rrnModeGroup.querySelectorAll("input").forEach((radio) => {
    radio.addEventListener("change", () => {
      if (radio.checked) {
        appState.rrnMode = radio.value;
      }
    });
  });

  // 4. 파일 선택 버튼 및 드래그 앤 드롭 이벤트 연결
  els.btnSelectFile.addEventListener("click", (e) => {
    e.stopPropagation();
    els.fileInput.click();
  });

  els.dropZone.addEventListener("click", () => {
    if (isDisclaimerAccepted()) {
      els.fileInput.click();
    }
  });

  els.fileInput.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    handleFileSelected(file);
  });

  els.dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (isDisclaimerAccepted()) {
      els.dropZone.classList.add("is-dragover");
    }
  });

  els.dropZone.addEventListener("dragleave", () => {
    els.dropZone.classList.remove("is-dragover");
  });

  els.dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    els.dropZone.classList.remove("is-dragover");
    if (!isDisclaimerAccepted()) return;

    const file = e.dataTransfer?.files?.[0];
    handleFileSelected(file);
  });

  els.btnClearFile.addEventListener("click", clearSelectedFile);
  els.btnStartDetect.addEventListener("click", handleStartDetection);

  // 새 파일 올리기 버튼 (메모리 정리 후 업로드 화면으로 복귀)
  els.btnNewFile.addEventListener("click", () => {
    clearSelectedFile();
    els.resultPlaceholder.classList.add("hidden");
    els.uploadSection.classList.remove("hidden");
  });

  // #45 작업 이력 연결 전 안내
  els.btnHistory.addEventListener("click", () => {
    showError("INFO", "작업 이력 화면은 다음 이슈(#45)에서 연결됩니다.");
  });

  // 5. 작업 중인 파일이 있을 때 페이지 이탈 경고 (08. 프론트엔드 UX 11장)
  window.addEventListener("beforeunload", (e) => {
    if (appState.originalFile || appState.job) {
      e.preventDefault();
    }
  });
}

init();