"""Interpret visitor questions and rank candidates from the campus catalog."""

from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime
from difflib import SequenceMatcher
import math
import re
import unicodedata

from routing import KST
from data.campus_guides import get_guide, guide_key
from data.restaurant_distance import distance
from meal_context import DIET_LABEL, EXTRAS, preference as meal_preference, priority as meal_priority

from visitor_repository import (DATABASE, ROOT, building_places, campus_map, dataset,
                                facility_places, get_place, open_database, restaurant_places)
from visitor_routes import route, walking_steps

from visitor_ai import (AI_CONFIG, AI_TIME_BUDGET, AIUnavailable, ai_status,
                        contains_private_input, interpret_question, private_free_text)
from meal_duration import EXPLICIT_TOTAL, ONE_WAY, ROUND_TRIP, TRAVEL_ONLY, normalize_meal_times, parse_time_fields
from meal_search import MAX_MINUTES, MealForm, MealInputError, NamedOrigin, Point, estimate_meal, in_time_budget, parse_meal_form
from search import SearchQuery, matching_menus, normalize, parse_menu_budget, prepare_search
from visitor_catalog import CatalogQuery, catalog_answer, catalog_query, model_catalog_query, sale_menu


TOUR = (
    ("03", "학생지원팀과 학식 위치 익히기",
     "1층 학생지원팀에서 일반 학생증과 재발급을 문의할 수 있습니다. 같은 층의 행단골은 수업 사이에 들르기 좋은 학생식당입니다.",
     "학기 중 식당 운영 시간은 학교 편의시설 안내에서 확인하세요.",
     "학생증 안내", "https://www.skku.edu/skku/campus/support/welfare_07.do"),
    ("04", "학생증 수령과 보건 지원",
     "체크카드형 학생증의 교내 방문 수령은 2층 우리은행 출장소로 안내됩니다. 몸이 불편할 때 이용하는 건강센터는 1층에 있습니다.",
     "체크카드형 학생증을 신청했다면 해당 학기 공지에서 수령 가능일과 준비물을 확인하세요.",
     "자연과학캠퍼스 편의시설", "https://www.skku.edu/skku/campus/support/welfare_02.do"),
    ("48", "도서관과 학생성공센터",
     "삼성학술정보관 1층에는 학생성공센터가 있고 3층에는 일반자료실과 장애학생지원센터가 있습니다.",
     "도서관에 들어가기 전에 킹고-M에서 모바일 학생증을 열어 두세요.",
     "학생성공센터 위치", "https://success.skku.edu/success/location_suwon.do"),
    ("31", "시간표의 호실 찾아보기",
     "제1과학관 31동을 예로 들어 건물 번호, 층, 호실 순으로 수업 장소를 찾는 방법을 익힙니다.",
     "시간표에 적힌 호실 번호를 검색하고 상세 화면에서 해당 층 도면을 열어 보세요.",
     "자연과학캠퍼스 편의시설 안내도", "https://support.skku.edu/support/convenience_suwon.do"),
    ("51", "기초학문관의 PC실 확인하기",
     "기초학문관 51동 1층에는 학교가 안내하는 자연과학대학 PC실이 있습니다.",
     "과제나 실습을 준비할 때 쓸 수 있도록 위치와 운영 안내를 확인해 두세요.",
     "PC실 공식 안내", "https://www.skku.edu/skku/campus/support/welfare_02.do"),
    ("85", "산학협력센터 위치 익히기",
     "산학협력센터는 학과나 프로그램에서 별도로 안내한 행사와 상담 장소를 찾아갈 때 건물명으로 검색할 수 있습니다. 1층에는 ATM이 있습니다.",
     "행사에 갈 때는 공지에 적힌 건물명과 호실을 함께 확인하세요.",
     "자연과학캠퍼스 편의시설", "https://www.skku.edu/skku/campus/support/welfare_02.do"),
)
SUGGESTED_FACILITIES = ("복사실", "일반자료실", "PC실", "편의점", "우체국", "분실물센터")
SUGGESTION_QUERIES = {"추천", "추천해줘", "추천해주세요", "시설추천", "교내시설추천", "식당추천", "주변식당추천", "근처식당추천"}
KOREAN_THOUSANDS = {name: str(number) for number, name in enumerate("일이삼사오육칠팔구", 1)}
SPOKEN_PREFIX = re.compile(r"^(?:어디(?:에서|서)|(?:가까운|주변|근처)\s+(?=\S))\s*")
SPOKEN_SUFFIX = re.compile(r"\s*(?:어디(?:에서|서)?\s*(?:먹(?:을까|지|어요|나요))?|할\s*수\s*있(?:어|나요|을까|어요)|먹(?:을까|지|어요|나요)|추천해\s*주세?요)\s*[?!。.]?$")


def tour(db):
    by_number = {p["building_no"]: p for p in facility_places(db) if p["kind"] == "building"}
    places = [
        {**by_number[number], "tour_title": title, "tour_description": description,
         "tour_tip": tip, "tour_source": {"label": label, "url": url}}
        for number, title, description, tip, label, url in TOUR if number in by_number
    ]
    return {"name": "신입생 캠퍼스 첫걸음", "places": places}


