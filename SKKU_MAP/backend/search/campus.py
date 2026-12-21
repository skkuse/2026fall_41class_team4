"""건물, 호실, 투어와 도보 경로에 관한 전용 조회."""

import re
import json
from functools import lru_cache
from backend.paths import ROOT
import unicodedata
from dataclasses import replace

from backend.navigation.endpoints import route_text
from backend.navigation.advisory import campus_advisory_result
from backend.navigation.guidance import (
    campus_access_result, indoor_guide_result, indoor_level_result, named_walking_result,
)
from backend.search.answers import campus_guide_result, notice, search_answer, search_result
from backend.search.query import normalize
from backend.search.ranking import building_label
from backend.search.terms import OUTSIDE_ANSWER, facility_target, in_building_lookup
from backend.storage.repository import building_places, facility_places
from data.campus_guides import LIBRARY_TOUR_KEYS, get_guide
from data.tour_stops import TOUR


@lru_cache(maxsize=1)
def restroom_floors():
    """방문자 지도에 이미 표시하는 도면 표식만 읽는다."""
    asset = ROOT / "campus_map" / "visitor-floor-plans.js"
    try:
        data = json.loads(asset.read_text("utf8").partition("=")[2].strip().rstrip(";"))
    except (OSError, ValueError):
        return {}
    floors = {}
    for key, plan in data.items():
        building, floor, _ = key.split("/", 2)
        if any(item.get("kind") == "restroom" for item in plan.get("features", [])):
            floors.setdefault(int(building), set()).add(floor)
    return floors


def restroom_answer(db, ctx):
    if "화장실" not in ctx.raw or re.search("장애인|휠체어|무장애|남자|여자|남성|여성", ctx.raw):
        return None
    _, ids, _, _ = facility_target(db, ctx.text, "화장실", "facility")
    if not ids:
        return None
    level = re.search(r"(지하|b)?(\d+)층", ctx.raw, re.I)
    wanted = ("B" + level[2] if level[1] else level[2] + "F") if level else None
    places, lines = [], []
    for place in building_places(db):
        if place["id"] not in ids:
            continue
        floors = restroom_floors().get(place["id"], set())
        if wanted:
            floors = floors & {wanted}
        if not floors:
            continue
        labels = [f"지하 {f[1:]}층" if f.startswith("B") else f"{f[:-1]}층"
                  for f in sorted(floors, key=lambda x: int(x.rstrip("F").replace("B", "-")))]
        places.append(place)
        lines.append(place["name"] + " " + "·".join(labels))
    if not places:
        return notice(ctx, "해당 건물과 층의 도면에서 일반 화장실 표식을 확인하지 못했습니다.", kind="facility")
    text = "도면에 화장실이 표시된 층입니다. " + ", ".join(lines) + ". 건물 상세에서 층별 도면을 확인하세요."
    refs = [{"kind": "building", "id": p["id"]} for p in places]
    return search_result(replace(ctx.query, kind="facility"), ctx.analysis, places,
                         {"text": text, "references": refs, "show_pins": True})


def local_campus_lookup(db, ctx):
    """출발지나 목적지를 추론할 필요가 없는 요청을 처리한다."""
    query, analysis = ctx.query, ctx.analysis
    text, use_ai = ctx.text, ctx.use_ai

    raw = normalize(text)
    if "투어" in raw and re.search(r"어디서보|어디에서.*보|어느탭|어떤탭|무슨탭|보는법", raw):
        return notice(ctx, "상단 캠퍼스 투어 탭을 누르면 추천 방문 순서와 각 건물 설명을 볼 수 있습니다.", kind="facility")

    if re.search(r"모바일학생증|전자학생증", raw) and re.search(r"앱|어플", raw) and not re.search(r"분실|재발급",raw):
        return campus_guide_result(db, text, analysis, get_guide(db, "student-id-mobile"))  # 모바일 학생증 앱 안내

    if use_ai and "지하철" in raw and re.search(r"노선|환승|시간표", raw):
        return notice(ctx, OUTSIDE_ANSWER, message=OUTSIDE_ANSWER)

    if ctx.ai_allowed and (ctx.intent or {}).get("scope") != "route":
        return building_lookup(db, ctx)


def campus_lookup(db, ctx):
    text, intent, analysis = ctx.text, ctx.intent, ctx.analysis
    query, can_review = ctx.query, ctx.ai_allowed
    proposed = (intent or {}).get("route")
    # 호실·층 경로를 먼저 계산해야 건물 출입구에서 경로가 끝나지 않는다.
    if analysis["fallback_reason"] != "private_input":
        if result := indoor_level_result(db, query, analysis, proposed):
            return result
    if result := local_campus_lookup(db, ctx):
        return result
    if intent and intent["scope"] == "route" and (facility_name := in_building_lookup(db, text)):
        ctx.intent = intent = {**intent, "scope": "facility", "target": "facility", "keyword": facility_name,
                  "route": None, "catalog": None}
        analysis["scope_resolution"] = "registered_facility"
        proposed = None
    room_lookup = re.search(r"(?:\d{2}[Bb]?\d{2,4})\s*호", text) and "에서" not in route_text(text, proposed)
    if room_lookup and intent and intent["scope"] == "route":
        ctx.intent = {**intent, "scope":"facility", "target":"room", "keyword":"", "route":None}

    raw = ctx.raw
    skip_shuttle = re.search(r"(?:셔틀(?:버스)?|통학버스)(?:은|는|을)?(?:말고|대신|제외)", raw)
    if not room_lookup and analysis["fallback_reason"] != "private_input":
        if not skip_shuttle and (advisory := campus_advisory_result(db, query, analysis, normalize)):
            return advisory  # 셔틀 또는 흡연구역 전용 답변

        if access := campus_access_result(db, query, analysis):
            return access  # 출입구와 이동 편의시설 안내

        if indoor_guide := indoor_guide_result(db, query, analysis, proposed):
            return indoor_guide  # 연결층과 구름다리를 이용한 실내 안내

        if named_route := named_walking_result(db, text, proposed):
            named_route["analysis"]["fallback_reason"] = analysis["fallback_reason"]
            # 출발지와 도착지를 이름으로 지정한 경로
            return named_route

        if study_room := named_study_room_result(db, query, analysis):
            return study_room  # 이름이 지정된 스터디룸

    if not can_review or skip_shuttle:
        return building_lookup(db, ctx, skip_shuttle)


