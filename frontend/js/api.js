/**
 * api.js
 * - 05. REST API 명세에 맞춘 백엔드 통신 모듈
 * - 모든 요청에 X-Client-Id 헤더를 자동으로 포함합니다.
 * - 파일 업로드 시 원본 파일명을 노출하지 않고 고정값 "upload"로 전송합니다.
 */

import { getOrCreateClientId } from "./state.js";

// API 주소는 config.js(window.APP_CONFIG.API_BASE_URL)에서 읽는다. 설정이 없으면 같은 출처의 상대 경로를 쓴다.
const API_BASE_URL = (window.APP_CONFIG && window.APP_CONFIG.API_BASE_URL) || "/api/v1";

/**
 * 05. REST API 1.2 오류 코드별 사용자 안내 메시지 매핑
 */
const ERROR_MESSAGES = {
  INVALID_CLIENT_ID: "사용자 식별 ID가 올바르지 않습니다. 페이지를 새로고침한 뒤 다시 시도해 주세요.",
  INVALID_RESULT: "보관 요청 형식이 올바르지 않습니다.",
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

/**
 * 오류 코드에 대응하는 한국어 메시지를 반환합니다.
 */
export function getFriendlyErrorMessage(code, fallbackMessage) {
  return ERROR_MESSAGES[code] || fallbackMessage || "요청 처리 중 알 수 없는 오류가 발생했습니다.";
}

/**
 * 공통 fetch 래퍼: X-Client-Id 헤더를 자동 주입하고 표준 오류 응답을 파싱합니다.
 */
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
      // JSON 파싱 실패 시 기본 HTTP 상태 메시지 사용
    }

    const err = new Error(getFriendlyErrorMessage(errorCode, serverMessage));
    err.code = errorCode;
    throw err;
  }

  if (response.status === 204) {
    return null;
  }
  return response.json();
}

/**
 * GET /api/v1/mask-types
 * 서버에서 마스킹 유형 목록을 받아옵니다. 백엔드 연결 전에도 화면이 동작하도록 기본값을 제공합니다.
 */
export async function fetchMaskTypes() {
  const defaultTypes = [
    { code: "PHONE", label: "전화번호", default_selected: true },
    { code: "EMAIL", label: "이메일", default_selected: true },
    { code: "CARD", label: "카드번호", default_selected: true },
    { code: "ACCOUNT", label: "계좌번호", default_selected: true },
    { code: "NAME", label: "이름", default_selected: true },
    { code: "ADDRESS", label: "주소", default_selected: true },
    { code: "BIRTH_DATE", label: "생년월일", default_selected: false },
    { code: "FACE", label: "얼굴 사진", default_selected: true },
    { code: "CODE", label: "QR / 바코드", default_selected: true },
  ];

  try {
    const data = await apiRequest("/mask-types", { method: "GET" });
    if (data && Array.isArray(data.mask_types) && data.mask_types.length > 0) {
      // RRN은 상단 전용 박스에서 별도 렌더링하므로 제외하고 반환
      return data.mask_types.filter((item) => item.code !== "RRN");
    }
  } catch {
    // 백엔드 API 서버가 아직 실행 전이더라도 프론트엔드 단독 테스트가 가능하도록 기본 목록 사용
  }
  return defaultTypes;
}

/**
 * POST /api/v1/jobs
 * 분석용 사본(Blob)을 업로드해 개인정보 탐지 좌표를 받아옵니다.
 * - 개인정보 보호 규칙(02-privacy-compliance.md 3.4): multipart 파일명을 반드시 "upload"로 고정합니다.
 */
export async function postDetectionJob(uploadBlob) {
  const formData = new FormData();
  formData.append("file", uploadBlob, "upload");

  return apiRequest("/jobs", {
    method: "POST",
    body: formData,
  });
}