/**
 * state.js
 * - 02. 개인정보 보호 설계 & 08. 프론트엔드 UX 2장(상태 관리) 기준
 * - localStorage에는 오직 익명 사용자 ID(client_id)와 면책 동의 여부만 저장합니다.
 * - 원본 파일, ImageBitmap, 분석용 사본 크기, 탐지 결과는 모두 JS 메모리에만 둡니다.
 */

const STORAGE_KEY_CLIENT_ID = "pii_masking_client_id";
const STORAGE_KEY_DISCLAIMER = "pii_masking_disclaimer_accepted";

/**
 * 최초 접속 시 UUID v4를 생성해 localStorage에 저장하고, 재방문 시 기존 ID를 반환합니다.
 * (05. REST API 1장: 모든 API 요청의 X-Client-Id 헤더에 사용)
 */
export function getOrCreateClientId() {
  let clientId = localStorage.getItem(STORAGE_KEY_CLIENT_ID);
  if (!clientId) {
    // 브라우저 표준 Web Crypto API로 암호학적으로 안전한 UUID v4 생성
    clientId = crypto.randomUUID();
    localStorage.setItem(STORAGE_KEY_CLIENT_ID, clientId);
  }
  return clientId;
}

/**
 * 사용자가 면책 조항에 이미 동의했는지 여부를 반환합니다.
 */
export function isDisclaimerAccepted() {
  return localStorage.getItem(STORAGE_KEY_DISCLAIMER) === "true";
}

/**
 * 면책 조항 동의 여부를 localStorage에 기록합니다.
 */
export function saveDisclaimerAccepted() {
  localStorage.setItem(STORAGE_KEY_DISCLAIMER, "true");
}

/**
 * 브라우저 메모리에만 유지되는 작업 상태 객체
 * 새로고침하거나 페이지를 벗어나면 즉시 초기화되어 개인정보가 남지 않습니다.
 */
export const appState = {
  originalFile: null,        // 사용자가 선택한 원본 File 객체
  originalBitmap: null,      // EXIF 회전이 반영된 원본 ImageBitmap (이미지만 해당)
  analysis: null,            // 분석용 사본 정보 { width, height, scaleX, scaleY, copySize }
  job: null,                 // POST /api/v1/jobs 응답 데이터 (job_id, pages, detections, text_boxes)
  enabledTypes: new Set([    // 사용자가 켠 마스킹 유형 집합
    "RRN",
    "PHONE",
    "EMAIL",
    "CARD",
    "ACCOUNT",
    "NAME",
    "ADDRESS",
    "FACE",
    "CODE",
  ]),
  rrnMode: "BACK_ONLY",      // 주민등록번호 가림 모드 ("BACK_ONLY" | "FULL")
  toggles: new Map(),        // 탐지 결과 개별 켜기/끄기 상태 (#43에서 사용)
  edits: [],                 // 사용자 수동/반자동 보정 영역 목록 (#43에서 사용)
  undoStack: [],             // 실행 취소 스택 (#43에서 사용)
  redoStack: [],             // 다시 실행 스택 (#43에서 사용)
};

/**
 * 새 파일을 올리거나 작업을 종료할 때 메모리에 올라간 비트맵과 상태를 안전하게 해제합니다.
 * (02. 개인정보 보호 설계 3.1 브라우저 메모리 규칙 준수)
 */
export function resetWorkState() {
  if (appState.originalBitmap && typeof appState.originalBitmap.close === "function") {
    appState.originalBitmap.close(); // GPU/메모리 비트맵 즉시 해제
  }
  appState.originalFile = null;
  appState.originalBitmap = null;
  appState.analysis = null;
  appState.job = null;
  appState.toggles.clear();
  appState.edits = [];
  appState.undoStack = [];
  appState.redoStack = [];
}