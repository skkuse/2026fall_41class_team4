"""Shuttle timetables and designated smoking areas from campus notices."""

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
import re

from data.restaurant_distance import distance
from backend.navigation.routing import KST
from backend.storage.repository import building_places


INTERCAMPUS = ("학교 인·자 셔틀 시간표", "https://www.skku.edu/skku/campus/support/welfare_12.do?mode=hnView&srId=52")
SEMESTER = ("학교 2026년 학사일정", "https://www.skku.edu/skku/edu/bachelor/ca_de_schedule.do")
PILOT = ("학교 통학 셔틀 시범운행 공지", "https://sgallery.skku.edu/skku/campus/skk_comm/notice06.do?articleNo=140492&mode=view")
STOP_PHOTOS = ("학교 외부역 승차장 사진·지도", "https://www.skku.edu/skku/campus/skk_comm/notice01.do?articleNo=140492&attachNo=118913&mode=download")
CLASS_SHUTTLE = ("학부대학 금요일 교차수강 셔틀", "https://professor.skku.edu/hakbu/notice_total.do?itemId=51EBAD7BBBA131C19F83D4E92EC736FFYYJYGY&link=&mode=view&viewBoardId=138886")
SEOUL_LOCAL = ("학교 인사캠 순환 셔틀 안내", "https://www.skku.edu/skku/campus/support/welfare_12.do?mode=hView&srId=52")
SMOKING_FAQ = ("총학생회 흡연구역 목록", "https://student.skku.edu/student/FAQ.do")
SMOKING_MAP = ("총학생회 현장 사진·위치도", "https://student.skku.edu/_res/student/etc/56_sure_final.pdf#page=31")
N_CLOSURE = ("총학생회 N센터 흡연구역 폐쇄 공지", "https://student.skku.edu/student/notice3.do?mode=view&articleNo=53991")

TERM_START = date(2026, 8, 31)
PILOT_START = date(2026, 10, 19)
TERM_END = date(2026, 12, 18)
SUWON_STOP = "N센터 건너편 정규 인·자 셔틀 승차장"
SEOUL_STOP = "학생회관 버스 주차장(600주년기념관 맞은편)"
SUWON_DROPS = "N센터 인근 → CNS센터 → 산학협력센터 인근 → 학생회관 인근"
COMMON_HOURS = "10:00 · 12:00 · 13:30 · 15:00 · 16:30 · 18:15"
CLASS_HOURS = "08:00 · 08:20 · 10:00 · 10:10 · 10:30 · 12:00 · 12:10 · 12:30 · 14:00 · 14:20 · 16:20 · 18:10"


@dataclass(frozen=True)
class CommuterRoute:
    boarding: tuple[tuple[str, str, str], ...]
    returns: str
    dropoffs: tuple[str, ...] = ()


COMMUTER = (
    CommuterRoute(
        (("정자역", "3번 출구 파리바게뜨 앞", "07:45 · 09:20 · 11:00"),
         ("미금역", "8번 출구에서 20m 이동, 새마을금고 앞", "07:48 · 09:23 · 11:03")),
        "16:30 · 18:30 · 20:30",
    ),
    CommuterRoute(
        (("잠실역", "4번 출구에서 100m 이동, 하이마트 앞", "07:30 · 10:20"),),
        "18:00 · 21:00", ("복정역", "가락시장역", "송파역", "잠실역"),
    ),
    CommuterRoute(
        (("도곡역", "1번 출구에서 50m 앞", "07:40 · 09:40"),), "16:30 · 18:45",
    ),
    CommuterRoute(
        (("강남역", "5번 출구 삼성화재 서초사옥 앞", "07:40 · 08:55 · 10:25 · 11:55"),
         ("양재역", "2번 출구에서 약 10m 앞", "07:45 · 09:00 · 10:30 · 12:00")),
        "17:00 · 18:00 · 19:15 · 20:15",
    ),
    CommuterRoute(
        (("광교중앙역", "4번 출구에서 50m 앞", "08:00 · 08:30 · 09:00 · 09:30 · 10:00 · 10:30"),),
        "16:30 · 17:00 · 17:30 · 18:00 · 18:30 · 19:00",
    ),
)
SMOKING_AREAS = (
    ("기숙사 인관", "등나무 쉼터 앞", "91"),
    ("기숙사 예관", "건물 앞 벤치", "93"),
    ("학생회관", "버스 승강장 뒤 등나무 쉼터", "03"),
    ("제2공학관", "중앙정원", "26"),
    ("제2종합연구동", "건물 뒤쪽 공간", "83"),
    ("기숙사 신관", "기숙사 맞은편 잔디밭", "98"),
    ("스포츠단 체육관", "중앙 벤치", "72"),
    ("수성관", "주경기장 출입구 맞은편 계단 입구", "05"),
    ("삼성학술정보관", "킹고광장 사이 벤치", "48"),
    ("산학협력센터·제2공학관", "두 건물 사이 주차장 앞", "85"),
    ("기숙사 지관", "지관 지정 구역", "95"),
    ("제2공학관 27동", "뒷문 왼편 벤치", "27"),
    ("제1공학관 21동", "건물 뒤편 벤치", "21"),
    ("기초학문관·제2과학관", "두 건물 사이 화단의 지정 범위", "51"),
    ("제1종합연구동", "건물 뒤편 벤치", "81"),
    ("화학관·반도체관·약학관", "세 건물 뒤편 벤치", "33"),
)


