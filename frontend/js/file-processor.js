/**
 * file-processor.js
 * - 08. 프론트엔드 UX 3장(업로드와 분석용 사본) 기준
 * - 1) 파일 앞부분 매직 바이트(Magic Bytes)로 실제 형식을 검증해 확장자 위조를 차단합니다.
 * - 2) 이미지는 createImageBitmap(..., { imageOrientation: "from-image" })로 EXIF 회전을 반영한 뒤
 *      Canvas에 다시 그려 GPS 등 모든 EXIF 메타데이터를 제거합니다.
 * - 3) 이미지 사본이 4MB를 넘으면 장변 2,400px 이하 JPEG(품질 0.9)로 축소하고 원본 대비 배율을 기록합니다.
 */

const MB = 1024 * 1024;
const MAX_IMAGE_ORIGINAL_BYTES = 10 * MB; // 이미지 원본 최대 10MB
const MAX_SERVER_PAYLOAD_BYTES = 4 * MB;  // 서버 전송(사본 이미지 및 PDF) 최대 4MB
const MAX_IMAGE_LONG_EDGE = 2400;         // 4MB 초과 이미지 축소 시 장변 기준(px)

/**
 * 사용자 정의 검증 오류 클래스 (백엔드 오류 코드 체계와 통일)
 */
export class FileValidationError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "FileValidationError";
    this.code = code;
  }
}

/**
 * 파일 헤더의 매직 바이트를 읽어 실제 파일 형식("PNG" | "JPEG" | "PDF")을 판별합니다.
 * 확장자만 바꾼 위조 파일이나 지원하지 않는 형식은 UNSUPPORTED_FILE_TYPE 오류를 발생시킵니다.
 */
export async function detectFileTypeByMagicBytes(file) {
  const headerBuffer = await file.slice(0, 8).arrayBuffer();
  const bytes = new Uint8Array(headerBuffer);

  // PNG 시그니처: 89 50 4E 47 0D 0A 1A 0A
  const isPng =
    bytes.length >= 8 &&
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47 &&
    bytes[4] === 0x0d &&
    bytes[5] === 0x0a &&
    bytes[6] === 0x1a &&
    bytes[7] === 0x0a;
  if (isPng) return "PNG";

  // JPEG 시그니처: FF D8 FF
  const isJpeg =
    bytes.length >= 3 &&
    bytes[0] === 0xff &&
    bytes[1] === 0xd8 &&
    bytes[2] === 0xff;
  if (isJpeg) return "JPEG";

  // PDF 시그니처: %PDF- (25 50 44 46 2D)
  const isPdf =
    bytes.length >= 5 &&
    bytes[0] === 0x25 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x44 &&
    bytes[3] === 0x46 &&
    bytes[4] === 0x2d;
  if (isPdf) return "PDF";

  throw new FileValidationError(
    "UNSUPPORTED_FILE_TYPE",
    "PNG, JPEG 이미지 또는 PDF 파일만 업로드할 수 있습니다. (확장자 위조 또는 미지원 형식)"
  );
}

/**
 * Canvas를 지정된 MIME 타입과 품질의 Blob으로 변환하는 Promise 헬퍼 함수
 */
function canvasToBlob(canvas, mimeType, quality) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (!blob) {
          reject(new FileValidationError("CORRUPTED_FILE", "이미지 인코딩에 실패했습니다."));
          return;
        }
        resolve(blob);
      },
      mimeType,
      quality
    );
  });
}

/**
 * 선택된 파일을 검증하고 서버로 전송할 분석용 사본(uploadBlob)과 메타 정보를 생성합니다.
 * - PDF: 4MB 이하인지 검사한 뒤 원본 File을 그대로 반환합니다.
 * - 이미지: 10MB 이하인지 검사한 뒤 EXIF 회전 보정 + EXIF 제거 + 필요 시 4MB 이하 축소를 수행합니다.
 */
