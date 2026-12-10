"""탐지 데모 실행: `python -m scripts.detect_demo [--lambda | --local] [--port 8765]` (레포 루트에서)."""

from __future__ import annotations

import argparse
import sys

from .detector import LambdaDetector, LocalDetector
from .server import BANNERS, HOST, make_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.detect_demo", description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--lambda", dest="use_lambda", action="store_true", help="배포된 Lambda로 탐지(AWS 자격 증명 필요)")
    group.add_argument("--local", dest="use_local", action="store_true", help="lambda-worker 핸들러를 직접 호출(모델 파일 필요)")
    parser.add_argument("--port", type=int, default=8765, help="포트(기본 8765). 주소는 항상 127.0.0.1")
    return parser


def choose_detector(args):
    if args.use_local:
        if not LocalDetector.models_present():
            sys.exit("모델 파일이 없습니다. lambda-worker/README.md의 모델 준비를 먼저 하세요(MODEL_DIR).")
        return LocalDetector()
    problem = LambdaDetector.credential_problem()
    if problem is None:
        return LambdaDetector()
    if args.use_lambda:
        sys.exit(f"--lambda로 실행할 수 없습니다: {problem} --local로도 실행할 수 있습니다.")
    sys.exit(f"--lambda로 실행할 수 없습니다: {problem} AWS 없이 보려면 --local로 실행하세요(모델 파일 필요).")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    detector = choose_detector(args)
    server = make_server(detector, args.port)
    port = server.server_address[1]
    print(f"[{detector.mode}] {BANNERS[detector.mode]}")
    print(f"브라우저에서 http://{HOST}:{port}/ 를 여세요. 끝내려면 Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
