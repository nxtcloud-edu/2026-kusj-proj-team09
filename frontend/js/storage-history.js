/**
 * storage-history.js
 * - 이슈 #53(결과 보관 업로드 UI) 및 #48(작업 이력, 보관 결과 다시 받기, 삭제 UI) 구현 모듈
 * - 기본은 보관 안 함이며, 사용자가 "24시간 보관" 버튼을 눌렀을 때만 S3 Presigned POST 업로드를 수행합니다.
 */

import {
  completeResultUpload,
  deleteJob,
  fetchJobResultDownloadUrl,
  fetchJobsHistory,
  requestResultUploadUrl,
  uploadFileToS3PresignedPost,
} from "./api.js";
import {
  buildMaskedFilename,
  exportMaskedImageBlob,
  exportMaskedPdfBlob,
} from "./mask-exporter.js";

const MAX_STORAGE_BYTES = 20 * 1024 * 1024; // 20MB (05-api.md 3.5절)

const STATUS_LABELS = {
  COMPLETED: "완료",
  PROCESSING: "처리 중",
  FAILED: "실패",
  DELETED: "삭제됨",
  EXPIRED: "만료됨",
};

const PIPELINE_LABELS = {
  IMAGE: "이미지",
  ELECTRONIC_PDF: "전자 PDF",
  SCANNED_PDF: "스캔 PDF",
  HYBRID_PDF: "혼합 PDF",
};

