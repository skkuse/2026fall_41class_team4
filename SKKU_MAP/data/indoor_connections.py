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
    "현재 지도 경로는 건물 외부 보행 접근점까지만 안내합니다."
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


def engineering_bridge(origin_wings, destination_wings):
    if origin_wings <= ENGINEERING_SECOND and destination_wings <= ENGINEERING_FIRST:
        return "25동 2층 → 23동 3층"
    if origin_wings <= ENGINEERING_FIRST and destination_wings <= ENGINEERING_SECOND:
        return "23동 3층 → 25동 2층"
    return ""


def passage_guide(origin, destination):
    """Return the ordered wings, floor sequence, and its supporting evidence."""
    pair = {origin, destination}
    for wings, floors in ((('21', '22', '23'), "2~5층"), (('25', '26', '27'), "2~5층")):
        if pair <= set(wings) and len(pair) == 2:
            direction = wings if wings.index(origin) < wings.index(destination) else wings[::-1]
            sequence = direction[direction.index(origin):direction.index(destination) + 1]
            steps = " → ".join(f"{wing}동 2층" for wing in sequence)
            return sequence, (f"{steps}. 피난도에서 {floors} 같은 층의 연결 복도를 확인했습니다. "
                              "현장 출입 상태는 확인이 필요합니다."), ()

    across_bridge = ('23', '25', '26', '27')
    if len(pair) == 2 and '23' in pair and pair <= set(across_bridge):
        end = destination if origin == '23' else origin
        sequence = across_bridge[:across_bridge.index(end) + 1]
        if origin != '23':
            sequence = sequence[::-1]
        steps = " → ".join(f"{wing}동 {3 if wing == '23' else 2}층" for wing in sequence)
        return sequence, (f"{steps}. 23동↔25동을 잇는 구름다리를 지도에 표시합니다. "
                          "양끝의 정확한 출입 위치는 현장 표지에서 확인하세요. "
                          "제2공학관 2층 복도 연결은 피난도에서 확인했습니다."), BRIDGE_SOURCES

    if len(pair) != 2 or not pair <= SCIENCE_BUILDINGS:
        return None
    if pair == {'61', '62'}:
        return (origin, destination), (f"{origin}동 1층 → {destination}동 1층 연결 복도가 등록되어 있습니다. "
                                       "학교 공개 출입 시간표를 적용합니다."), SCIENCE_ENTRANCE_SOURCES
    if pair == {'31', '32'}:
        return (origin, destination), (f"{origin}동 3층 → {destination}동 3층 연결 복도가 있습니다. "
                                       "32동 32311호와 31동 31316호 앞을 잇고 연결부에 계단이 있습니다."), ()
    if "51" in pair and pair & {"61", "62"}:
        sequence = (("51", "61", "62") if "62" in pair else ("51", "61"))
        if origin != "51":
            sequence = sequence[::-1]
        steps = " → ".join(f"{wing}동 3층" for wing in sequence)
        return (origin, destination), f"{steps} 연결 복도가 있습니다. 일부 연결부에는 계단이 있습니다.", ()
    return (origin, destination), (
        "31·32동 3층과 51·61·62동 3층은 각각 실내로 이어집니다. "
        "두 구역 사이는 등록된 실외 보행로를 이용하며, 31·32·51동 1층 복도는 시간표에 따라 경로에 포함할 수 있습니다."
    ), SCIENCE_ENTRANCE_SOURCES
