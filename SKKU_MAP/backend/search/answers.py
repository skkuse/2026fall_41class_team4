import re
from collections import defaultdict
from dataclasses import asdict, replace
from backend.ai.intent import AIUnavailable, match_registered_purpose
from backend.search.planning import can_use_study_guide
from backend.search.terms import facility_target
from backend.storage.repository import facility_places
from data.campus_guides import OTHER_CAMPUS, STUDY_GUIDE_KEYS, get_guide, purpose_guide_choices
from backend.dining.meal import NamedOrigin
from random import sample
from backend.search.query import SearchQuery, normalize
from backend.search.ranking import building_label
from backend.storage.repository import get_place
from backend.search.terms import DISH_DISCOVERY, LOCATION_WORDS, ORDERED_RESULTS, ROOM_CODE, nearby_dish


def search_result(query, analysis, places, answer, match_type="exact", message=""):
    """검색 API 공통 응답. 유사 검색에만 완화한 조건을 표시한다."""
    return {
        "query": asdict(query), "analysis": analysis, "places": places, "answer": answer,
        "match_type": match_type, "message": message,
        "relaxed_conditions": ["검색어 철자"] if match_type == "similar" else [],
    }


def notice(ctx, text, *, kind=None, message=""):
    query = replace(ctx.query, kind=kind) if kind else ctx.query
    return search_result(query, ctx.analysis, [], {"text": text, "references": []}, "empty", message)


# 검색 후보를 방문자 답변으로 구성
def search_answer(places, match_type, message, *, show_address=False, show_category=False):
    if not places:
        return {"text": message, "references": []}
    facts = []
    references, sources = [], {}
    for place in places[:3]:
        name = place["name"]
        menu = next(iter(place.get("matching_menu") or []), None)
        if place["kind"] == "building":
            text = f"{building_label(place)}입니다."
            if intro := place.get("introduction"):
                text += " " + intro["text"]
                sources.update((source["url"], source) for source in intro["sources"])
        elif show_category:
            text = f'{name}({place["category"]})'
            if place.get("address"):
                text += f' · {place["address"]}'
            text += "."
        elif show_address and place["kind"] == "restaurant" and place.get("address"):
            text = f'{name}의 등록 주소는 {place["address"]}입니다.'
            if menu and show_address == "with_menu":
                text += f' {menu["name"]} 등록 가격은 {menu["price"]:,}원입니다.'
        elif menu:
            text = f'{name}의 {menu["name"]} 등록 가격은 {menu["price"]:,}원입니다.'
            if menu.get("price_label"):
                text = f'{name}의 {menu["name"]}은 {menu["price_label"]}입니다.'
        elif place["kind"] == "facility":
            floor = place.get("floor") or ""
            if re.fullmatch(r"B\d+", floor):
                floor = f"지하 {floor[1:]}층"
            elif re.fullmatch(r"\d+F", floor):
                floor = f"{floor[:-1]}층"
            room = f'{place["room"]}호' if place.get("room") else ""
            location = " ".join(filter(None, (place.get("building_name"), floor, room)))
            text = f'{name} 위치는 {location}입니다.' if location else f'{name}이 등록되어 있습니다.'
        else:
            detail = place.get("address") or place.get("building_no")
            text = f'{name} 위치는 {detail}입니다.' if detail else f'{name}이 등록되어 있습니다.'
        if estimate := place.get("meal_estimate"):
            text += f' 이동과 식사는 직선거리 기준 약 {estimate["total_minutes"]}분입니다.'
        facts.append(text)
        references.append({"kind": place["kind"], "id": place["id"]})

    prefix = "비슷한 등록 정보입니다. " if match_type == "similar" else ""
    answer = {"text": prefix + " ".join(facts), "references": references}
    if sources:
        answer["sources"] = list(sources.values())
    return answer


# 등록된 교내 안내를 검색 결과로 변환
def campus_guide_result(db, text, analysis, guide, amenity=False):
    places = [place for kind, identifier in guide["places"] if (place := get_place(db, kind, identifier))]
    raw = normalize(text)
    places.sort(key=lambda p: len(normalize(p["name"])) if normalize(p["name"]) in raw else 0, reverse=True)
    if places and places[0].get("room") and normalize(places[0]["name"]) in raw and re.search(r"몇호|호실", raw):
        guide = {**guide, "text": search_answer(places[:1], "exact", "")["text"] + "\n" + guide["text"]}
    query = SearchQuery("facility", text.strip(), "", None)
    info = {**analysis, "guide": guide["key"]}
    if amenity:
        info["amenity"] = True
    answer = {"text": guide["text"], "sources": guide["sources"],
              "references": [{"kind": p["kind"], "id": p["id"]} for p in places]}
    return search_result(query, info, places, answer)