function formatDateTimeLocal(isoStr) {
  if (!isoStr) return "-";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return d.toLocaleString("ko-KR", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatRemainingTime(expiresAtIso, isExpired) {
  if (isExpired) return "만료됨";
  if (!expiresAtIso) return "-";

  const diffMs = new Date(expiresAtIso).getTime() - Date.now();
  if (Number.isNaN(diffMs) || diffMs <= 0) return "만료됨";

  const totalMinutes = Math.floor(diffMs / 60000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours > 0) return `${hours}시간 ${minutes}분 남음`;
  return `${Math.max(1, minutes)}분 남음`;
}

function resolveMimeType(blob, ext) {
  if (blob?.type === "image/png" || blob?.type === "image/jpeg" || blob?.type === "application/pdf") {
    return blob.type;
  }
  if (ext === "pdf") return "application/pdf";
  if (ext === "jpg" || ext === "jpeg") return "image/jpeg";
  return "image/png";
}

function triggerPresignedDownload(downloadUrl, filename) {
  const anchor = document.createElement("a");
  anchor.href = downloadUrl;
  if (filename) {
    anchor.download = filename;
  }
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
}

/**
 * 보관 상태 바 및 버튼 초기화 (새 탐지 결과를 열 때마다 호출)
 */
export function resetStorageUi(ui) {
  if (ui.btnSaveResult) {
    ui.btnSaveResult.disabled = false;
    ui.btnSaveResult.textContent = "24시간 보관";
    ui.btnSaveResult.classList.remove("is-saved");
  }
  if (ui.storageStatusBar) {
    ui.storageStatusBar.classList.add("hidden");
    ui.storageStatusBar.classList.remove("storage-bar--ok", "storage-bar--error");
  }
  if (ui.storageProgressFill) {
    ui.storageProgressFill.style.width = "0%";
  }
  if (ui.storageStatusText) {
    ui.storageStatusText.textContent = "";
  }
}

function updateStorageProgress(ui, message, percent, tone = "progress") {
  if (!ui.storageStatusBar) return;
  ui.storageStatusBar.classList.remove("hidden", "storage-bar--ok", "storage-bar--error");
  if (tone === "ok") ui.storageStatusBar.classList.add("storage-bar--ok");
  if (tone === "error") ui.storageStatusBar.classList.add("storage-bar--error");
  if (ui.storageStatusText) ui.storageStatusText.textContent = message;
  if (ui.storageProgressFill && typeof percent === "number") {
    ui.storageProgressFill.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  }
}

/**
 * #53: 사용자가 "24시간 보관" 클릭 시
 * 1) 최종 결과물 합성 -> 2) upload-url 발급 -> 3) S3 Presigned POST 업로드(진행률 표시) -> 4) complete 호출
 */
export async function saveMaskedResultFor24Hours(appState, ui, onError) {
  if (!appState?.job) return;

  const jobId = String(appState.job.job_id || "");
  if (jobId.startsWith("mock-")) {
    const msg = "샘플(Mock) 결과는 서버에 보관할 수 없습니다. 실제 파일을 탐지한 뒤 이용해 주세요.";
    updateStorageProgress(ui, msg, 0, "error");
    if (typeof onError === "function") onError("MOCK_NOT_SUPPORTED", msg);
    return;
  }

  ui.btnSaveResult.disabled = true;
  ui.btnSaveResult.textContent = "보관 중...";

  try {
    updateStorageProgress(ui, "보관할 최종 마스킹 결과물을 생성하는 중입니다...", 10);

    let exported;
    if (appState.job.file_type === "PDF") {
      exported = await exportMaskedPdfBlob(appState, (pageNum, totalPages, dpi) => {
        const ratio = Math.round((pageNum / Math.max(1, totalPages)) * 30);
        updateStorageProgress(
          ui,
          `PDF 페이지 합성 중 (${pageNum} / ${totalPages} 페이지 · ${dpi} DPI)...`,
          10 + ratio
        );
      });
    } else {
      exported = await exportMaskedImageBlob(appState);
    }

    const { blob, ext } = exported;
    if (!blob || blob.size < 1 || blob.size > MAX_STORAGE_BYTES) {
      throw new Error("결과물 크기가 20MB를 초과하여 24시간 보관할 수 없습니다.");
    }

    const contentType = resolveMimeType(blob, ext);
    const safeFilename = buildMaskedFilename(appState.job, ext);

    // 1단계: Presigned POST 발급
    updateStorageProgress(ui, "안전한 보관 업로드 주소를 발급받는 중입니다...", 45);
    const uploadMeta = await requestResultUploadUrl(jobId, contentType, blob.size);

    // 2단계: S3 직접 POST 업로드 (진행률 45% -> 90%)
    await uploadFileToS3PresignedPost(uploadMeta.upload, blob, safeFilename, (percent) => {
      const mapped = 45 + Math.round(percent * 0.45);
      updateStorageProgress(ui, `결과물을 암호화하여 보관 업로드 중입니다... (${percent}%)`, mapped);
    });

    // 3단계: 백엔드 complete 확인 및 DB 기록
    updateStorageProgress(ui, "보관 완료를 확인하는 중입니다...", 95);
    const completed = await completeResultUpload(jobId, contentType);

    const remainText = formatRemainingTime(completed?.expires_at, false);
    updateStorageProgress(
      ui,
      `24시간 보관 완료 (${remainText}) — 상단 [작업 이력]에서 다시 받을 수 있습니다.`,
      100,
      "ok"
    );
    ui.btnSaveResult.textContent = "보관 완료";
    ui.btnSaveResult.classList.add("is-saved");
  } catch (err) {
    const errMsg = err?.message || "결과물 보관 업로드에 실패했습니다. 잠시 후 다시 시도해 주세요.";
    updateStorageProgress(ui, `보관 실패: ${errMsg}`, 0, "error");
    ui.btnSaveResult.disabled = false;
    ui.btnSaveResult.textContent = "24시간 보관 재시도";
    if (typeof onError === "function") {
      onError(err?.code || "STORAGE_ERROR", errMsg);
    }
  }
}

/**
 * #48: 작업 이력 목록을 불러와 렌더링하고 다시 받기 / 삭제 이벤트를 연결합니다.
 */
export async function loadAndRenderJobHistory(ui, { showError, clearError }) {
  if (!ui.historyList) return;
  clearError();

  ui.historyList.innerHTML = `<p class="history-empty text-muted">최근 24시간 작업 이력을 불러오는 중입니다...</p>`;
  if (ui.historyCountBadge) ui.historyCountBadge.textContent = "";

  let jobs = [];
  try {
    const data = await fetchJobsHistory(20);
    jobs = Array.isArray(data?.jobs) ? data.jobs : [];
  } catch (err) {
    ui.historyList.innerHTML = `
      <div class="history-empty">
        <p class="text-muted">작업 이력을 불러오지 못했습니다: ${err?.message || "네트워크 오류"}</p>
      </div>`;
    showError(err?.code || "HISTORY_ERROR", err?.message || "작업 이력 조회에 실패했습니다.");
    return;
  }

  renderJobHistoryItems(jobs, ui, { showError, clearError });
}

function renderJobHistoryItems(jobs, ui, { showError, clearError }) {
  ui.historyList.innerHTML = "";
  if (ui.historyCountBadge) {
    ui.historyCountBadge.textContent = `총 ${jobs.length}건`;
  }

  if (jobs.length === 0) {
    ui.historyList.innerHTML = `
      <p class="history-empty text-muted">
        표시할 작업 이력이 없습니다. 문서나 이미지를 탐지하면 이곳에 최근 24시간 기록이 표시됩니다.
      </p>`;
    return;
  }

  jobs.forEach((job) => {
    const isExpired = Boolean(job.is_expired) || new Date(job.expires_at).getTime() <= Date.now();
    const isSaved = Boolean(job.result_saved);
    const shortId = String(job.job_id || "").slice(0, 8);
    const statusText = isExpired ? "만료됨" : STATUS_LABELS[job.status] || job.status;
    const typeLabel = PIPELINE_LABELS[job.pipeline_mode] || (job.file_type === "PDF" ? "PDF" : "이미지");
    const remainText = formatRemainingTime(job.expires_at, isExpired);

    const card = document.createElement("article");
    card.className = `history-item ${isExpired ? "is-expired" : ""}`;
    card.dataset.jobId = job.job_id;

    // 좌측 정보 영역
    const info = document.createElement("div");
    info.className = "history-item__info";

    const headerRow = document.createElement("div");
    headerRow.className = "history-item__header";

    const title = document.createElement("strong");
    title.textContent = `작업 #${shortId}`;

    const statusBadge = document.createElement("span");
    statusBadge.className = `badge ${
      isExpired ? "badge--expired" : job.status === "COMPLETED" ? "badge--ok" : "badge--warn"
    }`;
    statusBadge.textContent = statusText;

    const saveBadge = document.createElement("span");
    saveBadge.className = `badge ${isSaved ? "badge--saved" : "badge--muted"}`;
    saveBadge.textContent = isSaved ? "24시간 보관됨" : "미보관";

    headerRow.appendChild(title);
    headerRow.appendChild(statusBadge);
    headerRow.appendChild(saveBadge);

    const meta = document.createElement("p");
    meta.className = "history-item__meta text-muted";
    meta.textContent =
      `유형: ${typeLabel} (${job.page_count || 1}페이지) · 탐지 ${job.detected_count ?? 0}건 · ` +
      `생성 ${formatDateTimeLocal(job.created_at)} · 남은 시간: ${remainText}`;

    info.appendChild(headerRow);
    info.appendChild(meta);

    // 상태별 안내 문구 (#48: 미보관 작업 안내 및 만료 표시)
    if (isExpired) {
      const note = document.createElement("p");
      note.className = "history-item__note history-item__note--expired";
      note.textContent = "보관 기간(24시간)이 만료되어 결과물을 다시 받을 수 없습니다.";
      info.appendChild(note);
    } else if (!isSaved) {
      const note = document.createElement("p");
      note.className = "history-item__note";
      note.textContent = "보관하지 않은 작업입니다. 원본과 결과물이 서버에 없어 다시 편집하거나 받을 수 없습니다.";
      info.appendChild(note);
    }

    // 우측 액션 버튼 영역
    const actions = document.createElement("div");
    actions.className = "history-item__actions";

    if (!isExpired && isSaved && job.status === "COMPLETED") {
      const btnRedownload = document.createElement("button");
      btnRedownload.type = "button";
      btnRedownload.className = "btn btn--primary btn--sm";
      btnRedownload.textContent = "다시 받기";
      btnRedownload.addEventListener("click", async () => {
        clearError();
        btnRedownload.disabled = true;
        btnRedownload.textContent = "URL 발급 중...";
        try {
          const res = await fetchJobResultDownloadUrl(job.job_id);
          triggerPresignedDownload(res.download_url, res.filename);
        } catch (err) {
          showError(err?.code || "DOWNLOAD_ERROR", err?.message || "보관 결과물을 다시 받지 못했습니다.");
        } finally {
          btnRedownload.disabled = false;
          btnRedownload.textContent = "다시 받기";
        }
      });
      actions.appendChild(btnRedownload);
    }

    if (!isExpired) {
      const btnDelete = document.createElement("button");
      btnDelete.type = "button";
      btnDelete.className = "btn btn--danger btn--sm";
      btnDelete.textContent = "삭제";
      btnDelete.addEventListener("click", async () => {
        const confirmed = window.confirm(
          "이 작업 이력과 보관된 결과물을 즉시 삭제할까요?\n삭제 후에는 복구하거나 다시 받을 수 없습니다."
        );
        if (!confirmed) return;

        clearError();
        btnDelete.disabled = true;
        btnDelete.textContent = "삭제 중...";
        try {
          await deleteJob(job.job_id);
          card.remove();
          const remainingCount = ui.historyList.querySelectorAll(".history-item").length;
          if (ui.historyCountBadge) {
            ui.historyCountBadge.textContent = `총 ${remainingCount}건`;
          }
          if (remainingCount === 0) {
            renderJobHistoryItems([], ui, { showError, clearError });
          }
        } catch (err) {
          btnDelete.disabled = false;
          btnDelete.textContent = "삭제";
          showError(err?.code || "DELETE_ERROR", err?.message || "작업 삭제에 실패했습니다.");
        }
      });
      actions.appendChild(btnDelete);
    }

    card.appendChild(info);
    card.appendChild(actions);
    ui.historyList.appendChild(card);
  });
}