# 안내 문구와 장소를 검색 결과로 묶기
def make_result(query, analysis, text, sources, places=(), columns=(), rows=()):
    places = list(places)
    answer = {"text": text, "sources": [{"title": title, "url": url} for title, url in sources],
              "references": [{"kind": "building", "id": place["id"]} for place in places], "show_pins": bool(places)}
    if rows:
        answer["table"] = {"columns": columns, "rows": rows}
    return {"query": asdict(replace(query, kind="facility")), "analysis": {**analysis, "source": "campus-advisory"},
            "match_type": "exact", "places": places, "relaxed_conditions": [], "message": "", "answer": answer}


# 정규 셔틀 시간표 구성
def regular_rows(question, inbound, outbound, day):
    if day < TERM_START or day > TERM_END:
        return []
    if (re.search(r"토요일|일요일|주말|공휴일", question) or
            re.search(r"오늘|내일", question) and day.weekday() >= 5):
        hours = "평일 시간표만 게시"
    elif re.search(r"금요일", question) or re.search(r"오늘|내일", question) and day.weekday() == 4:
        hours = f"08:00 · {COMMON_HOURS}"
    elif re.search(r"(월|화|수|목)요일", question) or re.search(r"오늘|내일", question):
        hours = f"07:00 · {COMMON_HOURS}"
    else:
        hours = f"월~목 07:00 / 금 08:00, 이후 공통 {COMMON_HOURS}"
    return [(line, stop, hours) for line, stop, enabled in (
        ("정규 인사캠 → 자과캠", SEOUL_STOP, inbound), ("정규 자과캠 → 인사캠", SUWON_STOP, outbound)
    ) if enabled]


# 통학 셔틀 운행 정보 정리
def commuter_rows(routes, station, inbound, outbound):
    rows = []
    for route in routes:
        route_name = " → ".join(item[0] for item in route.boarding)
        if inbound:
            for stop, place, times in route.boarding:
                if station and stop != station:
                    continue
                rows.append((f"시범 {route_name} → 자과캠", f"{stop} {place}", times))
        if outbound:
            stops = " → ".join(route.dropoffs) if route.dropoffs else "·".join(item[0] for item in route.boarding)
            rows.append((f"시범 자과캠 → {stops}", SUWON_STOP, route.returns))
    return rows


