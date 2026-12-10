"""
#41 가상 개인정보 테스트 문서셋 및 정답 라벨(labels.json) 자동 생성 스크립트
- 실제 개인정보를 전혀 사용하지 않고 100% 가상의 데이터만 생성합니다.
- 생성된 파일은 tests/dataset/files/ 에 저장되며, 정답 좌표는 tests/dataset/labels.json 에 기록됩니다.
"""

import json
import os
import struct
from pathlib import Path

import fitz  # PyMuPDF: 전자/스캔/혼합/회전/암호 PDF 생성용
import qrcode
from PIL import Image, ImageDraw, ImageFont

# 결과물이 저장될 폴더 경로 설정
BASE_DIR = Path(__file__).resolve().parent
FILES_DIR = BASE_DIR / "files"
FILES_DIR.mkdir(parents=True, exist_ok=True)

# 정답 라벨을 모아둘 딕셔너리 (파일명 -> 메타데이터 및 정답 영역 리스트)
LABELS: dict[str, dict] = {}


def get_korean_font(size: int = 24) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Windows 맑은 고딕 폰트를 불러오고, 없으면 기본 폰트로 대체합니다."""
    font_paths = [
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/gulim.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    ]
    for path in font_paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def draw_text_and_record(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.ImageFont,
    pii_type: str | None = None,
    annotations: list | None = None,
    fill: str = "black",
):
    """
    이미지에 글자를 그리고, 개인정보(pii_type)가 지정된 경우
    정확한 바운딩 박스 [x1, y1, x2, y2]를 정답 리스트에 자동 기록합니다.
    """
    draw.text(xy, text, font=font, fill=fill)
    if pii_type and annotations is not None:
        bbox = draw.textbbox(xy, text, font=font)
        annotations.append({"type": pii_type, "bbox": list(bbox), "text_hint": pii_type})


def create_shipping_label():
    """1. 택배 송장 사진 (QR·바코드, 이름, 전화번호, 주소 포함)"""
    img = Image.new("RGB", (900, 600), "white")
    draw = ImageDraw.Draw(img)
    font_title = get_korean_font(30)
    font_body = get_korean_font(22)
    ann = []

    draw.rectangle([20, 20, 880, 580], outline="black", width=3)
    draw.text((40, 40), "[가상 택배 송장 - 테스트용]", font=font_title, fill="black")

    # 앵커 키워드와 가짜 개인정보 배치
    draw.text((40, 110), "받는분:", font=font_body, fill="black")
    draw_text_and_record(draw, (140, 110), "김가상", font_body, "NAME", ann)

    draw.text((40, 160), "연락처:", font=font_body, fill="black")
    draw_text_and_record(draw, (140, 160), "010-0000-1234", font_body, "PHONE", ann)

    draw.text((40, 210), "주소:", font=font_body, fill="black")
    draw_text_and_record(
        draw, (140, 210), "서울특별시 가상구 테스트로 123, 101호", font_body, "ADDRESS", ann
    )

    # QR 코드 생성 후 우측 하단에 부착
    qr_img = qrcode.make("https://example.com/fake-tracking-0001").resize((180, 180))
    img.paste(qr_img, (650, 350))
    ann.append({"type": "CODE", "bbox": [650, 350, 830, 530], "text_hint": "QR_CODE"})

    # 바코드 모형 (검은 세로줄 패턴) 좌측 하단에 그리기
    bx1, by1, bx2, by2 = 60, 390, 460, 510
    for x in range(bx1, bx2, 8):
        width = 4 if (x // 8) % 3 == 0 else 2
        draw.rectangle([x, by1, x + width, by2], fill="black")
    ann.append({"type": "CODE", "bbox": [bx1, by1, bx2, by2], "text_hint": "BARCODE"})

    filename = "01_shipping_label.png"
    img.save(FILES_DIR / filename)
    LABELS[filename] = {"file_type": "IMAGE", "page_count": 1, "annotations": ann}


def create_receipt():
    """2. 영수증 사진 (전화번호, 카드번호 포함)"""
    img = Image.new("RGB", (600, 800), "white")
    draw = ImageDraw.Draw(img)
    font = get_korean_font(22)
    ann = []

    draw.text((180, 40), "가상 마트 영수증", font=get_korean_font(28), fill="black")
    draw.text((40, 120), "매장 전화:", font=font, fill="black")
    draw_text_and_record(draw, (170, 120), "02-0000-5678", font, "PHONE", ann)

    draw.text((40, 180), "품목: 테스트 노트 1개 ........... 3,000원", font=font, fill="black")
    draw.text((40, 260), "카드번호:", font=font, fill="black")
    draw_text_and_record(draw, (170, 260), "4111-1111-1111-1111", font, "CARD", ann)

    draw.text((40, 320), "결제일시: 2026-12-10 14:00:00", font=font, fill="black")

    filename = "02_receipt.png"
    img.save(FILES_DIR / filename)
    LABELS[filename] = {"file_type": "IMAGE", "page_count": 1, "annotations": ann}


def create_pdfs():
    """3~6. 전자 PDF, 스캔 PDF, 혼합 PDF, 회전·CropBox PDF, 암호 PDF, 11페이지 PDF 생성"""
    # 3. 전자 PDF 계약서 (텍스트 레이어 포함)
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 80), "TEST CONTRACT (Electronic PDF)", fontsize=18)
    page.insert_text((50, 140), "Phone: 010-0000-9999", fontsize=14)
    page.insert_text((50, 180), "Email: test.user@example.com", fontsize=14)
    doc.save(FILES_DIR / "03_electronic_contract.pdf")
    doc.close()
    LABELS["03_electronic_contract.pdf"] = {
        "file_type": "PDF",
        "page_count": 1,
        "annotations": [
            {"page": 1, "type": "PHONE", "bbox": [100, 125, 250, 145]},
            {"page": 1, "type": "EMAIL", "bbox": [100, 165, 310, 185]},
        ],
    }

    # 4. 스캔 PDF (텍스트 없이 이미지만 삽입)
    scan_doc = fitz.open()
    scan_page = scan_doc.new_page(width=595, height=842)
    scan_page.insert_image(fitz.Rect(40, 40, 555, 420), filename=str(FILES_DIR / "01_shipping_label.png"))
    scan_doc.save(FILES_DIR / "04_scanned_doc.pdf")
    scan_doc.close()
    LABELS["04_scanned_doc.pdf"] = {
        "file_type": "PDF",
        "page_count": 1,
        "annotations": [{"page": 1, "type": "PHONE", "note": "01_shipping_label.png와 동일 내용"}],
    }

    # 5. 전자·스캔 혼합 PDF (1페이지 전자, 2페이지 스캔)
    hybrid_doc = fitz.open()
    p1 = hybrid_doc.new_page(width=595, height=842)
    p1.insert_text((50, 100), "Page 1: Electronic Text - Phone: 010-0000-7777", fontsize=14)
    p2 = hybrid_doc.new_page(width=595, height=842)
    p2.insert_image(fitz.Rect(40, 40, 555, 420), filename=str(FILES_DIR / "02_receipt.png"))
    hybrid_doc.save(FILES_DIR / "05_hybrid_doc.pdf")
    hybrid_doc.close()
    LABELS["05_hybrid_doc.pdf"] = {
        "file_type": "PDF",
        "page_count": 2,
        "annotations": [
            {"page": 1, "type": "PHONE", "bbox": [280, 85, 420, 105]},
            {"page": 2, "type": "CARD", "note": "02_receipt.png 영역"},
        ],
    }

    # 6. 회전 페이지 + CropBox가 다른 PDF (좌표 일치 검증용)
    rot_doc = fitz.open()
    rp1 = rot_doc.new_page(width=595, height=842)
    rp1.insert_text((100, 120), "Rotated 90deg - Phone: 010-0000-3333", fontsize=14)
    rp1.set_rotation(90)  # 90도 회전 적용

    rp2 = rot_doc.new_page(width=595, height=842)
    rp2.set_cropbox(fitz.Rect(50, 50, 545, 792))  # MediaBox와 다른 CropBox 설정
    rp2.insert_text((100, 120), "Custom CropBox - Email: crop@example.com", fontsize=14)
    rot_doc.save(FILES_DIR / "06_rotated_cropbox.pdf")
    rot_doc.close()
    LABELS["06_rotated_cropbox.pdf"] = {
        "file_type": "PDF",
        "page_count": 2,
        "annotations": [
            {"page": 1, "type": "PHONE", "note": "90도 회전 페이지"},
            {"page": 2, "type": "EMAIL", "note": "CropBox 오프셋(50, 50) 적용 페이지"},
        ],
    }

    # 12-1. 암호화된 PDF (오류 처리 테스트용)
    enc_doc = fitz.open()
    enc_doc.new_page().insert_text((50, 50), "Encrypted PDF")
    enc_doc.save(
        FILES_DIR / "12_encrypted.pdf",
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw="1234",
        owner_pw="1234",
    )
    enc_doc.close()

    # 12-2. 11페이지 PDF (페이지 수 초과 오류 처리 테스트용)
    over_doc = fitz.open()
    for i in range(11):
        over_doc.new_page().insert_text((50, 50), f"Page {i + 1} / 11")
    over_doc.save(FILES_DIR / "12_over_11pages.pdf")
    over_doc.close()


def create_id_card_mockup():
    """7. 신분증·외국인등록증 모형 (가짜 얼굴 도형 + ID 영역)"""
    img = Image.new("RGB", (850, 540), "#eef5ff")
    draw = ImageDraw.Draw(img)
    font_title = get_korean_font(28)
    font_body = get_korean_font(22)
    ann = []

    draw.rectangle([15, 15, 835, 525], outline="#336699", width=4)
    draw.text((40, 35), "테스트용 신분증 모형 (실제 문서 아님)", font=font_title, fill="#113355")

    # 가짜 얼굴 모형 (단순 도형으로 대체)
    draw.rectangle([580, 110, 780, 360], fill="#d9d9d9", outline="gray", width=2)
    draw.ellipse([630, 140, 730, 240], fill="#f2c9a0", outline="black")  # 얼굴 윤곽
    draw.arc([610, 250, 750, 360], start=180, end=360, fill="#333333", width=4)  # 어깨
    ann.append({"type": "FACE", "bbox": [580, 110, 780, 360], "text_hint": "MOCK_FACE"})

    draw.text((40, 130), "성명:", font=font_body, fill="black")
    draw_text_and_record(draw, (120, 130), "홍테스트", font_body, "NAME", ann)

    # 보안상 스크립트에 실제 형식의 주민번호 숫자를 하드코딩하지 않고 환경변수 또는 플레이스홀더 사용
    test_id_text = os.getenv("TEST_SYNTHETIC_ID", "[TEST-ID-PLACEHOLDER]")
    draw.text((40, 190), "등록번호:", font=font_body, fill="black")
    draw_text_and_record(draw, (160, 190), test_id_text, font_body, "RRN", ann)

    draw.text((40, 250), "주소:", font=font_body, fill="black")
    draw_text_and_record(draw, (120, 250), "세종특별자치시 가상로 99", font_body, "ADDRESS", ann)

    filename = "07_id_card_mockup.png"
    img.save(FILES_DIR / filename)
    LABELS[filename] = {"file_type": "IMAGE", "page_count": 1, "annotations": ann}


def create_date_and_messenger_docs():
    """8~9. 생년월일/일반날짜 문서 및 메신저 캡처 모형"""
    font = get_korean_font(22)

    # 8-1. 생년월일 포함 문서 (앵커 있음 -> 탐지 대상)
    img1 = Image.new("RGB", (700, 300), "white")
    d1 = ImageDraw.Draw(img1)
    ann1 = []
    d1.text((40, 60), "회원 가입 신청서 (테스트)", font=font, fill="black")
    d1.text((40, 130), "생년월일:", font=font, fill="black")
    draw_text_and_record(d1, (160, 130), "1999-05-15", font, "BIRTH_DATE", ann1)
    img1.save(FILES_DIR / "08_birth_date_doc.png")
    LABELS["08_birth_date_doc.png"] = {"file_type": "IMAGE", "page_count": 1, "annotations": ann1}

    # 8-2. 일반 날짜만 있는 문서 (앵커 없음 -> 미탐지여야 정상)
    img2 = Image.new("RGB", (700, 300), "white")
    d2 = ImageDraw.Draw(img2)
    d2.text((40, 60), "공지사항 (일반 날짜만 포함)", font=font, fill="black")
    d2.text((40, 130), "행사 일정: 2026-12-25 예정", font=font, fill="black")
    img2.save(FILES_DIR / "08_normal_date_only.png")
    LABELS["08_normal_date_only.png"] = {"file_type": "IMAGE", "page_count": 1, "annotations": []}

    # 9. 메신저 캡처 모형 (NER 탐지용)
    img3 = Image.new("RGB", (600, 450), "#b2c7d9")
    d3 = ImageDraw.Draw(img3)
    ann3 = []
    d3.rounded_rectangle([30, 40, 520, 150], radius=12, fill="white")
    d3.text((50, 60), "안녕하세요, 담당자 ", font=font, fill="black")
    draw_text_and_record(d3, (260, 60), "이테스트", font, "NAME", ann3)
    d3.text((50, 100), "연락처는 ", font=font, fill="black")
    draw_text_and_record(d3, (150, 100), "010-0000-4321", font, "PHONE", ann3)

    d3.rounded_rectangle([80, 200, 560, 310], radius=12, fill="#ffeb33")
    d3.text((100, 220), "입금 계좌 안내드립니다.", font=font, fill="black")
    draw_text_and_record(d3, (100, 260), "110-123-456789", font, "ACCOUNT", ann3)

    img3.save(FILES_DIR / "09_messenger_capture.png")
    LABELS["09_messenger_capture.png"] = {"file_type": "IMAGE", "page_count": 1, "annotations": ann3}


def create_exif_and_large_images():
    """10~11. GPS EXIF·회전 EXIF 사진 및 8MB 초과 고해상도 사진 생성"""
    # 10. EXIF 회전(Orientation=6: 90도 시계방향) + 기기 정보(Make/Model) 포함 JPEG
    img_exif = Image.new("RGB", (800, 600), "white")
    draw = ImageDraw.Draw(img_exif)
    draw.text((50, 50), "EXIF Orientation=6 & Metadata Test", font=get_korean_font(26), fill="black")
    exif = img_exif.getexif()
    exif[271] = "TestCameraMake"   # Make
    exif[272] = "TestCameraModel"  # Model
    exif[274] = 6                  # Orientation (세로 사진 회전 태그)
    img_exif.save(FILES_DIR / "10_exif_rotated.jpg", exif=exif)
    LABELS["10_exif_rotated.jpg"] = {
        "file_type": "IMAGE",
        "page_count": 1,
        "annotations": [],
        "note": "EXIF Orientation=6 및 기기 메타데이터 제거 검증용",
    }

    # 11. 8MB 이상 사진 (브라우저 4MB 이하 사본 축소 검증용)
    # 노이즈 패턴을 넣어 압축률을 낮춤으로써 8MB 이상 JPEG 생성
    large_path = FILES_DIR / "11_large_over_8mb.jpg"
    raw_bytes = os.urandom(3600 * 2400 * 3)
    large_img = Image.frombytes("RGB", (3600, 2400), raw_bytes)
    large_img.save(large_path, format="JPEG", quality=98)
    LABELS["11_large_over_8mb.jpg"] = {
        "file_type": "IMAGE",
        "page_count": 1,
        "annotations": [],
        "note": f"크기 약 {large_path.stat().st_size / (1024 * 1024):.1f}MB (브라우저 축소 검증용)",
    }


def create_invalid_files():
    """12-3, 12-4. 손상 파일 및 확장자 위조 파일 생성 (매직 바이트 검증용)"""
    # 손상된 PNG 파일
    (FILES_DIR / "12_corrupted.png").write_bytes(b"\x89PNG\r\n\x1a\nCORRUPTED_DATA")
    # 텍스트 파일인데 확장자만 .jpg로 위조한 파일
    (FILES_DIR / "12_fake_extension.jpg").write_text("This is plain text, not a JPEG.", encoding="utf-8")


def main():
    create_shipping_label()
    create_receipt()
    create_pdfs()
    create_id_card_mockup()
    create_date_and_messenger_docs()
    create_exif_and_large_images()
    create_invalid_files()

    # 정답 라벨 JSON 파일 저장
    labels_path = BASE_DIR / "labels.json"
    labels_path.write_text(json.dumps(LABELS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"생성 완료! 총 {len(list(FILES_DIR.iterdir()))}개 파일과 {labels_path.name}이 저장되었습니다.")


if __name__ == "__main__":
    main()