def meal_origin(db, origin):
    if isinstance(origin, Point):
        return origin
    row = db.execute("SELECT latitude,longitude FROM nodes WHERE id=?", (origin.node_id,)).fetchone()
    if row is None:
        raise ValueError("등록된 출발지를 선택해 주세요.")
    return Point(*row)


OUTSIDE_ANSWER = "검색 결과가 없습니다. 성균관대학교 자연과학캠퍼스의 시설·호실, 도보 길안내, 캠퍼스 투어와 주변 식당을 안내합니다. 이 범위에서 질문해 주세요."


def normalize_menu_prices(text):
    text = re.sub(r"(?<!\w)(\d*)\s*만\s*(\d{1,4}|\d,\d{3})\s*원",
                  lambda m: f"{int(m[1] or 1) * 10000 + int(m[2].replace(',', ''))}원", text)
    text = re.sub(r"(?<![\w.])([일이삼사오육칠팔구]?)\s*(천\s*원)(?![가-힣])",
                  lambda m: KOREAN_THOUSANDS.get(m[1], "1") + m[2], text)
    text = re.sub(r"([일이삼사오육칠팔구])만\s*원", lambda m: KOREAN_THOUSANDS[m[1]] + "만원", text)
    text = re.sub(r"(?<![\w.])만\s*원", "1만원", text)
    text = re.sub(r"(원)\s*까지", r"\1 이하", text)
    return re.sub(r"(원)\s*아래", r"\1 미만", text)


def search_terms(text, kind, form, *, typed_price=None):
    spoken = SPOKEN_PREFIX.sub("", text.strip())
    spoken = SPOKEN_SUFFIX.sub("", spoken).strip()
    if kind == "restaurant":
        spoken = normalize_menu_prices(spoken)
    if kind == "facility" and re.fullmatch(r"(?:조용히\s*)?공부(?:할(?:\s*수\s*있는)?|하기\s*좋은)?\s*(?:곳)?\s*(?:추천해줘)?[?!.]?", spoken):
        spoken = "열람실"
    if kind == "facility" and re.fullmatch(r"종이를?\s*뽑(?:을|고|아야|으려면|으려고)[^0-9]*", spoken):
        spoken = "인쇄"
    prepared = prepare_search(spoken or text, kind, form)
    query = prepared.query
    if kind == "restaurant" and not prepared.meal:
        residual, price = parse_menu_budget(spoken)
        query = replace(prepare_search(residual.strip() or "추천", kind).query, max_price=price)
    if kind == "restaurant" and form.max_price is not None:
        price = form.max_price if query.max_price is None else query.max_price
        if typed_price is not None:
            price = min(price, typed_price)
        query = replace(query, max_price=price)
    if query.max_price is not None and not -1 <= query.max_price <= 1_000_000:
        raise ValueError("메뉴 예산은 100만원 이내로 입력해 주세요.")
    return replace(prepared, query=replace(query, text=text.strip()))


ROOM_CODE = re.compile(r"(?<![0-9A-Za-z])(?:[0-9]{2}B[0-9]{2,4}|[0-9]{5,})[A-Z]?(?=\s*호|[^0-9A-Za-z]|$)", re.I)
LOCATION_WORDS = re.compile(r"주소|위치|지도에서|어디(?:에\s*있|인지|야|에요|예요)|어느\s*(?:건물|층)")
FACILITY_LOCATION_WORDS = re.compile(r"어디|위치|몇\s*(?:층|호)|어느\s*(?:층|호|우체국)|(?:으로|로)\s*가야")
DISH_ALIASES = {"돈까스": "돈가스", "돈카츠": "돈가스", "라테": "라떼", "자장면": "짜장면",
                "캐모마일차": "캐모마일", "캐모마일티": "캐모마일"}
COMMON_DISHES = set(("김밥 돈가스 치즈돈가스 등심돈가스 아메리카노 떡볶이 제육 국수 칼국수 쌀국수 샐러드 바닐라라떼 "
                     "마라탕 죽 피자 냉면 김치찌개 짜장면 초밥 비건 덮밥 햄버거 치킨 라면 짬뽕 파스타 우동 만두 커피 "
                     "순두부 국밥 불고기 닭갈비 도시락 캐모마일 물회 닭강정 그릭요거트 미역국").split())
QUOTED_MENU = re.compile(r"([가-힣0-9]+?)\s*(?:이라고|라고)\s*(?:적힌|쓰인|표기)")
DIET_MENU_LABELS = {"비건", "채식", "할랄", "글루텐프리", "코셔"}
MENU_EXCLUSION = re.compile(r"(?:(?:이나|나|와|과|랑)(?:커피|카페|디저트|간식))?(?:은|는|을|를)?(?:말고|대신|빼고|제외)")


def canonical_dish(text):
    text = normalize(text)
    for alias, name in DISH_ALIASES.items():
        text = text.replace(alias, name)
    return text