# 셔틀 질문별 승차 위치와 시간 안내
def shuttle_answer(query, analysis, question, by_number, today):
    day = today + timedelta(days=1) if "내일" in question else today
    stations = dict.fromkeys(stop.removesuffix("역") for route in COMMUTER
                             for stop in (*(boarding[0] for boarding in route.boarding), *route.dropoffs))
    station_key = next((name for name in stations if name in question), "")
    if not station_key and "광교" in question:
        station_key = "광교중앙"
    station = station_key + "역" if station_key else ""
    seoul = r"(?:인사캠|인문사회과학캠퍼스|명륜|서울)"
    suwon = r"(?:자과캠|자연과학캠퍼스|학교|수원|N센터)"
    inbound_only = bool(re.search(rf"{seoul}(?:출발|에서)|{suwon}(?:으로|로)?가는|등교", question, re.I) or station and
                        (station + "에서" in question or station.removesuffix("역") + "에서" in question))
    outbound_only = bool(re.search(rf"{suwon}(?:출발|에서)|{seoul}(?:으로|로)?가는|하교", question, re.I) or station and
                         (station + "가는" in question or station.removesuffix("역") + "가는" in question))
    inbound, outbound = not outbound_only or inbound_only, not inbound_only or outbound_only
    ncenter = [by_number["86"]] if "86" in by_number else []
    columns = ("노선·방향", "승차 위치", "출발 시각(KST)")

    if "혜화" in question or "인사캠순환" in question:
        return make_result(query, analysis,
                           "인사캠 순환 셔틀은 혜화역 1번 출구에서 탈 수 있습니다. 교통카드 요금은 400원입니다.",
                           [SEOUL_LOCAL],
                           columns=("운행 경로", "운행시간"),
                           rows=[("혜화역 1번 출구 → 학교 진입로 앞 → 정문 → 600주년기념관 → 농구장 옆 정차소",
                                  "월~금 학기 중 07:00~23:00 / 방학 07:00~19:00. 공휴일·학교 휴일 제외.")])
    if re.search(r"교차수강|학부대학|고명북|창융디", question):
        if not TERM_START <= day <= TERM_END:
            return make_result(query, analysis, "등록한 2026년 2학기 학부대학 셔틀 시간표의 적용 기간이 아닙니다.",
                               [CLASS_SHUTTLE, SEMESTER])
        rows = [(line, stop, CLASS_HOURS) for line, stop, enabled in (
            ("학부대학 인사캠 → 자과캠", "인사캠 학생회관 앞", inbound),
            ("학부대학 자과캠 → 인사캠", "자과캠 N센터 앞", outbound)
        ) if enabled]
        return make_result(query, analysis,
                           "학부대학 교차수강 셔틀은 학기 중 금요일에 별도로 운영됩니다. "
                           "교차수강생이 우선이고 남은 자리가 있으면 일반 학생도 탑승할 수 있습니다. "
                           "자과캠에서는 N센터 앞과 CNS센터 앞에서 내립니다. 지도는 N센터 기준점입니다.",
                           [CLASS_SHUTTLE], ncenter, columns, rows)
    if missing := re.search(r"사당|성균관대역|수원역", question):
        return make_result(query, analysis, f"{missing[0].removesuffix('역')}역은 등록한 성균관대 자연과학캠퍼스 셔틀 승차장이 아닙니다. "
                           "정규 인·자 셔틀이나 학교 통학 셔틀 공지에서 이용 가능한 노선을 확인해 주세요.",
                           [INTERCAMPUS, PILOT])

    pilot_only = bool(station or re.search(r"시범|통학", question))
    regular_only = not pilot_only and bool(
        re.search(rf"정규|인자|자인|캠퍼스간|{seoul}", question))
    rows = []
    sources = []
    descriptions = []
    if not pilot_only:
        regular = regular_rows(question, inbound, outbound, day)
        rows.extend(regular)
        sources.extend([INTERCAMPUS, SEMESTER])
        descriptions.append("정규 인·자 셔틀은 2026년 2학기 공지 기준 무료이며 양방향 출발 시각이 같습니다."
                            if regular else "등록한 정규 인·자 셔틀 시간표는 2026년 2학기 자료입니다. 다음 운행 일정은 학교 공지에서 확인해 주세요.")
    if not regular_only:
        applicable = PILOT_START <= day <= TERM_END
        if not applicable:
            descriptions.append("등록한 통학 셔틀 시범운행은 2026년 10월 19일부터 12월 18일까지입니다. 이후 운행은 학교 공지에서 확인해 주세요.")
        elif re.search(r"토요일|일요일|주말|공휴일", question) or (
                re.search(r"오늘|내일", question) and day.weekday() >= 5):
            descriptions.append("통학 시범 셔틀은 공지상 주말과 공휴일에는 운행하지 않습니다.")
        else:
            routes = [route for route in COMMUTER if not station or station in route.dropoffs or
                      any(stop == station for stop, _, _ in route.boarding)]
            rows.extend(commuter_rows(routes, station, inbound, outbound))
            descriptions.append("통학 셔틀 시범운행은 2026년 12월 18일까지 평일만 운영합니다. "
                                "본교 학생·교직원이 킹고M QR로 무료 탑승합니다. "
                                f"등교 차량의 교내 하차 순서는 {SUWON_DROPS}입니다.")
            if station and not any(stop == station for route in routes for stop, _, _ in route.boarding):
                descriptions.append(f"{station}은 잠실 하교 노선의 하차 정류장입니다.")
        sources.extend([PILOT, STOP_PHOTOS])
    if rows:
        descriptions.append("시간은 공지의 출발 예정 시각이며 교통 상황에 따라 달라집니다.")
    if rows and any(SUWON_STOP == stop for _, stop, _ in rows):
        descriptions.append("지도에 표시한 N센터는 승차장을 찾기 위한 기준 건물입니다.")
    return make_result(query, analysis, "\n".join(descriptions), sources,
                       ncenter if any(SUWON_STOP == stop for _, stop, _ in rows) else [], columns, rows)


