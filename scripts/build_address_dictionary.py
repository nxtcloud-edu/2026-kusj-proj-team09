"""국토교통부 전국 법정동 CSV에서 주소 탐지용 지명과 인접한 행정구역을 추출한다.

https://www.data.go.kr/data/15063424/fileData.do (2026-06-30, 이용허락범위 제한 없음)
사용법: python scripts/build_address_dictionary.py 전국법정동.csv
"""

import argparse
import csv
import re
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / "lambda-worker" / "korean_regions.txt"


def build(source):
    # 동일한 상위 행정구역끼리 묶는다. 코드, 날짜, 폐지 이력은 런타임에 필요 없다.
    children = defaultdict(set)
    with source.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            province = row["시도명"].strip()
            city = row["시군구명"].strip()
            # 성남시분당구 → 성남시 / 분당구
            city = re.sub(r"(?<=시)(?=.+구$)", " ", city)
            town = row["읍면동명"].strip()
            village = re.sub(r"\([^()]*\)", "", row["리명"]).strip()
            path = [province, *city.split(), town]
            if village:
                children[("리", town)].add(village)
            for parent, child in pairwise(path):
                if child:
                    children[("지역", parent)].add(child)
    if len(children) < 1000 or "역삼동" not in children["지역", "강남구"]:
        raise ValueError("법정동 CSV의 형식과 범위를 확인하세요.")
    with OUTPUT.open("w", encoding="utf-8", newline="\n") as out:
        for (level, parent), names in sorted(children.items()):
            print(level, parent, *sorted(names), file=out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    build(parser.parse_args().csv)