def nearby_dish(question, term, target):
    raw = canonical_dish(question)
    term = canonical_dish(term)
    options = sorted((dish for dish in COMMON_DISHES if dish in raw), key=lambda dish: (-len(dish), dish))
    if target == "restaurant":
        return next((dish for dish in options if dish + "집" in raw and term in {dish, dish + "집"}), "")
    if options and not term:
        return options[0]
    if target == "menu" or term in COMMON_DISHES:
        return term
    return ""


def requested_menu(db, question, keyword, target):
    if label := QUOTED_MENU.search(question):
        return canonical_dish(label[1])
    raw = canonical_dish(question)
    term = canonical_dish(keyword)

    def ordered(name):
        return any(not MENU_EXCLUSION.match(raw, match.end()) for match in re.finditer(re.escape(name), raw))

    if term and term in raw and not ordered(term):
        term = ""
    candidates = (canonical_dish(name) for name, in db.execute("SELECT DISTINCT name FROM menu_items"))
    dishes = {name for name in candidates if len(name) >= 3 and not EXTRAS.search(name)}
    exact = max((name for name in dishes if name in raw and ordered(name)), key=len, default="")
    if ("순살닭강정" in raw and ordered("순살닭강정")
            and any("순살닭강정" in name for name in dishes)):
        return "순살닭강정"
    if exact and (len(exact) >= len(term) or exact in term):
        return exact
    spoken_dish = max((dish for dish in COMMON_DISHES if dish in raw and ordered(dish)), key=lambda dish: (len(dish), dish),
                      default="")
    if spoken_dish and term in spoken_dish and len(spoken_dish) > len(term):
        return spoken_dish
    if target == "menu" and term and term not in {"밥", "식사", "한식", "메뉴", "식사메뉴", "음식", "한끼"}:
        return term
    return exact or spoken_dish


def named_facility(db, question, keyword):
    if not FACILITY_LOCATION_WORDS.search(question) and not re.search(r"호수|방\s*번호|호실|찾아", question):
        return ""
    raw = normalize(question)
    if re.search(r"(?:남자|남학생)휴게실", raw):
        return "남학생휴게실"
    if re.search(r"출력|인쇄|프린트", raw) and not re.search(r"(?:출력|인쇄|프린트)(?:은|는)?말고", raw):
        return "인쇄"
    labs = set(re.findall(r"(?<!\d)\d+pc실", raw))
    selected_lab = re.search(r"(?<!\d)(\d+pc실)(?:의)?(?:위치|호실|만)", raw)
    if selected_lab:
        return selected_lab[1]
    if len(labs) == 1:
        return next(iter(labs))
    names = (normalize(part) for name, in db.execute("SELECT DISTINCT name FROM facilities")
             for part in re.split(r"[()/]", name))
    building_names = {normalize(name) for name, in db.execute("SELECT name FROM buildings")}
    building_names.update(re.sub(r"\d+동$", "", name) for name in tuple(building_names))
    names = [name for name in names if len(name) >= 3 and name in raw and name not in building_names]
    key = normalize(keyword)
    if re.search(r"(?:사무실|행정실)만", raw):
        names = [name for name in names if not name.endswith("학생회실")]
    if len(key) >= 2 and key in raw:
        specific = [name for name in names if key in name]
        if specific or len(key) == 2:
            return max(specific, key=lambda name: (len(name), -raw.index(name)), default=key)
    return max(names, key=lambda name: (len(name), -raw.index(name)), default="")


def facility_target(db, question, term, target):
    raw = normalize(question)
    rooms = {normalize(room) for room in ROOM_CODE.findall(question)}
    if len(rooms) == 1 or term in rooms:
        room = term if term in rooms else next(iter(rooms))
        return room, (), {room}, False
    if rooms and "말고" in question:
        _, after = question.rsplit("말고", 1)
        requested = {normalize(room) for room in ROOM_CODE.findall(after)}
        if len(requested) == 1:
            return next(iter(requested)), (), requested, False
    if "자동심장충격기" in raw or "aed" in raw:
        term = "제세동기"
    if "건강센터" in raw or re.search(r"몸이안좋|다쳤을때|다쳤는데", raw):
        term = "건강센터"
    names = defaultdict(set)
    for building, name in db.execute("SELECT id,name FROM buildings"):
        full_name = normalize(name)
        names[full_name].add(building)
        for part in re.split(r"[()]", name):
            key = normalize(part)
            if len(key) >= 2:
                names[key].add(building)
        short = re.sub(r"\d+동$", "", full_name)
        if len(short) >= 3:
            names[short].add(building)
    for building, alias in db.execute("SELECT building_id,alias FROM aliases"):
        names[normalize(alias)].add(building)
    anchor = max((name for name in names if
                  (len(name) >= 3 or name == term or name in {"1공", "2공"}) and name in raw),
                 key=len, default="")
    if not anchor:
        number = re.search(r"(?<!\d)(\d{2})\s*동", question)
        if number:
            rows = {row[0] for row in db.execute("SELECT id FROM buildings WHERE building_no=?", (number[1],))}
            return term, rows, rooms, target == "building"
        if "도서관" in raw and term not in {"도서관", ""}:
            rows = {row[0] for row in db.execute("SELECT id FROM buildings WHERE building_no='48'")}
            return term, rows, rooms, False
        return term, (), rooms, target == "building"
    residual = term.removeprefix(anchor)
    building_only = target == "building" and (not residual or term in anchor) or term == anchor
    return (anchor if building_only else residual), names[anchor], rooms, building_only