export async function prepareAnalysisPayload(file) {
  if (!file) {
    throw new FileValidationError("NO_FILE", "업로드할 파일을 먼저 선택해 주세요.");
  }

  // 1. 매직 바이트 기반 파일 형식 판별
  const detectedType = await detectFileTypeByMagicBytes(file);

  // 2. PDF 처리 분기 (08. 프론트엔드 UX 3.3)
  if (detectedType === "PDF") {
    if (file.size > MAX_SERVER_PAYLOAD_BYTES) {
      throw new FileValidationError(
        "FILE_TOO_LARGE",
        "PDF 파일은 최대 4MB까지만 업로드할 수 있습니다."
      );
    }
    return {
      fileType: "PDF",
      uploadBlob: file, // PDF는 브라우저 축소 없이 원본 그대로 전송
      originalBitmap: null,
      analysis: null,
    };
  }

  // 3. 이미지 처리 분기 (08. 프론트엔드 UX 3.2)
  if (file.size > MAX_IMAGE_ORIGINAL_BYTES) {
    throw new FileValidationError(
      "FILE_TOO_LARGE",
      "이미지 원본 파일은 최대 10MB까지만 선택할 수 있습니다."
    );
  }

  // EXIF 회전 정보(Orientation)를 자동 반영해 비트맵 디코딩
  let bitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    throw new FileValidationError(
      "CORRUPTED_FILE",
      "손상되었거나 읽을 수 없는 이미지 파일입니다."
    );
  }

  const origWidth = bitmap.width;
  const origHeight = bitmap.height;

  // 1차 시도: 원본 해상도 그대로 Canvas에 그려 EXIF(GPS, 기기 정보 등)만 제거
  const canvas = document.createElement("canvas");
  canvas.width = origWidth;
  canvas.height = origHeight;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(bitmap, 0, 0, origWidth, origHeight);

  const originalMime = detectedType === "PNG" ? "image/png" : "image/jpeg";
  const initialQuality = detectedType === "JPEG" ? 0.92 : undefined;
  let uploadBlob = await canvasToBlob(canvas, originalMime, initialQuality);

  let analysisWidth = origWidth;
  let analysisHeight = origHeight;

  // 2차 시도: 원본 형식으로 인코딩한 사본이 4MB를 넘으면 장변 2,400px 이하 JPEG(품질 0.9)로 축소
  if (uploadBlob.size > MAX_SERVER_PAYLOAD_BYTES) {
    const longEdge = Math.max(origWidth, origHeight);
    const resizeScale = longEdge > MAX_IMAGE_LONG_EDGE ? MAX_IMAGE_LONG_EDGE / longEdge : 1;

    analysisWidth = Math.max(1, Math.round(origWidth * resizeScale));
    analysisHeight = Math.max(1, Math.round(origHeight * resizeScale));

    canvas.width = analysisWidth;
    canvas.height = analysisHeight;
    ctx.drawImage(bitmap, 0, 0, analysisWidth, analysisHeight);

    uploadBlob = await canvasToBlob(canvas, "image/jpeg", 0.9);
  }

  // 임시 캔버스 메모리 정리
  canvas.width = 0;
  canvas.height = 0;

  if (uploadBlob.size > MAX_SERVER_PAYLOAD_BYTES) {
    bitmap.close();
    throw new FileValidationError(
      "FILE_TOO_LARGE",
      "분석용 사본 축소 후에도 4MB를 초과했습니다. 해상도가 조금 더 낮은 이미지를 사용해 주세요."
    );
  }

  return {
    fileType: "IMAGE",
    uploadBlob,
    originalBitmap: bitmap, // 미리보기 및 최종 원본 해상도 합성을 위해 메모리에 보관
    analysis: {
      originalWidth: origWidth,
      originalHeight: origHeight,
      analysisWidth,
      analysisHeight,
      // 서버가 반환한 사본 기준 좌표를 원본 픽셀 좌표로 되돌릴 때 곱할 배율
      scaleX: origWidth / analysisWidth,
      scaleY: origHeight / analysisHeight,
      copySize: uploadBlob.size,
    },
  };
}