def build_answer(db, ctx, command, matches):
    """검색 결과 목록과 상단 추천에 표시할 장소를 구분한다."""
    query, plan = matches.query, matches.plan
    places, match_type, message = matches.places, matches.match_type, matches.message
    analysis, text, raw, use_ai = ctx.analysis, ctx.text, ctx.raw, ctx.use_ai
    previous_ids = ctx.request.get("previous_recommendation_ids", [])
    scope, target = command.scope, command.target
    casual_meal, food_profile = command.casual_meal, command.food_profile
    store_term, explicit_dish = command.store_term, command.explicit_dish
    restaurant_area, meal_style = command.restaurant_area, command.meal_style
    amenity_keyword, meal_before_class = command.amenity_keyword, command.meal_before_class
    school_meals = []
    outside_default = scope == "restaurant" and (use_ai or casual_meal or food_profile) and restaurant_area == "all" and not store_term
    campus_only_match = bool(outside_default and explicit_dish and places and
                             all(p["is_on_campus"] for p in places))
    if outside_default and not campus_only_match:
        school_meals = [place for place in places if place["is_on_campus"] and place.get("matching_menu")][:2] if meal_style else []
        places = [place for place in places if not place["is_on_campus"]]
        if not places and match_type != "empty":
            match_type = "empty"
            message = "조건에 맞는 교외 식당을 등록 자료에서 확인하지 못했습니다."

    answer_places = places  # [추천] 전체 목록 places와 상단 답변 후보를 분리한다.
    draw_recommendation = bool(
        places and scope == "restaurant" and match_type == "exact" and not store_term
        and (command.categories or casual_meal or food_profile or explicit_dish and DISH_DISCOVERY.search(raw))
        and not ORDERED_RESULTS.search(raw)
    )

    if draw_recommendation:
        new = [place for place in places if place["id"] not in previous_ids]
        previous = [place for place in places if place["id"] in previous_ids]
        draw = sample(new, min(2, len(new)))  # 직전 추천에 없던 식당부터 최대 두 곳을 뽑는다.
        answer_places = draw + sample(previous, min(2, len(places)) - len(draw))

    want_address = scope == "restaurant" and query.max_price is None and bool(
        store_term and ("주소" in text or LOCATION_WORDS.search(text)) or
        LOCATION_WORDS.search(text) and not nearby_dish(text, query.terms, target))

    answer = search_answer(answer_places, match_type, message,
                           show_category=bool(command.categories) and query.max_price is None,
                           show_address="with_menu" if want_address and store_term and explicit_dish else want_address)

    if campus_only_match:
        answer["text"] = "일치하는 교외 매장이 없어 교내 매장을 안내합니다. " + answer["text"]
    if draw_recommendation:
        answer["recommendation"] = {"can_retry": len(places) > len(answer_places)}
        if casual_meal:
            places = answer_places
        else:
            answer["text"] = "조건에 맞는 곳 중에서 골랐습니다. " + answer["text"]

    if food_profile:
        if places:
            answer["text"] = f"등록 메뉴와 가격을 확인한 {food_profile.label} 추천입니다. " + answer["text"]
        if food_profile.key == "light":
            answer["text"] += "\n메뉴명으로 샐러드·포케를 골랐습니다. 열량이나 영양성분은 등록 자료에서 확인할 수 없습니다."

    if command.categories and places and re.search("조용|한적|소음", raw):
        answer["text"] += " 매장 소음과 분위기는 등록 자료에서 확인할 수 없습니다."
    if amenity_keyword and scope == "facility" and places:
        answer["show_pins"] = True

    if casual_meal and places:
        area = "교외 식당" if outside_default or restaurant_area == "outside" else "학교 식당"
        answer["text"] = f"{area}에서 등록 가격을 확인한 한 끼 메뉴입니다. " + answer["text"]

    if school_meals:
        answer["secondary_school_meals"] = [
            {"kind": place["kind"], "id": place["id"], "menu": place["matching_menu"][0]}
            for place in school_meals
        ]

    if use_ai and scope == "restaurant" and plan and plan.limit_minutes is not None:
        origin_name = "지정 위치"
        if isinstance(plan.origin, NamedOrigin):
            origin_row = db.execute("SELECT name FROM buildings WHERE node_id=? ORDER BY id LIMIT 1",
                                    (plan.origin.node_id,)).fetchone()
            origin_name = origin_row[0] if origin_row else origin_name
        trip = "왕복" if plan.legs == 2 else "편도"
        price = f" · 메뉴 {query.max_price:,}원 이하" if query.max_price is not None else ""
        answer["text"] += (f"\n{origin_name} 출발 · 직선거리 {trip} · 식사 {plan.dining_minutes}분 · "
                           f"총 {plan.limit_minutes}분 이내{price} 기준입니다.")
        if meal_before_class:
            answer["text"] += "\n등록 영업시간을 적용했습니다. 실제 대기 시간과 강의실까지의 별도 이동 시간은 확인이 필요합니다."

    if ctx.ai_allowed and scope == "facility" and not places and query.terms:
        building = (ctx.intent or {}).get("building", "")
        if building and normalize(building) in raw and query.terms in raw:
            answer["text"] = f"{building}에서 ‘{query.terms}’에 해당하는 시설을 등록 자료로 확인하지 못했습니다."

    if use_ai and scope == "facility" and places:
        if re.search("조용|한적|소음", raw):
            answer["text"] += " 현재 소음과 좌석 이용 가능 여부는 확인할 수 없습니다."
        if ROOM_CODE.search(text) and re.search(r"어떻게.*가|가는\s*길|길\s*찾기", text):
            answer["text"] += "\n출발지를 정하려면 호실을 열고 층 도면 또는 현재 위치에서 길안내를 선택하세요."
        if query.terms == "자판기":
            vending = [p for p in places if "자판기" in p["name"] and p.get("floor")]
            if vending:
                answer["text"] = "등록된 자판기 위치입니다. " + ", ".join(
                    f'{p["building_name"]} ' + (f'지하 {p["floor"][1:]}층' if p["floor"].startswith("B")
                                                else f'{p["floor"].removesuffix("F")}층')
                    for p in vending) + "."

    if scope == "tour":
        answer["text"] = message

    return search_result(query, analysis, places, answer, match_type, message)