def rank_places(db, query, plan, meal_form, category, suggest, *, target="general", meal_style="", store_term=""):
    kind = query.kind
    place_rows = restaurant_places(db) if kind == "restaurant" else facility_places(db)
    origin = meal_origin(db, plan.origin) if plan else None
    named_reference = origin or (meal_origin(db, meal_form.origin) if meal_form.origin else None)
    reference = None
    if kind == "restaurant":
        reference = ((named_reference.latitude, named_reference.longitude) if named_reference else
                     db.execute("SELECT latitude,longitude FROM buildings WHERE building_no='48'").fetchone())
    reference = tuple(reference) if reference and None not in reference else None
    term = query.terms
    buildings, rooms, building_only = (), (), False
    dish = ""
    if kind == "facility":
        term, buildings, rooms, building_only = facility_target(db, query.text, term, target)
    elif not meal_style:
        dish = nearby_dish(query.text, term, target)
    raw = normalize(query.text)
    diet = DIET_LABEL.search(raw) if kind == "restaurant" else None
    exact_dish = bool(dish and dish not in DIET_MENU_LABELS and QUOTED_MENU.search(query.text))
    required_menu_words = []
    if kind == "restaurant" and dish:
        if re.search(r"밥(?:이|도)?포함", raw):
            required_menu_words.append("밥")
        if "플레인맛" in raw:
            required_menu_words.append("플레인")
        if weight := re.search(r"(?<!\d)(\d+)\s*[gG](?![a-zA-Z])", query.text):
            required_menu_words.append(weight[1] + "g")
        if diet:
            required_menu_words.append(diet[0])
    exact, similar = [], []
    for place in place_rows:
        if category and place["category"] != category:
            continue
        if kind == "facility":
            building_id = place["id"] if place["kind"] == "building" else place["building_id"]
            if (buildings and building_id not in buildings or building_only and place["kind"] != "building"
                    or rooms and normalize(place.get("room") or "") not in rooms):
                continue
        keys = [place["name"], place["category"], place.get("room"), place.get("building_no"), place.get("address"),
                *place.get("aliases", []), *place.get("keywords", []), *(m["name"] for m in place.get("menus", []))]
        fields = {normalize(key): key for key in keys if key}
        if place["kind"] == "facility":
            specific_name = re.sub(r"^제[12]공학관(?:\d+동)?\s*", "", place["name"])
            fields.update({normalize(part): part for part in re.split(r"[()/]", specific_name) if part.strip()})
        matched = fields.get(term) or next((label for key, label in fields.items() if term and term in key), None)
        name = normalize(place["name"])
        if store_term and store_term not in name:
            continue
        rank = 2 if term in fields else 1 if matched or not term else 0
        if kind == "facility":
            if building_only and buildings:
                rank = 100
            elif place["kind"] == "facility":
                office = re.fullmatch(r"(.+?)(?:사무실|행정실|학생회실)", name)
                if term in fields:
                    rank = 90 + len(term)
                elif buildings and term and name == normalize(place["building_name"]) + term:
                    rank = 85 + len(term)
                elif office and len(office[1]) >= (2 if buildings else 3) and office[1] in raw and (
                    re.search(r"사무실|행정실", name) and re.search(r"사무실|행정실", raw) or
                    name.endswith("학생회실") and "학생회" in raw
                ):
                    rank = 80 + len(office[1])
                elif len(name) >= 3 and name in raw:
                    rank = 40 + len(name)
                elif matched:
                    rank = 10 + len(term)
        if suggest and kind == "facility":
            suggestion = next((name for name in SUGGESTED_FACILITIES if name in fields), None)
            if not suggestion or place["kind"] != "facility":
                continue
            rank = len(SUGGESTED_FACILITIES) - SUGGESTED_FACILITIES.index(suggestion)
            matched = suggestion
        closeness = 0
        if not rank and len(term) >= 3:
            closeness = max((SequenceMatcher(None, term, key).ratio() for key in fields if key[:1] == term[:1]), default=0)
        if not dish and not rank and (rooms or closeness < .68):
            continue
        if kind == "restaurant":
            if meal_style:
                priced = (sale_menu(menu, place, canonical_dish, meal_only=True) for menu in place["menus"])
                ranked = [(meal_priority(canonical_dish(menu["name"]), meal_style), menu) for menu in priced
                          if menu and (query.max_price is None or menu["price"] <= query.max_price)]
                ranked = sorted((item for item in ranked if item[0]), key=lambda item: (-item[0], item[1]["price"], item[1]["name"]))
                if not ranked:
                    continue
                rank = ranked[0][0]
                menus = [menu for _, menu in ranked[:2]]
            elif dish:
                menus = [menu for menu in place["menus"] if dish in canonical_dish(menu["name"]) and
                         (not EXTRAS.search(canonical_dish(menu["name"])) or EXTRAS.search(dish)) and
                         all(word in normalize(menu["name"]) for word in required_menu_words)]
                if exact_dish:
                    menus = [menu for menu in menus if canonical_dish(menu["name"]) == dish]
                if not menus:
                    continue
                rank = max(rank, 1)
            else:
                menus = matching_menus(place, term)
            if diet:
                menus = [menu for menu in menus if diet[0] in normalize(menu["name"])]
                if not menus:
                    continue
            if meal_style:
                fixed = menus
            else:
                priced = (sale_menu(menu, place, canonical_dish) for menu in menus)
                fixed = sorted((menu for menu in priced if menu), key=lambda row: row["price"])
            eligible = [row for row in fixed if query.max_price is None or row["price"] <= query.max_price]
            if query.max_price is not None and not eligible:
                continue
            place["matching_menu"] = eligible[:2]
            if reference and place["latitude"] is not None:
                place["reference_distance_m"] = round(distance(reference, (place["latitude"], place["longitude"])))
            if not term and not origin and place.get("reference_distance_m", math.inf) > 1000:
                continue
        if origin:
            if place["latitude"] is None:
                continue
            estimate = estimate_meal(origin, Point(place["latitude"], place["longitude"]), plan)
            if not in_time_budget(estimate, plan):
                continue
            place["meal_estimate"] = {"distance_m": estimate.distance, "travel_minutes": estimate.travel_minutes,
                                      "total_minutes": estimate.total_minutes}
        if kind == "restaurant" and place["matching_menu"]:
            menu = place["matching_menu"][0]
            place["recommendation_reason"] = f'{menu["name"]} {menu["price"]:,}원'
            if "meal_estimate" in place:
                place["recommendation_reason"] += f' · 이동·식사 총 {place["meal_estimate"]["total_minutes"]}분 예상'
        elif matched and (suggest or matched != place["name"]):
            place["recommendation_reason"] = "등록 정보 · " + matched
        if rank:
            exact.append((rank, place))
        else:
            similar.append((closeness, place))
    matches = exact or similar
    matches.sort(key=lambda item: (-item[0], item[1].get("meal_estimate", {}).get("total_minutes", 0),
                                   item[1].get("reference_distance_m", math.inf), item[1]["name"]))
    places = [place for score, place in matches]
    return places, "exact" if exact else "similar" if similar else "empty"