def building_lookup(db, ctx, skip_shuttle=False):
    text, raw, query, analysis = ctx.text, ctx.raw, ctx.query, ctx.analysis
    term, requested = requested_buildings(db, text)  # [조기 반환 3] 건물명과 별칭을 먼저 대조한다.
    if skip_shuttle and re.search(r"서문|후문", raw) and "정문" not in raw and "북서문" not in raw:
        requested = [p for p in building_places(db) if normalize(p["name"]) in {"후문서문","후문(서문)"}]

    if requested:
        answer = search_answer(requested, "exact", "")
        alias = next((alias for alias in requested[0]["aliases"] if normalize(alias) == term), "")
        if len(requested) > 1:
            names = ", ".join(building_label(place) for place in requested)
            answer["text"] = f"‘{alias or term}’로 부르는 건물은 {names}입니다."
        if alias:
            analysis["source"] = "campus-alias"
        answer["show_pins"] = True

        return search_result(replace(query, kind="facility"), analysis, requested, answer)


def named_study_room_result(db, query, analysis):
    text = unicodedata.normalize("NFKC", query.text)
    number = re.search(r"스터디\s*(?:룸|실)\s*(\d{1,2})\s*[-–—−]\s*(\d{1,2})(?!\d)", text)
    if not number:
        return None
    term = "스터디룸" + "-".join(number.groups())
    _, buildings, rooms, _ = facility_target(db, text, "", "facility")
    places = [
        place for place in facility_places(db)
        if place["kind"] == "facility" and normalize(place["name"]) == normalize(term)
        and (place["building_id"] in buildings if buildings else place["building_no"] == "48")
        and (not rooms or normalize(place["room"] or "") in rooms)
    ]
    match_type = "exact" if places else "empty"
    message = "" if places else f"{term}에 해당하는 등록된 호실을 찾지 못했습니다."
    answer = search_answer(places, match_type, message)
    if places:
        answer["show_pins"] = True

    return search_result(replace(query, kind="facility", terms=term),
                         {**analysis, "source": "campus-room"}, places, answer, match_type, message)


# 질문에 언급된 건물 후보 추출
def requested_buildings(db, text):
    text = re.sub(r"^(?:성균관대(?:학교)?\s*)?(?:자연과학캠퍼스|자과캠)(?:에서|의)?\s*", "",
                  unicodedata.normalize("NFKC", text).strip())
    subject = re.fullmatch(
        r"(.+?)(?:은|는|이|가|의|을|를)?\s*"
        r"(?:어디(?:에\s*있)?(?:어요|나요|야|예요|인가요|인지|어|지)?|어디(?:에)?\s*있는지|"
        r"몇\s*동(?:이야|인가요)?|어느\s*동(?:이야|인가요)?|"
        r"(?:무슨|어떤|한|하나의)\s*(?:건물|곳)(?:이야|인가요)?|"
        r"뭐(?:야|예요|에요|임|지)|뭔(?:데|가요|지)|(?:무슨\s*)?뜻(?:이야|인가요|인지)?|"
        r"(?:건물\s*)?소개|설명|위치|주소|지도에\s*(?:찍어|표시해|보여))"
        r"(?:\s*(?:알려\s*줘|알려\s*주세요|해\s*줘|해\s*주세요|줘|주세요|가\s*뭐야|이\s*뭐야))?[?!. ]*",
        text,
    )
    term = normalize(subject[1] if subject else text)
    matches = []

    for place in building_places(db):
        names = [place["name"], *place["aliases"]]
        if place["building_no"]:
            names.append(place["building_no"] + "동")
        if any(normalize(name) == term for name in names):
            matches.append(place)

    return term, sorted(matches, key=lambda place: (place["building_no"] or "", place["name"]))


# 캠퍼스 투어 장소와 소개 구성
def tour(db):
    by_number = {p["building_no"]: p for p in building_places(db)}
    places = [
        {**by_number[number], "tour_title": title, "tour_description": description,
         "tour_tip": tip, "tour_source": {"label": label, "url": url},
         "tour_highlights": [
             {"title": name, "text": text, **({"source": {"label": source[0], "url": source[1]}} if source else {})}
             for name, text, source in highlights
         ]}
        for number, title, description, tip, (label, url), highlights in TOUR if number in by_number
    ]
    library = next((place for place in places if place["building_no"] == "48"), None)
    if library:
        library["tour_highlights"] = [
            {"title": guide["title"], "text": guide["text"]}
            for key in (*LIBRARY_TOUR_KEYS, "library-public-pc") if (guide := get_guide(db, key))
        ]

    return {"name": "신입생 캠퍼스 첫걸음", "places": places}
