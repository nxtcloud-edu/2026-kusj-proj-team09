/**
 * api.js
 * - 05. REST API 명세에 맞춘 백엔드 통신 모듈
 * - 모든 API 요청에 X-Client-Id 헤더를 자동으로 포함합니다.
 * - S3 Presigned POST 직접 업로드 시에는 S3 정책에 맞춰 fields 전부와 file을 순서대로 전송합니다.
 */

import { getOrCreateClientId } from "./state.js";

const API_BASE_URL = (window.APP_CONFIG && window.APP_CONFIG.API_BASE_URL) || "/api/v1";

const ERROR_MESSAGES = {
  INVALID_CLIENT_ID: "사용자 식별 ID가 올바르지 않습니다. 페이지를 새로고침한 뒤 다시 시도해 주세요.",
  INVALID_RESULT: "보관 요청 형식이 올바르지 않거나 결과물 크기가 20MB를 초과했습니다.",
  JOB_NOT_FOUND: "요청하신 작업을 찾을 수 없습니다.",
  RESULT_NOT_FOUND: "보관된 결과물이 없습니다.",
  RESULT_ALREADY_SAVED: "이미 보관 처리된 작업입니다.",
  JOB_EXPIRED: "보관 기간(24시간)이 만료되었거나 삭제된 작업입니다.",
  FILE_TOO_LARGE: "서버로 전송하는 분석용 파일은 4MB 이하만 가능합니다.",
  UNSUPPORTED_FILE_TYPE: "지원하지 않는 파일 형식입니다. PNG, JPEG, PDF만 업로드해 주세요.",
  CORRUPTED_FILE: "파일이 손상되어 분석할 수 없습니다. 정상 파일인지 확인해 주세요.",
  ENCRYPTED_PDF: "암호가 설정된 PDF는 처리할 수 없습니다. 암호를 해제한 뒤 다시 올려주세요.",
  TOO_MANY_PAGES: "PDF는 최대 10페이지까지만 처리할 수 있습니다.",
  WORKER_ERROR: "개인정보 탐지 처리 중 서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
  WORKER_TIMEOUT: "문서 분석 시간이 초과되었습니다. 페이지 수를 줄이거나 다시 시도해 주세요.",
};

export function getFriendlyErrorMessage(code, fallbackMessage) {
  return ERROR_MESSAGES[code] || fallbackMessage || "요청 처리 중 알 수 없는 오류가 발생했습니다.";
}

async function apiRequest(path, options = {}) {
  const clientId = getOrCreateClientId();
  const headers = new Headers(options.headers || {});
  headers.set("X-Client-Id", clientId);

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let errorCode = `HTTP_${response.status}`;
    let serverMessage = "";

    try {
      const errBody = await response.json();
      if (errBody && errBody.error) {
        errorCode = errBody.error.code || errorCode;
        serverMessage = errBody.error.message || "";
      }
    } catch {
      // JSON 파싱 실패 시 기본 HTTP 상태 사용
    }

    const err = new Error(getFriendlyErrorMessage(errorCode, serverMessage));
    err.code = errorCode;
    err.status = response.status;
    throw err;
  }

  if (response.status === 204) {
    return null;
  }
  return response.json();
}

export async function fetchMaskTypes() {
  const fallbackTypes = [
    { code: "RRN", label: "주민등록번호", default_selected: true },
    { code: "PHONE", label: "전화번호", default_selected: true },
    { code: "EMAIL", label: "이메일", default_selected: true },
    { code: "CARD", label: "카드번호", default_selected: true },
    { code: "LICENSE", label: "운전면허번호·암호일련번호", default_selected: true },
    { code: "ACCOUNT", label: "계좌번호", default_selected: true },
    { code: "NAME", label: "이름", default_selected: true },
    { code: "ADDRESS", label: "주소", default_selected: true },
    { code: "BIRTH_DATE", label: "생년월일", default_selected: true },
    { code: "ORGANIZATION", label: "회사·학교·기관명", default_selected: false },
    { code: "OCCUPATION", label: "직업·직급·소속", default_selected: false },
    { code: "MEMBER_ID", label: "학번·사번·회원번호", default_selected: true },
    { code: "TRACKING", label: "운송장·배송 분류번호", default_selected: true },
    { code: "MONEY", label: "급여·금액·잔액", default_selected: false },
    { code: "AGE", label: "나이", default_selected: false },
    { code: "BODY_INFO", label: "키·몸무게", default_selected: false },
    { code: "SCHEDULE", label: "날짜·시간·일정", default_selected: false },
    { code: "FACE", label: "얼굴 사진", default_selected: true },
    { code: "CODE", label: "QR / 바코드", default_selected: true },
  ];

  try {
    const data = await apiRequest("/mask-types", {
      method: "GET",
      signal: AbortSignal.timeout(3000),
    });
    if (data && Array.isArray(data.mask_types) && data.mask_types.length > 0) {
      return data.mask_types;
    }
  } catch {
    // 백엔드 미실행 상태에서도 화면 개발·테스트가 가능하도록 기본 목록 반환
  }
  return fallbackTypes;
}