def building_label(place):
    name = place["name"]
    number = place.get("building_no")
    if not number or name.endswith(f"({number})"):
        return name
    suffix = f"{number}동"
    return f"{name.removesuffix(suffix).rstrip()} {suffix}"


def search_answer(places, match_type, message, *, show_address=False):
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


def restaurant_catalog_result(db, request, text, kind, category, intent=None):
    previous = request.get("previous_question")
    if not isinstance(previous, str) or len(previous) > 200 or contains_private_input(previous):
        previous = ""

    def parse_budget(question):
        return parse_menu_budget(normalize_menu_prices(question))

    query = (model_catalog_query(intent.get("catalog"), intent.get("max_price")) if intent
             else catalog_query(text, previous, normalize, parse_budget))
    raw = normalize(text)
    if query is None and not intent and re.search(r"영업시간|운영시간|몇시까지|닫는시간|마감시간", raw):
        store = max((name for name, in db.execute("SELECT DISTINCT name FROM restaurants")
                     if len(normalize(name)) >= 3 and normalize(name) in raw), default="", key=len)
        if store:
            query = CatalogQuery("schedule", "all", store_name=store)
    if query is None:
        return None
    if query.operation == "budget" and query.scope == "all" and (dish := requested_menu(db, text, "", "general")):
        query = replace(query, dish=dish)
    form = parse_meal_form(parse_time_fields(request.get("meal", {}))) if kind == "restaurant" else MealForm()
    if form.max_price is not None:
        price = form.max_price if query.price is None else min(query.price, form.max_price)
        query = replace(query, price=price)
    location = None
    if query.landmark:
        name = "후문(서문)" if query.landmark in {"후문", "서문"} else query.landmark
        row = db.execute("SELECT latitude,longitude FROM buildings WHERE name=?", (name,)).fetchone()
        location = tuple(row) if row and None not in row else None
    origin_row = db.execute("SELECT name,latitude,longitude FROM buildings WHERE building_no='48'").fetchone()
    origin = tuple(origin_row[1:]) if origin_row and None not in origin_row[1:] else None
    origin_name = origin_row[0] if origin_row else ""
    if form.origin:
        point = meal_origin(db, form.origin)
        origin = (point.latitude, point.longitude)
        if isinstance(form.origin, NamedOrigin):
            named = db.execute("SELECT name FROM buildings WHERE node_id=?", (form.origin.node_id,)).fetchone()
            origin_name = named[0] if named else "선택한 출발지"
        else:
            origin_name = "선택한 출발지"
    rows = [] if query.operation in {"needs_context", "nutrition", "partner"} else restaurant_places(db)
    places, answer = catalog_answer(rows, query, datetime.now(KST), normalize, canonical_dish, origin,
                                   origin_name=origin_name, category=category, location=location)
    return {"query": asdict(SearchQuery("restaurant", text.strip(), query.dish, query.price)),
            "analysis": {"source":"catalog", "operation":query.operation, "fallback_reason":None,
                         "interpreted_by":"openai" if intent else "registered-rules"},
            "match_type":"exact" if places else "empty", "places":places, "relaxed_conditions":[],
            "message":"", "answer":answer}