# 흡연구역 위치와 대체 장소 안내
def smoking_answer(query, analysis, question, buildings, by_number, normalize):
    sources = [SMOKING_FAQ, SMOKING_MAP, N_CLOSURE]
    if re.search(r"인사캠|인문사회과학캠퍼스|명륜", question):
        return make_result(query, analysis, "인문사회과학캠퍼스의 지정 구역은 총학생회 FAQ에서 확인할 수 있습니다.",
                           [SMOKING_FAQ])
    rows = SMOKING_AREAS
    if "n센터" in question:
        text = "N센터 흡연구역은 총학생회가 폐쇄를 공지했습니다. 가까운 대체 구역으로 화학관과 제1종합연구동 뒤편 벤치를 안내합니다."
        rows = tuple(row for row in rows if row[2] in {"33", "81"})
    elif re.search(r"(?<!\d)(?:제)?[12]공(?:학관)?", question) and not re.search(r"(?:21|27)동", question):
        wing = "1" if re.search(r"(?<!\d)(?:제)?1공", question) else "2"
        rows = tuple(row for row in rows if f"제{wing}공학관" in row[0])
        text = f"총학생회 자료에 표시된 제{wing}공학관 인근 지정 흡연구역입니다."
    else:
        scoped = [row for row in rows if normalize(row[0]) in question or
                  re.search(rf"(?<!\d){row[2]}동", question)]
        if not scoped:
            for reference in buildings:
                names = [reference["name"], *reference["aliases"]]
                if any(len(key := normalize(name)) >= 2 and key in question for name in names):
                    if re.search(r"가까|근처|주변|인근", question) and reference["latitude"] is not None and reference["longitude"] is not None:
                        point = (reference["latitude"], reference["longitude"])
                        anchors = {key: (place["latitude"], place["longitude"]) for key, place in by_number.items()
                                   if place["latitude"] is not None and place["longitude"] is not None}
                        scoped = sorted((row for row in rows if row[2] in anchors),
                                        key=lambda row: distance(point, anchors[row[2]]))[:3]
                    else:
                        scoped = [row for row in rows if row[2] == reference["building_no"]]
                    if scoped:
                        break
        rows = scoped or rows
        text = ("총학생회 목록과 폐쇄 공지를 함께 확인한 교내 지정 흡연구역입니다." if not scoped else
                "총학생회 자료에서 요청한 위치와 관련된 지정 흡연구역입니다.")
    text += "\n지도는 주변 건물과 위치 기준점을 표시합니다. 실제 범위는 총학생회 사진·위치도와 현장 표지에서 확인하세요."
    places = [by_number[number] for number in dict.fromkeys(row[2] for row in rows) if number in by_number]
    return make_result(query, analysis, text, sources, places, ("주변 건물", "지정 구역 설명"),
                       [(area, detail) for area, detail, _ in rows])


# 질문에 맞는 교통 또는 흡연 안내 선택
def campus_advisory_result(db, query, analysis, normalize, *, today=None):
    question = normalize(query.text)
    smoking = re.search(r"흡연|담배.*피", question)
    shuttle = re.search(r"셔틀|스쿨버스|통학버스|(?:인자|자인)버스", question)
    if not (smoking or shuttle):
        return None
    buildings = building_places(db)
    by_number = {place["building_no"]: place for place in buildings if place["building_no"]}
    if smoking:
        return smoking_answer(query, analysis, question, buildings, by_number, normalize)
    return shuttle_answer(query, analysis, question, by_number, today or datetime.now(KST).date())