export async function postDetectionJob(uploadBlob) {
  const formData = new FormData();
  formData.append("file", uploadBlob, "upload");

  return apiRequest("/jobs", {
    method: "POST",
    body: formData,
  });
}

/**
 * POST /api/v1/jobs/{jobId}/result/upload-url (#53)
 * S3 Presigned POST URL과 정책 fields를 발급받습니다.
 */
export async function requestResultUploadUrl(jobId, contentType, size) {
  return apiRequest(`/jobs/${encodeURIComponent(jobId)}/result/upload-url`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content_type: contentType, size }),
  });
}

/**
 * 발급받은 S3 Presigned POST로 브라우저에서 직접 업로드합니다 (#53).
 * - S3 규격에 따라 응답의 fields를 모두 먼저 담고, 마지막에 file을 담아 전송합니다.
 * - XMLHttpRequest를 사용해 업로드 진행률(0~100%)을 콜백으로 전달합니다.
 */
export function uploadFileToS3PresignedPost(uploadInfo, blob, filename, onProgress) {
  return new Promise((resolve, reject) => {
    const formData = new FormData();
    const fields = uploadInfo?.fields || {};
    Object.entries(fields).forEach(([key, value]) => {
      formData.append(key, value);
    });
    // S3 Presigned POST 정책상 file 필드는 반드시 마지막에 추가
    formData.append("file", blob, filename || "result");

    const xhr = new XMLHttpRequest();
    xhr.open("POST", uploadInfo.url, true);

    xhr.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && typeof onProgress === "function") {
        const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress(percent);
      }
    });

    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        if (typeof onProgress === "function") onProgress(100);
        resolve();
      } else {
        const err = new Error(
          `S3 결과물 업로드에 실패했습니다 (HTTP ${xhr.status}). 잠시 후 다시 시도해 주세요.`
        );
        err.code = "S3_UPLOAD_FAILED";
        reject(err);
      }
    });

    xhr.addEventListener("error", () => {
      const err = new Error("네트워크 또는 S3 CORS 설정 오류로 업로드에 실패했습니다.");
      err.code = "S3_UPLOAD_NETWORK_ERROR";
      reject(err);
    });

    xhr.addEventListener("abort", () => {
      const err = new Error("결과물 업로드가 취소되었습니다.");
      err.code = "S3_UPLOAD_ABORTED";
      reject(err);
    });

    xhr.send(formData);
  });
}

/**
 * POST /api/v1/jobs/{jobId}/result/complete (#53)
 * S3 업로드 완료를 백엔드에 알리고 DB 보관 메타데이터를 기록합니다.
 */
export async function completeResultUpload(jobId, contentType) {
  return apiRequest(`/jobs/${encodeURIComponent(jobId)}/result/complete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content_type: contentType }),
  });
}

/**
 * GET /api/v1/jobs (#48)
 * 현재 브라우저(X-Client-Id)의 최근 작업 이력 목록을 조회합니다.
 */
export async function fetchJobsHistory(limit = 20) {
  return apiRequest(`/jobs?limit=${encodeURIComponent(limit)}`, {
    method: "GET",
  });
}

/**
 * GET /api/v1/jobs/{jobId}/result (#48)
 * 보관된 결과물의 5분 유효 S3 Presigned GET 다운로드 URL을 발급받습니다.
 */
export async function fetchJobResultDownloadUrl(jobId) {
  return apiRequest(`/jobs/${encodeURIComponent(jobId)}/result`, {
    method: "GET",
  });
}

/**
 * DELETE /api/v1/jobs/{jobId} (#48)
 * 보관된 S3 결과물과 작업 이력을 즉시 삭제합니다.
 */
export async function deleteJob(jobId) {
  return apiRequest(`/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
}