def scoped_facility_keyword(text):
    raw = normalize(text)
    scope = re.search(r"(?:[12]공|공학관|\d{2}동)", raw)
    if not scope:
        return ""
    if re.search(r"(?:남자|남학생)휴게실", raw):
        return "남학생휴게실"
    if "자판기" in raw:
        return "자판기"
    return ""


def named_walking_result(db, text):
    raw = normalize(text)
    match = re.match(r"^(.+?)에서(.+)", raw)
    if not match or re.search(r"휠체어|계단|엘리베이터|셔틀|식당|먹고", raw):
        return None
    if not re.search(r"도보|경로|빠른길|가는길|걸어서|비(?:를|가)?안맞", raw):
        return None
    buildings = building_places(db)

    def matches(fragment):
        scored = []
        for place in buildings:
            names = [place["name"], re.sub(r"\d{2}동$", "", place["name"]), *place["aliases"]]
            if place["building_no"]:
                names.append(place["building_no"] + "동")
            length = max((len(key) for name in names if len(key := normalize(name)) > 1 and fragment.startswith(key)),
                         default=0)
            if length and place["node_id"] is not None:
                scored.append((length, place))
        longest = max((length for length, _ in scored), default=0)
        return [place for length, place in scored if length == longest]

    origins, destinations = (matches(part) for part in match.groups())
    if not origins or not destinations:
        return None
    preference = "rain" if re.search(r"비오|비(?:를|가)?안맞|실내", raw) else "shortest"
    answer = {"text":"등록된 교내 보행로의 도보 경로입니다.",
              "references":[{"kind":"building", "id":place["id"]} for place in destinations],
              "named_route":{"origins":[p["id"] for p in origins], "destinations":[p["id"] for p in destinations],
                             "preference":preference}}
    if len(origins) == len(destinations) == 1:
        try:
            answer["named_route"]["preview"] = route(db, {"mode":"named", "origin_building_id":origins[0]["id"],
                "kind":"building", "id":destinations[0]["id"], "preference":preference})
        except ValueError:
            answer["text"] = "출발지와 목적지는 찾았지만 등록된 보행로에서 이어지는 구간을 확인하지 못했습니다."
    else:
        answer["text"] = ("출발 동과 도착 동을 선택하면 실내·실외 구간을 확인할 수 있습니다. "
                          "비를 전혀 맞지 않는 동선은 확인되지 않았습니다." if preference == "rain"
                          else "출발 동과 도착 동을 선택하면 교내 도보 경로를 계산합니다.")
    return {"query":asdict(SearchQuery("facility",text.strip(),"",None)),
            "analysis":{"source":"campus-route","fallback_reason":None},
            "match_type":"exact","places":destinations,"relaxed_conditions":[],"message":"","answer":answer}