FACILITY_SERVICE_PURPOSES = {
    "인쇄": "PDF, 과제 또는 문서를 종이에 출력하거나 종이 문서를 복사",
    "ATM": "카드로 현금을 인출하거나 현금자동입출금기 찾기",
    "편의점": "음료나 간식, 생활용품을 매장에서 구매",
    "자판기": "기계에서 물이나 음료를 뽑아 마시기",
    "제세동기(AED)": "응급 상황에서 심장충격기(AED) 위치 확인",
    "PC실": "개인 기기 없이 학교에서 제공하는 컴퓨터를 사용할 장소 찾기",
}


# 등록된 이용 목적에 연결된 안내 반환
def registered_purpose_result(db, text, analysis):
    raw = normalize(text)
    if (OTHER_CAMPUS.search(raw)
            or re.search(r"디도말고|제외|고장|수리|설치하는|앱설치|만드는|원리|분해|자가제작", raw)
            or not re.search(r"곳|자리|공간|장소|어디|실있|방있|데있|빌릴|빌리고|하고싶|뽑고|필요", raw)):
        return None

    _, buildings, rooms, _ = facility_target(db, text, "", "facility")
    if rooms:
        return None
    options = purpose_guide_choices(db, can_use_study_guide(db, text))
    available_guides = {}

    for option in options:
        guide = get_guide(db, option["key"])
        if guide is not None:
            available_guides[guide["key"]] = guide
    if buildings:
        for key, guide in available_guides.items():
            if key in STUDY_GUIDE_KEYS:
                continue
            guide["places"] = [(kind, identifier) for kind, identifier in guide["places"]
                               if (place := get_place(db, kind, identifier)) and
                               (place["id"] if kind == "building" else place["building_id"]) in buildings]
        options = [option for option in options if option["key"] in STUDY_GUIDE_KEYS
                   or available_guides.get(option["key"], {}).get("places")]

    target_places = defaultdict(list)
    for place in facility_places(db):
        if place["kind"] != "facility" or buildings and place["building_id"] not in buildings:
            continue
        registered = {place["category"], *place.get("keywords", ())}
        for keyword in registered & FACILITY_SERVICE_PURPOSES.keys():
            target_places[keyword].append(place)

    options.extend({"key": f"service:{keyword}", "title": keyword, "purpose": FACILITY_SERVICE_PURPOSES[keyword]}
                   for keyword in sorted(target_places))
    if not options:
        return None
    try:
        chosen = match_registered_purpose(text, options)
    except (AIUnavailable, OSError, ValueError):
        return None

    if not any(option["key"] == chosen for option in options):
        return None
    evidence = {**analysis, "guide_match": "registered-ai"}
    if not chosen.startswith("service:"):
        if guide := available_guides.get(chosen):
            return campus_guide_result(db, text, evidence, guide, True)
        return None

    keyword = chosen.removeprefix("service:")
    places = target_places[keyword]
    for place in places:
        place["recommendation_reason"] = "등록 정보 · " + keyword
    answer = search_answer(places, "exact", "")
    answer["show_pins"] = True
    query = SearchQuery("facility", text.strip(), normalize(keyword), None)

    return search_result(query, {**evidence, "amenity": True, "facility_service": keyword}, places, answer)
