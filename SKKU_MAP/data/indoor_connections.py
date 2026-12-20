"""Floor-plan connections for visitor guidance, independent of live routing."""


BRIDGE_SOURCES = (
    ("국립중앙도서관 캠퍼스 투어 자료의 공학관 구름다리",
     "https://nl.go.kr/seoji/contents/S80100000000.do?isbn=9791158847395"),
    ("구름다리 양끝 층 참고 자료",
     "https://namu.moe/w/성균관대학교/자연과학캠퍼스#s-2.8.3"),
)
LIBRARY_ENTRANCE_SOURCES = (
    ("성균웹진 삼성학술정보관 이용 안내",
     "https://www.skku.edu/skkuzine/section/coverStory.do?articleNo=117619"),
    ("총학생회 1층 후문·지하 1층 게이트 안내",
     "https://student.skku.edu/student/notice3.do?articleNo=64346&mode=view"),
)
LIBRARY_ENTRANCE_GUIDE = (
    "삼성학술정보관(디도) 48동은 1층 정문·후문과 지하 1층 열람실 A/B 게이트를 이용합니다. "
    "후문 추가 개방은 학술정보관이 지정한 시험 기간에 적용되며, 일반 야간·공휴일에는 지하 1층 A/B 게이트 안내를 확인하세요. "
    "도서관 게이트에서는 모바일 학생증 또는 출입증을 사용합니다. "
    "지도는 1층 북쪽·남쪽 출입구까지 안내합니다. 보행로와 문 사이 구간은 추정이며 개방 여부는 현장에서 확인하세요."
)
LIBRARY_APPROACH = "삼성학술정보관 주변 보행 접근점 (출입문 위치 미확정)"
SCIENCE_BUILDINGS = frozenset({"31", "32", "51", "61", "62"})
SCIENCE_ENTRANCE_SOURCES = (
    ("학교 자연과학대학 1층 출입문 안내도",
     "https://cscience.skku.edu/eng_cscience/resource/useful.do?articleNo=33343&attachNo=19751&mode=download"),
)
ENGINEERING_FIRST = frozenset({"21", "22", "23"})
ENGINEERING_SECOND = frozenset({"25", "26", "27"})
ACCESSIBLE_RESTROOM_BUILDINGS = ("33", "53", "81", "83", "22", "23", "25", "26", "27", "72", "05", "71",
                                 "48", "31", "62", "98", "95")
ACCESSIBLE_RESTROOM_SOURCE = ("장애학생지원센터 자연과학캠퍼스 편의시설 안내",
                              "https://support.skku.edu/support/convenience_suwon.do")
ENGINEERING_ENTRANCE_SOURCE = ("학교 자산관리처 26동 1층 출입구 안내",
                               "https://ice.skku.edu/ice/notice_grad.do?articleNo=208548&attachNo=178236&mode=download#page=2")


# 공학관 구름다리 연결 정보 결정
def engineering_bridge(origin_wings, destination_wings):
    if origin_wings <= ENGINEERING_SECOND and destination_wings <= ENGINEERING_FIRST:
        return "25동 2층 → 23동 3층"
    if origin_wings <= ENGINEERING_FIRST and destination_wings <= ENGINEERING_SECOND:
        return "23동 3층 → 25동 2층"
    return ""


# 건물 사이에 이용할 수 있는 통로 안내
def passage_guide(origin, destination, level=None):
    """Return the ordered wings, floor sequence, and its supporting evidence."""
    pair = {origin, destination}
    for wings, floor in ((('21', '22', '23'), 3), (('25', '26', '27'), 2)):
        if pair <= set(wings) and len(pair) == 2:
            direction = wings if wings.index(origin) < wings.index(destination) else wings[::-1]
            sequence = direction[direction.index(origin):direction.index(destination) + 1]
            steps = " → ".join(f"{wing}동 {floor}층" for wing in sequence)
            return sequence, (f"{steps}. 같은 층의 연결 복도로 이동합니다. 개방 상태는 현장 안내를 확인하세요."), ()

    if engineering_bridge({origin}, {destination}):
        across_bridge = ('21', '22', '23', '25', '26', '27')
        direction = across_bridge if origin in ENGINEERING_FIRST else across_bridge[::-1]
        sequence = direction[direction.index(origin):direction.index(destination) + 1]
        steps = " → ".join(f"{wing}동 {3 if wing in ENGINEERING_FIRST else 2}층" for wing in sequence)
        return sequence, (f"{steps}. 23동↔25동 구름다리와 이어지는 복도로 이동합니다. "
                          "출입 위치는 현장 표지에서 확인하세요."), BRIDGE_SOURCES

    if len(pair) != 2 or not pair <= SCIENCE_BUILDINGS:
        return None
    chain = ("31", "32", "51", "61", "62")
    if chain.index(origin) > chain.index(destination):
        chain = chain[::-1]
    sequence = chain[chain.index(origin):chain.index(destination)+1]
    biotech = pair == {"61", "62"}
    available = (1, 2, 3) if biotech else (2, 3)
    if level is not None and level not in available:
        return (origin, destination), "해당 층에서 이어지는 실내 통로는 확인되지 않았습니다. " + (
            "1·2·3층 연결도를 확인하세요." if biotech else "2·3층 연결도를 확인하세요."), ()
    floor = level or (1 if biotech else 3)
    steps = " → ".join(f"{wing}동 {floor}층" for wing in sequence)
    detail = ("1·2·3층 모두 사선 복도가 이어집니다." if biotech else
              "2층과 3층에 연결 통로가 있습니다. 일부 연결부에는 계단이 있습니다.")
    if {"32","51"} <= set(sequence):
        detail += " 32동과 51동 사이는 " + ("32215호와 51207호" if floor==2 else "32316호와 51308호") + " 쪽 연결부를 이용하세요."
    return (origin, destination), f"{steps}. {detail}", SCIENCE_ENTRANCE_SOURCES if biotech and floor==1 else ()
