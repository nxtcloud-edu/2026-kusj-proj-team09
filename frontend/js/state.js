/**
 * state.js
 * - 02. 개인정보 보호 설계 & 08. 프론트엔드 UX 2장(상태 관리) 기준
 * - localStorage에는 오직 익명 사용자 ID(client_id)와 면책 동의 여부만 저장합니다.
 * - 원본 파일, ImageBitmap, PDF 문서 객체, 탐지 결과, 보정 영역은 모두 JS 메모리에만 둡니다.
 */

const STORAGE_KEY_CLIENT_ID = "pii_masking_client_id";
const STORAGE_KEY_DISCLAIMER = "pii_masking_disclaimer_accepted";

/**
 * 보안 정책상 허용되는 불투명도 100% 단색 마스킹 프리셋 2종
 */
export const MASK_COLORS = Object.freeze({
  DARK: "#222720",  // 짙은 차콜 (기본값)
  LIGHT: "#C8CEC4", // 밝은 회색 (인쇄·밝은 배경용)
});

export const DEFAULT_MASK_COLOR = MASK_COLORS.DARK;

export function resolveMaskColor(color) {
  return color === MASK_COLORS.LIGHT ? MASK_COLORS.LIGHT : MASK_COLORS.DARK;
}

export function getOrCreateClientId() {
  let clientId = localStorage.getItem(STORAGE_KEY_CLIENT_ID);
  if (!clientId) {
    clientId = crypto.randomUUID();
    localStorage.setItem(STORAGE_KEY_CLIENT_ID, clientId);
  }
  return clientId;
}

export function isDisclaimerAccepted() {
  return localStorage.getItem(STORAGE_KEY_DISCLAIMER) === "true";
}

export function saveDisclaimerAccepted() {
  localStorage.setItem(STORAGE_KEY_DISCLAIMER, "true");
}

/**
 * 브라우저 메모리에만 유지되는 작업 상태 객체
 */
export const appState = {
  maskTypesMeta: [],         // GET /api/v1/mask-types로 받은 전체 유형 목록 메타데이터
  originalFile: null,        // 사용자가 선택한 원본 File 객체
  originalBitmap: null,      // EXIF 회전이 반영된 원본 ImageBitmap (이미지만 해당)
  pdfDoc: null,              // PDF.js로 로드한 원본 PDFDocumentProxy (PDF만 해당)
  currentPage: 1,            // 현재 미리보기 중인 페이지 번호 (1-based)
  analysis: null,            // 분석용 사본 정보 { originalWidth, originalHeight, analysisWidth, analysisHeight, scaleX, scaleY, copySize }
  job: null,                 // POST /api/v1/jobs 응답 데이터 (job_id, pages, detections, text_boxes)
  enabledTypes: new Set(),   // 켜진 마스킹 유형 집합
  rrnMode: "BACK_ONLY",      // 주민등록번호 가림 모드 ("BACK_ONLY" | "FULL")
  maskColor: DEFAULT_MASK_COLOR, // 마스킹 단색 프리셋 (불투명도 100% 고정)
  toggles: new Map(),        // 탐지 결과 개별 켜기/끄기 맵 (detectionId -> boolean, 유형 설정보다 우선)
  edits: [],                 // 사용자 수동/반자동 보정 영역 목록 (POLYGON, RECT, STROKE)
  undoStack: [],             // 실행 취소 스택
  redoStack: [],             // 다시 실행 스택
};

/**
 * 새 파일을 올리거나 작업을 종료할 때 메모리에 올라간 비트맵·PDF 객체·상태를 안전하게 해제합니다.
 */
export function resetWorkState() {
  if (appState.originalBitmap && typeof appState.originalBitmap.close === "function") {
    appState.originalBitmap.close();
  }
  if (appState.pdfDoc && typeof appState.pdfDoc.destroy === "function") {
    appState.pdfDoc.destroy(); // PDF.js 워커 및 메모리 버퍼 즉시 해제
  }
  appState.originalFile = null;
  appState.originalBitmap = null;
  appState.pdfDoc = null;
  appState.currentPage = 1;
  appState.analysis = null;
  appState.job = null;
  appState.toggles.clear();
  appState.edits = [];
  appState.undoStack = [];
  appState.redoStack = [];
}