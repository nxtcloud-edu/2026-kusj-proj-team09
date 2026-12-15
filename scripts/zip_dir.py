"""디렉터리를 Lambda용 zip으로 묶는다(`build_lambda_zip.ps1`이 호출).

Windows 기본 압축 도구는 항목 경로 구분자나 권한 비트가 Lambda와 맞지 않을 수 있어 직접 만든다.
- 항목 경로는 `/`, 파일 권한은 0644(공유 라이브러리 `.so`는 0755), 디렉터리는 0755.
- 압축 해제 크기(각 항목 크기의 합)와 zip 크기를 마지막 줄에 `unzipped=<바이트> zip=<바이트>`로 출력한다.

사용법: python scripts/zip_dir.py <입력 디렉터리> <출력 zip>
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main(src: Path, out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    unzipped = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(src.rglob("*")):
            rel = path.relative_to(src).as_posix()
            if path.is_dir():
                info = zipfile.ZipInfo(rel + "/")
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
                continue
            info = zipfile.ZipInfo.from_file(path, rel)
            mode = 0o755 if ".so" in path.name else 0o644
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            data = path.read_bytes()
            unzipped += len(data)
            zf.writestr(info, data, compresslevel=9)
    print(f"unzipped={unzipped} zip={out.stat().st_size}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