def search(db, request):
    kind, text = request.get("kind", "facility"), request.get("q")
    use_ai = request.get("use_ai", False)
    category = request.get("category", "")
    if kind not in {"facility", "restaurant"} or not isinstance(text, str) or not text.strip() or len(text) > 200 or type(use_ai) is not bool:
        raise ValueError("검색어와 분석 방식을 확인해 주세요.")
    if use_ai and not ai_status(AI_CONFIG)["available"]:
        raise PermissionError("AI 추천을 사용할 수 없습니다. 일반 검색을 이용해 주세요.")
    if kind != "restaurant" and request.get("meal") is not None:
        raise ValueError("식사 조건은 식당 검색에서 사용할 수 있습니다.")
    if not isinstance(category, str) or len(category) > 100 or (category and kind != "restaurant"):
        raise ValueError("식당 종류를 확인해 주세요.")

    analysis = {"source": "rules", "fallback_reason": None}
    intent = None
    places, match_type, message = [], "empty", ""
    query = SearchQuery(kind, text.strip(), "", None)
    if kind == "facility" or use_ai:
        term, requested = requested_buildings(db, text)
        if requested:
            answer = search_answer(requested, "exact", "")
            alias = next((alias for alias in requested[0]["aliases"] if normalize(alias) == term), "")
            if len(requested) > 1:
                names = ", ".join(building_label(place) for place in requested)
                answer["text"] = f"‘{alias or term}’로 부르는 건물은 {names}입니다."
            if alias:
                analysis["source"] = "campus-alias"
            answer["show_pins"] = True
            return {"query": asdict(replace(query, kind="facility")), "match_type": "exact", "places": requested,
                    "analysis": analysis, "relaxed_conditions": [], "message": "", "answer": answer}
    if use_ai and not contains_private_input(text):
        if named_route := named_walking_result(db, text):
            return named_route
        catalog = restaurant_catalog_result(db, request, text, kind, category)
        if catalog is not None:
            return catalog
    plan = None
    if use_ai:
        try:
            intent = interpret_question(text, kind)
            analysis["source"] = "openai"
        except AIUnavailable as error:
            analysis["fallback_reason"] = "private_input" if error.args == ("private_input",) else "provider_unavailable"
            if analysis["fallback_reason"] == "private_input":
                text = private_free_text(text)
                query = replace(query, text=text)
        except (ValueError, TypeError, KeyError, RecursionError, OSError):
            analysis["fallback_reason"] = "provider_unavailable"
    if intent and intent["scope"] == "restaurant" and intent.get("catalog"):
        catalog = restaurant_catalog_result(db, request, text, kind, category, intent)
        if catalog is not None:
            return catalog
    if not text:
        return {"query": asdict(query), "match_type": "empty", "places": [], "analysis": analysis,
                "relaxed_conditions": [], "message": "",
                "answer": {"text": "장소 이름이나 필요한 일을 입력해 주세요.", "references": []}}
    scope = intent["scope"] if intent else kind
    target = intent["target"] if intent else "general"
    raw = normalize(text)
    direct_guide = guide_key(raw)
    meal_style = meal_preference(raw, target)
    other_intent = (scope == "out_of_scope" or scope == "guide" and direct_guide
                    or scope == "tour" and re.search(r"투어|탐방|둘러|구경|코스", raw))
    if meal_style and not other_intent:
        scope = "restaurant"
    else:
        meal_style = ""
    explicit_dish = ""
    keyword = intent["keyword"] if intent else ""
    store_term = ""
    direct_address = "주소" in text
    if scope != "out_of_scope" and (direct_address or
                                     scope in {"restaurant", "facility"} and (target == "restaurant" or LOCATION_WORDS.search(text))):
        raw = normalize(text)
        spoken_store = normalize(re.sub(r"(?:은|는|이|가)\s+(?=[가-힣a-zA-Z0-9])", "", text))
        store_term = max((name for name, in db.execute("SELECT name FROM restaurants")
                          if len(normalize(name)) >= 3 and
                          (normalize(name) in raw or direct_address and normalize(name) in spoken_store)),
                         key=lambda name: len(normalize(name)), default="")
        store_term = normalize(store_term)
        if store_term and LOCATION_WORDS.search(text):
            scope = "restaurant"
            if not re.search(r"메뉴|가격|파는지", text):
                target, meal_style, explicit_dish = "restaurant", "", ""
    dish_request = not store_term and not direct_address and (
        not LOCATION_WORDS.search(text) or re.search(r"먹을|먹고|먹으러|파는", text))
    if scope == "restaurant" and (target != "restaurant" or dish_request or
                                  re.search(r"메뉴|세트|단품|파는지", text) and (store_term or "주소" not in text)):
        explicit_dish = requested_menu(db, text, keyword, target)
        if explicit_dish:
            meal_style, target = "", "menu"
    if scope == "facility" and "도면" in text and "검색" in text and re.search(r"이\s*(?:지도|앱)|건물의\s*층별", text):
        scope = "help"
    explicit_meal = meal_preference(raw, "general")
    facility = named_facility(db, text, keyword) if not (explicit_meal or explicit_dish or store_term) and scope not in {"out_of_scope", "tour", "help"} else ""
    if not facility and scope == "facility":
        facility = scoped_facility_keyword(text)
    if facility:
        scope, target, meal_style = "facility", "facility", ""
    key = direct_guide if scope not in {"out_of_scope", "restaurant", "tour"} else ""
    if not key and scope == "guide" and intent:
        key = guide_key(normalize(intent["keyword"]))
    guide = get_guide(db, key) if key else None
    if guide:
        places = [place for kind, identifier in guide["places"] if (place := get_place(db, kind, identifier))]
        return {"query": asdict(SearchQuery("facility", text.strip(), "", None)), "match_type": "exact",
                "places": places, "analysis": {**analysis, "guide": guide["key"]}, "relaxed_conditions": [], "message": "",
                "answer": {"text": guide["text"], "sources": guide["sources"],
                           "references": [{"kind": place["kind"], "id": place["id"]} for place in places]}}
    if scope == "out_of_scope":
        message = OUTSIDE_ANSWER
    elif scope == "guide":
        message = "등록한 학교 공식 안내에서 이 절차를 확인하지 못했습니다. 학생증, 증명서, 유실물 안내를 찾아볼 수 있습니다."
    elif scope == "tour":
        query = replace(query, kind="facility")
        places = tour(db)["places"]
        match_type = "exact"
        message = "캠퍼스 투어 순서입니다. " + " → ".join(place["name"] for place in places)
    elif scope == "help":
        message = ("시설이나 호실을 검색하고 장소 상세에서 층을 선택하세요. 도면 크게 보기로 전체 도면을 열 수 있습니다. "
                   "교내 도보 경로를 보려면 목적지를 선택한 뒤 현재 위치 사용에 동의해 주세요. "
                   "캠퍼스 투어 탭에서는 추천 방문 순서를 볼 수 있습니다.")
    else:
        meal_form = (parse_meal_form(parse_time_fields(request.get("meal", {})))
                     if kind == scope == "restaurant" else MealForm())
        typed_price = meal_form.max_price
        if scope != kind:
            category = ""
        total = None
        try:
            search_text = normalize_meal_times(text) if scope == "restaurant" else text
            if scope == "restaurant" and intent:
                fields = {key: intent[key] for key in ("limit_minutes", "dining_minutes", "legs")
                          if intent[key] is not None}
                if fields.get("dining_minutes") == 0 and not TRAVEL_ONLY.search(text) and not re.search(r"(?<!\d)0\s*분", text):
                    fields.pop("dining_minutes")
                if intent["max_price"] is not None:
                    fields["max_price"] = (intent["max_price"] if meal_form.max_price is None
                                           else min(meal_form.max_price, intent["max_price"]))
                meal_form = replace(meal_form, **fields)
            if scope == "restaurant":
                total = EXPLICIT_TOTAL.search(search_text)
                if total and 0 < (minutes := int(total[1] or total[2])) <= MAX_MINUTES:
                    meal_form = replace(meal_form, limit_minutes=minutes)
                if TRAVEL_ONLY.search(search_text):
                    meal_form = replace(meal_form, dining_minutes=0)
                if ONE_WAY.search(search_text):
                    meal_form = replace(meal_form, legs=1)
                elif ROUND_TRIP.search(search_text):
                    meal_form = replace(meal_form, legs=2)
            if scope == "restaurant" and meal_form.origin is None and (
                    meal_form.limit_minutes is not None or re.search(r"\d+\s*분", search_text)):
                origin = db.execute("SELECT node_id FROM buildings WHERE building_no='48'").fetchone()
                if origin and origin[0] is not None:
                    meal_form = replace(meal_form, origin=NamedOrigin(origin[0]))
            try:
                prepared = search_terms(search_text, scope, meal_form, typed_price=typed_price)
            except MealInputError as error:
                has_interpreted_time = intent and any(intent[key] is not None for key in ("limit_minutes", "dining_minutes"))
                has_interpreted_budget = intent and intent["max_price"] is not None
                if scope != "restaurant" or not (
                    has_interpreted_time and str(error).startswith(("시간 조건이 여러 가지", "이동만 계산하거나")) or
                    has_interpreted_budget and "메뉴 예산은 상한" in str(error) and re.search(r"대신|올리면|바꾸면", search_text)
                ):
                    raise
                try:
                    _, stated_price = parse_menu_budget(normalize_menu_prices(search_text))
                except MealInputError:
                    stated_price = None
                if stated_price is not None:
                    meal_form = replace(meal_form, max_price=stated_price if typed_price is None else min(typed_price, stated_price))
                prepared = search_terms(intent["keyword"] or "추천", scope, meal_form, typed_price=typed_price)
            query, plan = replace(prepared.query, text=text.strip()), prepared.meal
            if plan and total and meal_form.limit_minutes is not None:
                plan = replace(plan, limit_minutes=meal_form.limit_minutes)
            if plan and TRAVEL_ONLY.search(search_text):
                plan = replace(plan, dining_minutes=0)
            suggest = normalize(text) in SUGGESTION_QUERIES or (
                intent is not None and not normalize(intent["keyword"]) and scope == "restaurant")
            if meal_style:
                query = replace(query, terms="")
                analysis["meal_preference"] = meal_style
            elif explicit_dish:
                query = replace(query, terms=explicit_dish)
                suggest = False
            elif store_term:
                query = replace(query, terms=store_term)
                suggest = False
            elif suggest:
                query = replace(query, terms="")
            elif facility:
                query = replace(query, terms=facility)
            elif intent and normalize(intent["keyword"]):
                query = replace(query, terms=normalize(intent["keyword"]))
            if query.terms or query.max_price is not None or plan or suggest or meal_style:
                places, match_type = rank_places(db, query, plan, meal_form, category, suggest,
                                                target=target, meal_style=meal_style, store_term=store_term)
        except MealInputError as error:
            if not use_ai:
                raise
            message = str(error)
        if not message and match_type == "similar":
            message = "비슷한 이름이나 업무를 표시합니다."
        if not message and match_type == "empty":
            message = ("예산과 시간 조건에 맞는 식당이 없습니다. 조건을 조정해 다시 검색해 주세요."
                       if query.max_price is not None or (plan and plan.limit_minutes is not None) else
                       "검색 결과가 없습니다. 등록 자료에서 맞는 장소를 찾지 못했습니다. "
                       "자연과학캠퍼스 시설·호실이나 주변 식당을 안내합니다. 이 범위에서 질문해 주세요.")
        if plan:
            analysis["meal"] = {"limit_minutes": plan.limit_minutes, "legs": plan.legs,
                                "dining_minutes": plan.dining_minutes}
    want_address = scope == "restaurant" and query.max_price is None and bool(
        store_term and ("주소" in text or LOCATION_WORDS.search(text)) or
        LOCATION_WORDS.search(text) and not nearby_dish(text, query.terms, target))
    answer = search_answer(places, match_type, message,
                           show_address="with_menu" if want_address and store_term and explicit_dish else want_address)
    if use_ai and scope == "facility" and places:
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
    return {"query": asdict(query), "match_type": match_type, "places": places, "analysis": analysis,
            "relaxed_conditions": ["검색어 철자"] if match_type == "similar" else [],
            "message": message, "answer": answer}
