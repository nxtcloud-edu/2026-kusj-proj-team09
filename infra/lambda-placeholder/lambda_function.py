"""탐지 워커 자리표시자 (#10).

실제 탐지 코드(#25)가 들어오기 전에 배포, 갱신, 호출 흐름을 확인하는 용도다.
입력(event)을 기록하거나 반환하지 않는다.
"""


def lambda_handler(event, context):
    return {"ok": True, "placeholder": True}
