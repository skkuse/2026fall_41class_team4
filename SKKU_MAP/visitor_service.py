"""Interpret visitor questions and rank candidates from the campus catalog."""

from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from difflib import SequenceMatcher
import math
from random import sample
import re
import unicodedata

from routing import KST
from campus_advisory import campus_advisory_result
from data.campus_guides import (AMENITY_GUIDE_KEYS, LIBRARY_GUIDE_KEYS, LIBRARY_TOUR_KEYS,
                                OTHER_CAMPUS, STUDY_GUIDE_KEYS, get_guide, guide_key, purpose_guide_choices)
from data.engineering_walk import ENGINEERING_REAR_ENTRANCES
from data.floor_links import INDUSTRY_SECOND_FLOOR_ENTRANCE, segment_endpoints
from data.indoor_connections import (ACCESSIBLE_RESTROOM_BUILDINGS, ACCESSIBLE_RESTROOM_SOURCE, BRIDGE_SOURCES,
                                    ENGINEERING_ENTRANCE_SOURCE, ENGINEERING_FIRST, ENGINEERING_SECOND,
                                    LIBRARY_ENTRANCE_GUIDE, LIBRARY_ENTRANCE_SOURCES,
                                    SCIENCE_BUILDINGS, engineering_bridge, passage_guide)
from data.partner_search import detail_request, partner_question
from data.restaurant_distance import distance
from data.tour_stops import TOUR
from food_profiles import CAFE_DESSERT, EXTRA_MENU, requested_profile
from meal_context import DIET_LABEL, EXTRAS, preference as meal_preference, priority as meal_priority
from restaurant_hours import active_hours

from visitor_repository import (DATABASE, ROOT, building_places, campus_map, dataset,
                                facility_places, get_place, open_database, restaurant_places)
from data.plan_entrances import ROADVIEWS
from visitor_routes import route, walking_steps

from visitor_ai import (AI_CONFIG, AI_TIME_BUDGET, AIUnavailable, ai_status,
                        contains_private_input, interpret_question, match_registered_purpose, private_free_text,
                        review_search_answer)
from meal_duration import EXPLICIT_TOTAL, ONE_WAY, ROUND_TRIP, TRAVEL_ONLY, normalize_meal_times, parse_time_fields
from meal_search import MAX_MINUTES, MealForm, MealInputError, NamedOrigin, Point, estimate_meal, in_time_budget, parse_meal_form
from search import SearchQuery, matching_menus, normalize, parse_menu_budget, prepare_search
from visitor_catalog import (CatalogQuery, catalog_answer, resolve_catalog_query,
                             restaurant_in_scope, restaurant_scope, sale_menu)


SUGGESTED_FACILITIES = ("복사실", "일반자료실", "PC실", "편의점", "우체국", "분실물센터")
SUGGESTION_QUERIES = {"추천", "추천해줘", "추천해주세요", "시설추천", "교내시설추천", "식당추천", "주변식당추천", "근처식당추천"}
CASUAL_MEAL = re.compile(
    r"(?:(?:학교|캠퍼스|자과캠)(?:주변|근처|앞|밖)(?:에서|의)?|교내(?:에서)?|학교안(?:에서)?|주변|근처|교외(?:에서)?|"
    r"(?:행단골|해오름|구시재)(?:식당)?(?:에서|의)?|(?:the)?slounge(?:에서|의)?)?"
    r"(?:아무(?:식당|음식점|밥집)(?:이나|나)?|식당|밥집|메뉴|밥(?:메뉴|집)?|식사(?:메뉴)?|학식)(?:를|을)?"
    r"(?:추천|골라)(?:해줘|해주세요|해줄래|줘|주세요|줄래)?[?!.]*"
)
WON_DIGITS = {name: str(number) for number, name in enumerate("일이삼사오육칠팔구", 1)}
SPOKEN_PREFIX = re.compile(r"^(?:어디(?:에서|서)|(?:가까운|주변|근처)\s+(?=\S))\s*")
SPOKEN_SUFFIX = re.compile(r"\s*(?:어디(?:에서|서)?\s*(?:먹(?:을까|지|어요|나요))?|할\s*수\s*있(?:어|나요|을까|어요)|먹(?:을까|지|어요|나요)|추천해\s*주세?요)\s*[?!。.]?$")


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


# 식사 장소까지의 이동 기준점 결정
def meal_origin(db, origin):
    if isinstance(origin, Point):
        return origin
    row = db.execute("SELECT latitude,longitude FROM nodes WHERE id=?", (origin.node_id,)).fetchone()
    if row is None:
        raise ValueError("등록된 출발지를 선택해 주세요.")
    return Point(*row)


OUTSIDE_ANSWER = "검색 결과가 없습니다. 성균관대학교 자연과학캠퍼스의 시설·호실, 도보 길안내, 캠퍼스 투어와 주변 식당을 안내합니다. 이 범위에서 질문해 주세요."


# Keep the currency marker mandatory so room numbers and travel times stay untouched.
WON_AMOUNT = re.compile(
    r"(?<![\w.])(?P<number>[0-9일이삼사오육칠팔구십백천만]+"
    r"(?:\s+[0-9일이삼사오육칠팔구십백천만]+)*)\s*원"
)
WON_UNITS = {"만": 10000, "천": 1000, "백": 100, "십": 10}


# 만 미만 한글 수사 계산
def won_group(number):
    """Parse a group below 만, with implicit one before 천, 백 or 십."""
    total, previous = 0, 10000
    pending = ""
    for token in re.findall(r"[0-9]+|.", number):
        if token in WON_UNITS:
            unit = WON_UNITS[token]
            value = int(pending or "1") * unit
            if unit >= previous or value >= previous:
                return None
            total += value
            previous, pending = unit, ""
        elif pending:
            return None
        else:
            pending = WON_DIGITS.get(token, token)

    tail = int(pending or "0")
    if tail >= previous:
        return None
    return total + tail


# 한글 금액을 원 단위 숫자로 변환
def won_amount(match):
    number = "".join(match["number"].split())
    if not any(unit in number for unit in WON_UNITS) or number.count("만") > 1:
        return match[0]
    high, man, low = number.partition("만")
    upper = won_group(high or "1") if man else 0
    lower = won_group(low if man else high)
    if upper is None or lower is None:
        return match[0]
    return f"{upper * 10000 + lower}원"


# 메뉴 예산 표현을 숫자 형식으로 통일
def normalize_menu_prices(text):
    text = re.sub(r"(?<=만)(\s*\d),(\d{3})(?=\s*원)", r"\1\2", text)
    text = re.sub(r"(예산(?:은|이)?)(?=[일이삼사오육칠팔구십백천만\d])", r"\1 ", text)
    text = WON_AMOUNT.sub(won_amount, text)
    text = re.sub(r"(예산(?:은|이)?\s*\d+원)(?:이야|입니다|이에요)", r"\1 이하", text)
    if re.search(r"원.*원\s*까지\s*(?:올리|늘리|바꾸)", text):
        text = re.sub(r"(?:\d[\d,]*\s*[만천]?\s*)원\s*(?:미만|이하)?(?=.*원\s*까지\s*(?:올리|늘리|바꾸))", "", text)
    text = re.sub(r"(원)\s*까지", r"\1 이하", text)
    return re.sub(r"(원)\s*아래", r"\1 미만", text)


# 장소 비교에 사용할 검색어 추출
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
DISH_DISCOVERY = re.compile(r"파는(?:곳|식당|가게)|먹을(?:수있는)?(?:곳|식당)|어디서.*(?:먹|팔)|추천|맛집|골라")
ORDERED_RESULTS = re.compile(r"가장|제일|최저|최고가|최단|저렴한순|가까운순|비싼순|[두세]번째|몇(?:곳|개)|"
                             r"개수|전부|전체|목록|정렬|비교|순위|\d+(?:곳|개)(?:만|골라|추천)")


# 같은 메뉴의 다른 표기를 통일
def canonical_dish(text):
    text = normalize(text)
    for alias, name in DISH_ALIASES.items():
        text = text.replace(alias, name)
    return text


# 질문에서 음식명과 식당 표현을 구분해 메뉴 후보 선택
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


# 요청한 메뉴 이름과 조건 식별
def requested_menu(db, question, keyword, target):
    if re.search(r"메뉴\s*이름|메뉴명|정확히", question):
        if literal := re.search(r"([가-힣A-Za-z0-9]+?)(?:을|를)?\s+파는", question):
            return canonical_dish(literal[1])
    if label := re.search(r"(비건|채식|할랄|글루텐프리|코셔)(?:이?라고|으로)?\s*(?:적힌|표시된)\s*메뉴", question):
        return label[1]

    if label := QUOTED_MENU.search(question):
        return canonical_dish(label[1])
    raw = canonical_dish(question)
    term = canonical_dish(keyword)

    # 메뉴명이 제외 표현 없이 주문 대상으로 언급되는지 검사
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

    # A qualified dish may only occur as part of a longer menu name.
    for match in re.finditer(r"([가-힣A-Za-z0-9]{3,})\s+파는", question):
        item = canonical_dish(match[1])
        if (len(item) > len(exact) and any(item.endswith(d) for d in COMMON_DISHES)
                and any(item in name for name in dishes)):
            return item

    if exact and (len(exact) >= len(term) or exact in term):
        return exact
    spoken_dish = max((dish for dish in COMMON_DISHES if dish in raw and ordered(dish)), key=lambda dish: (len(dish), dish),
                      default="")
    if spoken_dish and term in spoken_dish and len(spoken_dish) > len(term):
        return spoken_dish

    if target == "menu" and term and term not in {"밥", "식사", "한식", "메뉴", "식사메뉴", "음식", "한끼"}:
        return term
    return exact or spoken_dish


# 문장에서 특정 시설명 추출
def named_facility(db, question, keyword):
    if not FACILITY_LOCATION_WORDS.search(question) and not re.search(r"호수|방\s*번호|호실|찾아|휴게실|지하|지상|몇\s*층", question):
        return ""
    raw = normalize(question)
    lounges = list(re.finditer(r"([남여])(?:자|학생)휴게실", raw))
    if lounges:
        focus = [m for m in lounges if not re.match(r"(?:과|와|처럼|말고|대신|이랑|하고|보다)", raw[m.end():])]
        return (focus or lounges)[0][1] + "학생휴게실"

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


# 시설 검색 대상 판단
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
                  (len(name) >= 3 or name == term or name in {"1공", "2공"} or
                   any(name + suffix in raw for suffix in ("에서", "안에서", "내에서", "근처", "안에", "에도", "에있는")))
                  and name in raw),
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


# 일치도에 따라 장소 후보 정렬
def rank_places(db, query, plan, meal_form, category, suggest, *, target="general", meal_style="", store_term="",
                restaurant_area="all", food_profile=None):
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
    exact_dish = bool(dish and dish not in DIET_MENU_LABELS and (QUOTED_MENU.search(query.text) or re.search(r"(?:메뉴이름|메뉴명).*등록", raw)))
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
        if kind == "restaurant" and not restaurant_in_scope(place, restaurant_area):
            continue
        if food_profile and not re.search(food_profile.categories, place["category"]):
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
            if food_profile:
                menus = [menu for menu in place["menus"] if re.search(food_profile.menus, normalize(menu["name"]))
                         and not EXTRA_MENU.search(menu["name"])
                         and not (food_profile.key == "cafe" and CAFE_DESSERT.search(menu["name"]))]
            elif meal_style:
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
                priced = (sale_menu(menu, place, canonical_dish, meal_only=bool(food_profile and food_profile.meal_only))
                          for menu in menus)
                fixed = sorted((menu for menu in priced if menu), key=lambda row: row["price"])
            eligible = [row for row in fixed if query.max_price is None or row["price"] <= query.max_price]
            if (query.max_price is not None or food_profile) and not eligible:
                continue
            place["matching_menu"] = eligible[:2]
            if reference and place["latitude"] is not None:
                place["reference_distance_m"] = round(distance(reference, (place["latitude"], place["longitude"])))
            if not term and not origin and not food_profile and place.get("reference_distance_m", math.inf) > 1000:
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

    # A department name includes the generic room type. That substring alone
    # does not mean a second, unrelated room was requested.
    if kind == "facility" and buildings and exact:
        for suffix in ("학생회실", "행정실", "사무실", "연구실", "세미나실"):
            if (raw.count(suffix) == 1 and term != suffix and term.endswith(suffix) and term in raw
                    and any(normalize(p["name"]) == term for _, p in exact)):
                exact = [(score,p) for score,p in exact if normalize(p["name"]) != suffix]
                break

    matches = exact or similar
    matches.sort(key=lambda item: (-item[0], item[1].get("meal_estimate", {}).get("total_minutes", 0),
                                   item[1].get("reference_distance_m", math.inf), item[1]["name"]))
    places = [place for score, place in matches]
    return places, "exact" if exact else "similar" if similar else "empty"


# 건물 이름과 동 번호 표시
def building_label(place):
    name = place["name"]
    number = place.get("building_no")
    if not number or name.endswith(f"({number})"):
        return name
    suffix = f"{number}동"
    return f"{name.removesuffix(suffix).rstrip()} {suffix}"


# DB 분류·별칭에서 보완 검색어를 최대 세 개 선택
def registered_search_terms(db, query):
    if query.kind == "restaurant":
        rows = db.execute("SELECT DISTINCT category FROM restaurants")
    else:
        rows = db.execute("""SELECT category FROM facilities WHERE category NOT IN ('기타', '예비')
                             UNION SELECT keyword FROM facility_services
                             UNION SELECT alias FROM aliases""")

    raw = normalize(query.text)
    if re.search(r"말고|제외|빼고|아닌", raw):
        return []
    terms = {part for label, in rows
             for value in (label, *re.split(r"[,·/]", label))
             if len(part := normalize(value)) >= 2 and part != query.terms and part in raw}

    return sorted(terms, key=lambda term: (-len(term), term))[:3]


# 복합 답변에서 모델이 고른 근거 키 검증 후 문장 순서 조정
def review_compound_result(result, enabled):
    if not enabled or result["match_type"] != "exact" or not result["places"]:
        return result
    question = result["query"]["text"]
    raw = normalize(question)
    analysis = result["analysis"]
    answer = result["answer"]
    conditions = (
        result["query"]["max_price"] is not None or bool(re.search(r"가격|예산|이하|미만", raw)),
        bool(analysis.get("meal", {}).get("limit_minutes") or re.search(r"왕복|이동시간|거리|\d+분", raw)),
        bool(re.search(r"영업|주문마감|브레이크타임|[오새][전후벽]|(?:오늘|지금).*열", raw)),
        bool(re.search(r"말고|제외|비교|그중|그가운데", raw)),
        bool(re.search(r"우천|비안맞|비를피|실내|휠체어|엘리베이터", raw)),
        bool(re.search(r"교내|교외|근처|(?:층|호실)|최저가|제일가까|가장가까", raw)),
    )
    if sum(conditions) < 2:
        return result

    if analysis.get("operation") or answer.get("named_route"):
        sentences = answer["text"].splitlines()[:6]
        if table := answer.get("table"):
            sentences.extend(" · ".join(f"{column} {cell}" for column, cell in zip(table["columns"], row)
                                        if cell not in ("", None)) for row in table["rows"][:4])
        if route := answer.get("named_route", {}).get("preview"):
            sentences.append(f'계산된 도보 거리 약 {route["distance"]}m입니다.')
    else:
        referenced = {(item["kind"], item["id"]) for item in answer["references"]}
        sentences = [search_answer([p], "exact", "")["text"] for p in result["places"]
                     if (p["kind"], p["id"]) in referenced]

    evidence = {str(index): line for index, line in enumerate(sentences, 1)
                if line and len(line) <= 450 and not contains_private_input(line)}
    if not evidence:
        return result
    try:
        selected = review_search_answer(question, [{"key": key, "text": line} for key, line in evidence.items()])
        if (not isinstance(selected, list) or not 1 <= len(selected) <= len(evidence)
                or not all(isinstance(key, str) and key in evidence for key in selected)):
            analysis["answer_review"] = "fallback"
            return result
        chosen = [evidence[key] for key in list(dict.fromkeys(selected))[:2]]
        detail = answer["text"]
        for line in chosen:
            detail = detail.replace(line, "", 1).strip()
        answer["text"] = "\n".join(filter(None, (" ".join(chosen), detail)))
        analysis["answer_review"] = "applied"
    except (AIUnavailable, OSError, ValueError):
        analysis["answer_review"] = "fallback"

    return result


# 검색 후보를 방문자 답변으로 구성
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


# 등록된 교내 안내를 검색 결과로 변환
def campus_guide_result(db, text, analysis, guide, amenity=False):
    places = [place for kind, identifier in guide["places"] if (place := get_place(db, kind, identifier))]
    raw = normalize(text)
    places.sort(key=lambda p: len(normalize(p["name"])) if normalize(p["name"]) in raw else 0, reverse=True)
    if places and places[0].get("room") and normalize(places[0]["name"]) in raw and re.search(r"몇호|호실", raw):
        guide = {**guide, "text": search_answer(places[:1], "exact", "")["text"] + "\n" + guide["text"]}
    return {"query": asdict(SearchQuery("facility", text.strip(), "", None)), "match_type": "exact",
            "places": places, "analysis": {**analysis, "guide": guide["key"], **({"amenity": True} if amenity else {})},
            "relaxed_conditions": [], "message": "",
            "answer": {"text": guide["text"], "sources": guide["sources"],
                       "references": [{"kind": place["kind"], "id": place["id"]} for place in places]}}


# 학습공간 안내 적용 가능 여부 검사
def can_use_study_guide(db, text):
    raw = normalize(text)
    if OTHER_CAMPUS.search(raw) or re.search(r"말고|제외|앱설치|설치하는방법|수리|구매", raw):
        return False
    _, buildings, rooms, _ = facility_target(db, text, "", "facility")
    if rooms:
        return False
    return not buildings or any(row[0] in buildings for row in
                                db.execute("SELECT id FROM buildings WHERE building_no='48'"))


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

    return {"query": asdict(query), "match_type": "exact", "places": places,
            "analysis": {**evidence, "amenity": True, "facility_service": keyword},
            "relaxed_conditions": [], "message": "", "answer": answer}


# 지정한 스터디룸 안내 구성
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

    return {"query": asdict(replace(query, kind="facility", terms=term)), "places": places,
            "analysis": {**analysis, "source": "campus-room"}, "match_type": match_type,
            "relaxed_conditions": [], "message": message, "answer": answer}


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


# 식당 조건 검색과 집계 결과 구성
def restaurant_catalog_result(db, request, text, kind, category, intent=None):
    previous = request.get("previous_question")
    if not isinstance(previous, str) or len(previous) > 200 or contains_private_input(previous):
        previous = ""

    # 질문의 가격 조건 해석
    def parse_budget(question):
        return parse_menu_budget(normalize_menu_prices(question))

    query, interpreted_by = resolve_catalog_query(text, previous, normalize, parse_budget, intent)
    raw = normalize(text)
    if query is None and not intent and re.search(r"영업시간|운영시간|몇시까지|닫는시간|마감시간", raw):
        store = max((name for name, in db.execute("SELECT DISTINCT name FROM restaurants")
                     if len(normalize(name)) >= 3 and normalize(name) in raw), default="", key=len)
        if store:
            query = CatalogQuery("schedule", "all", store_name=store)

    if query is None:
        return None
    area = restaurant_scope(raw)
    # Simple price ceilings need item-level matches, not an aggregate table.
    if query.operation == "budget" and area in {"all", "outside"}:
        return None

    if area == "all" and query.scope in {"haengdangol", "haeeoreum", "student_hall", "campus"}:
        area = query.scope if interpreted_by == "registered-rules" else "all"
    if not query.store_name:
        query = replace(query, scope="outside" if area == "all" else area)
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

    rows = [] if query.operation in {"needs_context", "nutrition"} else restaurant_places(db)
    places, answer = catalog_answer(rows, query, datetime.now(KST), normalize, canonical_dish, origin,
                                   origin_name=origin_name, category=category, location=location)
    if query.scope == "outside" and query.operation not in {"needs_context", "nutrition", "partner"}:
        answer["text"] += "\n교외 식당 기준입니다."

    return {"query": asdict(SearchQuery("restaurant", text.strip(), query.dish, query.price)),
            "analysis": {"source":"catalog", "operation":query.operation, "fallback_reason":None,
                         "interpreted_by":interpreted_by},
            "match_type":"exact" if places else "empty", "places":places, "relaxed_conditions":[],
            "message":"", "answer":answer}


# 용도 표현을 편의시설 키워드로 연결
def amenity_facility_keyword(raw):
    if re.search(r"말고|제외|만드는|수리|원리", raw):
        return ""
    for pattern, keyword in (
            (r"^(?:atm|현금인출기)$|(?:atm|현금인출기).*(?:어디|위치|있어)|현금(?:을)?(?:뽑|인출)"
             r"|카드로(?:지폐|현금).*(?:필요|뽑|받|어디|곳)", "ATM"),
            (r"^(?:제세동기|aed)$|(?:심장충격기|제세동기|aed).*(?:어디|위치|있어|찾|가까)", "제세동기"),
            (r"(?:프린트|인쇄|출력).*(?:할곳|하는곳|하고싶|할수있|가능|어디)|(?:어디(?:서|에)?).*(?:프린트|인쇄|출력)", "인쇄"),
            (r"(?:음료|물)(?:를|을)?뽑을곳|(?:음료|물)(?:를|을)?뽑을수있|자판기.*(?:어디|위치|있어)", "자판기"),
            (r"(?:편의점|매점).*(?:어디|위치|있어|찾)|(?:어디|가까운).*(?:편의점|매점)", "편의점"),
            (r"(?:조용히|혼자)공부(?:할|하는)곳|열람실.*(?:어디|위치|있어)", "열람실"),
            (r"컴퓨터(?:를)?(?:쓸곳|쓸수있|사용할곳)|pc실.*(?:어디|위치|있어)", "PC실"),
    ):
        if re.search(pattern, raw):
            return keyword

    return ""


# 건물 범위 안에서 찾을 시설어 추출
def scoped_facility_keyword(text):
    raw = normalize(text)
    scope = re.search(r"(?:[12]공|공학관|\d{2}동)", raw)
    if not scope:
        return ""
    if "자판기" in raw:
        return "자판기"
    return ""


# 공학관 후문이 속한 동 구분
def engineering_rear_wing(text):
    match = re.search(r"(25)동(?:의)?(?:후문|뒷문)", text)
    return match[1] if match else None


# 산학협력센터 2층 출입구 요청 판별
def industry_second_floor(text):
    return re.search(r"(?:산학협력센터|산학|85동)(?:의)?2층", text)


# 건물 안 시설 조회인지 판단
def in_building_lookup(db, text):
    """Resolve a building used as a search area, not a walking origin."""
    raw = normalize(text)
    if re.search(r"길안내|길찾기|도보|걸어서|이동|경로|가는길|어떻게가|통로|연결|구름다리|에서.+까지", raw):
        return ""
    if not re.search(r"찾|위치|어디|몇층|어느층|몇호|호실|지하|지상|에서|안에", raw):
        return ""

    _, buildings, _, _ = facility_target(db, text, "", "facility")
    if not buildings:
        return ""
    names = {normalize(part) for building in buildings
             for name, in db.execute("SELECT name FROM facilities WHERE building_id=?", (building,))
             for part in re.split(r"[()/]", name)}

    for suffix in ("열람실", "연구실", "강의실", "학생회실", "행정실", "사무실", "세미나실", "복사실", "휴게실", "화장실"):
        if suffix in raw and any(name.endswith(suffix) for name in names):
            names.add(suffix)
    return max((name for name in names if len(name) >= 3 and name in raw),
               key=lambda name: (len(name), -raw.index(name)), default="")


# 지관 전면 출입구 표현 판별
def jigwan_front(text):
    """Limit front-door synonyms to Ji-gwan so campus gate names stay intact."""
    return re.sub(r"((?:지관|95동)(?:의)?(?:1층)?)(?:남서쪽|전면|앞쪽|앞문|정문|주출입구|정면)(?:출입구|입구|출입문)?",
                  r"\1전면출입구", text)


# 요청한 출입구 방향 추출
def door_direction(fragment, number):
    if number=="27":
        fragment = re.sub(r"우상단|오른쪽위|북쪽|북측", "북동쪽", fragment)
    side = re.search(r"(전면|북동쪽|남서쪽|남동쪽|북서쪽|남쪽|북쪽|중앙|서쪽|동쪽)(?:출입구|입구|문|출입문)",fragment)
    return side[1] if side else None


# 방향에 맞는 출입구 후보 선정
def directional_doors(db, building, side, first_only=False):
    return [r[0] for r in db.execute("""SELECT id,name,node_id FROM building_entrances WHERE building_id=? AND (floor='1F' OR floor IS NULL)
        AND access_status IN ('public','scheduled')""",(building,)) if side in r[1].split() and (not first_only or r[2] not in ROADVIEWS)]


# 이름으로 지정한 두 장소 사이의 도보 경로 구성
def named_walking_result(db, text, proposed=None):
    raw = jigwan_front(normalize(text))
    campus_question = re.sub(r"^(?:성균관대학교|성균관대)?(?:자연과학캠퍼스|자과캠)", "", raw)
    match = re.match(r"^(.+?)에서(.+)", campus_question)
    if (not match and not proposed) or re.search(r"휠체어|계단|엘리베이터|셔틀|식당|먹고", raw):
        return None

    rain = re.search(r"우천|비(?:가)?오|비(?:를|가)?안맞", raw)
    explicit = rain or industry_second_floor(raw) or re.search(r"도보|경로|길안내|길찾기|빠른길|가는길|걸어서|어떻게가|통로|구름다리|실내|이어|연결|후문|뒷문|출입구|출입문|이동", raw)
    buildings = building_places(db)

    # 입력한 명칭과 출발·도착 장소 비교
    def matches(fragment, allow_suffix=False, require_in_question=False):
        scored = []
        for place in buildings:
            bare_name = re.sub(r"\d{2}동$", "", place["name"])
            names = [place["name"], bare_name, *place["aliases"]]
            if place["building_no"] == "98":
                names.extend(("신관 A동","신관 B동"))
            if re.fullmatch(r"제[12]과학관", bare_name):
                names.append(bare_name.removeprefix("제"))
            if place["building_no"]:
                names.append(place["building_no"] + "동")
            length = max((len(key) for name in names if len(key := normalize(name)) > 1
                          and (fragment.startswith(key) if allow_suffix else fragment == key)
                          and (not require_in_question or key in raw)), default=0)
            if length and place["node_id"] is not None:
                scored.append((length, place))
        longest = max((length for length, _ in scored), default=0)
        return [place for length, place in scored if length == longest]

    origins, destinations = [], []
    if proposed:
        origins = matches(normalize(proposed["origin"]), require_in_question=True)
        destinations = matches(normalize(proposed["destination"]), require_in_question=True)
    from_model = bool(origins and destinations)
    if not from_model and match:
        start, end = match.groups()
        origins, destinations = matches(start, explicit), matches(end, explicit)
        if not explicit and not destinations:
            destination = re.sub(r"(?:까지|으로|로)?안내(?:해줘|해주세요|해줄래)?$|(?:까지|으로|로)$", "", end)
            if destination != end:
                destinations = matches(destination)

    if not origins or not destinations:
        return None
    preference = "rain" if rain or "실내" in raw or from_model and proposed["preference"] == "rain" else "shortest"
    answer = {"text":"등록된 교내 보행로의 도보 경로입니다.",
              "references":[{"kind":"building", "id":place["id"]} for place in destinations],
              "named_route":{"origins":[p["id"] for p in origins], "destinations":[p["id"] for p in destinations],
                             "preference":preference}}
    unavailable = None
    request_fields = {}

    for label, places, fragment in zip(("origin", "destination"), (origins, destinations), match.groups() if match else ("", "")):
        if len(places) == 1:
            if re.search(r"(?<!지하)(?<!\d)1층(?:출입구|출입문|입구|[가-힣]{2}출입구)",fragment):
                request_fields[label + "_floor"] = "1F"
            side = door_direction(fragment, places[0]["building_no"])
            dorm = re.search(r"신관([ab])동", fragment, re.I)
            if places[0]["building_no"] == "98" and dorm:
                wing = dorm[1].upper() + "동"
                selected = directional_doors(db, places[0]["id"], wing, label + "_floor" in request_fields)
                if side:
                    selected = list(set(selected) & set(directional_doors(db, places[0]["id"], side)))
                if len(selected) != 1:
                    unavailable = f"신관 {wing}에서 요청한 출입구를 확인하지 못했습니다."
                else:
                    request_fields[label + "_entrance_id"] = selected[0]
            elif side:
                selected = directional_doors(db, places[0]["id"], side, label + "_floor" in request_fields)
                if len(selected) == 1:
                    request_fields[label + "_entrance_id"] = selected[0]
                elif not industry_second_floor(fragment):
                    unavailable = f"{places[0]['name']}의 {side} 출입구 위치를 특정할 수 없습니다."
            if places[0]["building_no"] == "23" and re.search(r"후문|뒷문", fragment):
                unavailable = "23동 동쪽 후문은 등록되어 있지 않습니다. 서쪽, 남쪽 또는 북쪽 출입구를 선택해 주세요."
        wing = engineering_rear_wing(fragment)
        if wing and len(places) == 1 and wing == places[0]["building_no"]:
            request_fields[label + "_entrance_id"] = ENGINEERING_REAR_ENTRANCES[wing]
        elif len(places) == 1 and places[0]["building_no"] == "85" and industry_second_floor(fragment):
            request_fields[label + "_entrance_id"] = INDUSTRY_SECOND_FLOOR_ENTRANCE

    if unavailable:
        return {"query":asdict(SearchQuery("facility",text.strip(),"",None)),
                "analysis":{"source":"campus-route","fallback_reason":None},
                "match_type":"empty","places":[],"relaxed_conditions":[],"message":"",
                "answer":{"text":unavailable,"references":[]}}

    answer["named_route"].update(request_fields)
    answer["named_route"]["floor_options"] = {k:v for k,v in request_fields.items() if k.endswith("_floor")}
    if len(origins) == len(destinations) == 1:
        try:
            answer["named_route"]["preview"] = route(db, {"mode":"named", "origin_building_id":origins[0]["id"],
                "kind":"building", "id":destinations[0]["id"], "preference":preference, **request_fields})
        except ValueError:
            answer["text"] = ("지정한 출입구의 보행 경로를 찾지 못했습니다. 위치를 확인해 주세요."
                              if request_fields else "출발지와 목적지는 찾았지만 등록된 보행로에서 이어지는 구간을 확인하지 못했습니다.")
        preview = answer["named_route"].get("preview", {})
        if preview.get("approach_note"):
            answer["text"] += " " + preview["approach_note"]
    else:
        answer["text"] = ("출발 동과 도착 동을 선택하면 실내·실외 구간을 확인할 수 있습니다. "
                          "비를 전혀 맞지 않는 동선은 확인되지 않았습니다." if preference == "rain"
                          else "출발 동과 도착 동을 선택하면 교내 도보 경로를 계산합니다.")

    if bridge := engineering_bridge({p["building_no"] for p in origins}, {p["building_no"] for p in destinations}):
        toward_first = bridge.startswith("25")
        if toward_first:
            preferred = {"21": 0, "22": 1, "23": 2}
            destinations.sort(key=lambda place: preferred[place["building_no"]])
        else:
            preferred = {"21": 0, "22": 1, "23": 2}
            origins.sort(key=lambda place: preferred[place["building_no"]])
        note = "선택한 동을 기준으로 등록된 교내 보행로와 이용 가능한 22동 1층 복도를 비교해 경로를 안내합니다."
        if preference == "rain":
            note += (f" 구름다리 연결 층은 {bridge}입니다. 출입문 위치는 지도에서 근사치로 표시합니다. "
                     "구름다리 양끝 층에서 출발하는 실내 구간도 따로 볼 수 있습니다.")
            direction = ("25", "23") if toward_first else ("23", "25")
            pair = [next((p for p in candidates if p["building_no"] == wing), None)
                    for candidates, wing in zip((origins, destinations), direction)]
            if all(pair) and (option := indoor_segment_route(db, *pair)):
                answer["indoor_route"] = option
        answer.update(text=note, route_note=note,
                      sources=[{"title": title, "url": url} for title, url in BRIDGE_SOURCES])
        answer["named_route"].update(origins=[p["id"] for p in origins], destinations=[p["id"] for p in destinations])

    return {"query":asdict(SearchQuery("facility",text.strip(),"",None)),
            "analysis":{"source":"campus-route","fallback_reason":None,
                        "route_intent_source":"openai" if from_model else "rules"},
            "match_type":"exact","places":destinations,"relaxed_conditions":[],"message":"","answer":answer}


# 출입구와 이동 편의시설 안내 구성
def campus_access_result(db, query, analysis):
    raw = jigwan_front(normalize(query.text))
    sources = ()
    places = []
    entrance_point = None
    if "에서" not in raw and industry_second_floor(raw) and re.search(r"출입구|입구|어디로들어|어느문", raw):
        entrance = db.execute("""SELECT n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.id=?""", (INDUSTRY_SECOND_FLOOR_ENTRANCE,)).fetchone()
        if not entrance:
            return None
        places = [place for place in building_places(db) if place["building_no"] == "85"]
        entrance_point = list(entrance)
        message = "산학협력센터 85동 2층 북동쪽 출입구입니다. 건물 북쪽 보행로에서 연결됩니다. 개방 시간은 현장에서 확인해 주세요."
        sources = (("출입구와 연결 보행로 지도", "https://www.openstreetmap.org/node/14002081080"),)
    elif "에서" not in raw and re.search(r"23동(?:의)?(?:후문|뒷문|동측통로)", raw):
        message = "23동 동쪽에는 등록된 후문 위치가 없습니다. 23동의 서쪽 또는 남쪽 출입구까지 안내할 수 있습니다."
    elif "에서" not in raw and (wing := engineering_rear_wing(raw)):
        entrance = db.execute("""SELECT e.name,n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.id=?""", (ENGINEERING_REAR_ENTRANCES[wing],)).fetchone()
        if not entrance:
            return None
        places = [place for place in building_places(db) if place["building_no"] == wing]
        entrance_point = [entrance[1], entrance[2]]
        message = ("25동 뒷문은 25·26동 사이, 제1공학관을 바라보는 쪽의 제2공학관 지하 1층 출입구입니다. "
                   "출발 동과 도착 동을 함께 입력하면 등록된 보행로로 안내합니다.")
        sources = (("25·26동 사이 지하 1층 출입구 지도", "https://www.openstreetmap.org/node/14001993715"),)
    elif re.search(r"(?:장애인|휠체어|접근가능한)화장실|화장실.{0,8}휠체어", raw):
        buildings = building_places(db)
        names = [(place, re.sub(r"\d{2}동$", "", normalize(place["name"]))) for place in buildings]
        specified = [place for place, name in names if len(name) >= 2 and name in raw
                     or place["building_no"] and place["building_no"] + "동" in raw]
        allowed = set(ACCESSIBLE_RESTROOM_BUILDINGS)
        places = sorted((place for place in (specified or buildings) if place["building_no"] in allowed),
                        key=lambda place: ACCESSIBLE_RESTROOM_BUILDINGS.index(place["building_no"]))
        if places:
            example = ", ".join(building_label(place) for place in places[:5])
            message = f"학교 안내에 장애인 화장실이 등록된 건물은 {example}" + (" 등입니다." if len(places) > 5 else "입니다.")
            message += " 학교 목록은 건물 단위이며 층과 호실은 현장 표지에서 확인해 주세요."
        else:
            message = "지정한 건물의 장애인 화장실은 학교 편의시설 목록에서 확인되지 않습니다. 공식 안내에서 인근 등록 건물을 확인하세요."
        sources = (ACCESSIBLE_RESTROOM_SOURCE,)
    elif "에서" not in raw and (door_query := re.match(
            r"^(.+?)(?:의)?(1층)?(전면|북동쪽|남서쪽|남동쪽|북서쪽|남쪽|북쪽|중앙|서쪽|동쪽|우상단|오른쪽위)?(?:출입구|입구|출입문)",raw)):
        key = door_query[1]
        if not any(door_query.groups()[1:]) and not re.fullmatch(
                r"(?:대강당|수성관|약학관|의학관|전자현미경동|(?:제1공학관)?23동|제2종합연구동|(?:기숙사)?(?:인관|예관|지관|신관(?:[ab]동)?))", key, re.I):
            return None
        dorm = re.fullmatch(r"(?:기숙사)?신관([ab])동", key, re.I)
        if dorm:
            key = "기숙사신관"
        places = [p for p in building_places(db) if key in
                  {normalize(n) for n in [p["name"],*p["aliases"],(p["building_no"] or "")+"동"]}]
        if len(places) != 1:
            return None
        owner = places[0]["id"]
        doors = db.execute("""SELECT e.node_id,e.name,n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.building_id=? AND (floor='1F' OR floor IS NULL)
            AND access_status IN ('public','scheduled')""",(owner,)).fetchall()
        if dorm:
            doors = [d for d in doors if dorm[1].upper()+"동" in d[1].split()]
        if door_query[2]:
            doors = [d for d in doors if d[0] not in ROADVIEWS]
        elif not door_query[3] and not any(d[0] in ROADVIEWS for d in doors):
            return None
        if door_query[3]:
            side = door_direction(raw, places[0]["building_no"])
            doors = [d for d in doors if side in d[1].split()]
        if not doors:
            return None
        exterior = any(d[0] in ROADVIEWS for d in doors)
        message = ("출입구는 " if exterior else "1층 출입구는 ") + ", ".join(d[1] for d in doors)
        message += "입니다. 길안내는 개방 시간과 관계없이 계산합니다. 실제 개방 여부는 현장에서 확인하세요."
        if exterior:
            message += " 거리뷰에서 외부 문만 확인한 곳은 연결 층이 미확인입니다."
        if len(doors)==1:
            entrance_point = list(doors[0][2:])
    elif ("에서" not in raw or "어디로들어" in raw or "어디서들어" in raw) and "26동" in raw and re.search(r"출입구|입구|어디로들어|어디서들어|어느문", raw):
        places = [place for place in building_places(db) if place["building_no"] == "26"]
        message = ("학교 자료와 피난도에서 제2공학관 26동 1층 현관과 서쪽 출구를 확인할 수 있습니다. "
                   "길안내는 중정 쪽 출입구로 연결됩니다. "
                   "정확한 문 위치와 현재 개방 여부는 현장 표지에서 확인해 주세요.")
        sources = (ENGINEERING_ENTRANCE_SOURCE,)
    elif re.fullmatch(r"(?:현재|지금)?(?:우천시?|비오면|비올때)(?:도보)?(?:경로|길)(?:안내|찾기)?(?:가)?(?:가능해|가능한가요|돼|되나요|할수있어|지원해)?", raw):
        message = ("우천 경로 안내를 이용할 수 있습니다. 출발 건물과 도착 건물을 알려주면 등록 보행망에서 실외 거리가 짧은 경로를 계산합니다. "
                   "실내 통로는 개방 시간에 관계없이 계산합니다.")
    else:
        return None

    return {"query": asdict(replace(query, kind="facility")), "analysis": {**analysis, "source": "campus-access-guide"},
            "places": places, "match_type": "exact", "relaxed_conditions": [], "message": "",
            "answer": {"text": message, "show_pins": bool(places), **({"pin_point": entrance_point} if entrance_point else {}),
                       "sources": [{"title": title, "url": url} for title, url in sources],
                       "references": [{"kind": "building", "id": place["id"]} for place in places]}}


# 호실과 연결층을 분석해 실내 전용 또는 혼합 경로 요청
def indoor_level_result(db, query, analysis):
    raw = re.sub(r"\s+", "", query.text.upper())
    if re.search(r"출입구|출입문|1층입구|실외|야외|밖으로|휠체어|계단없이|무단차|승강기|엘리베이터",raw):
        return
    sides = re.split(r"에서|부터|→|↔|->|~",raw,maxsplit=1)
    if len(sides)!=2 or not re.search(r"\d층|\dF|\d{4}|B\d",raw):
        return

    names = {"1과학관":"31","2과학관":"32","기초학문관":"51","생명공학관":"61",
             "학생회관":"03","학관":"03","복지회관":"04","복지관":"04","학술정보관":"48",
             "디도":"48","화학관":"33","반도체관":"40","산학":"85","CNS":"37","씨엔에스":"37","E센터":"36","이센터":"36",
             "1공학관":"21","2공학관":"25"}
    supported=set(names.values()) | {"22","23","26","27","62"}
    places_by_no = {p["building_no"] or p["name"]:p for p in building_places(db)}

    for gate in ("북서문","북문","정문","후문"):
        if gate in places_by_no:
            names[gate]=gate
    for code,building in places_by_no.items():
        if code and code not in supported and len(building["name"])>1:
            names.setdefault(building["name"].upper().replace(" ",""),code)

    wings, options = [], {}
    for side, part in zip(("origin","destination"),sides):
        room = re.search(r"(?<!\d)(\d{2}(?:B\d{2,3}|\d{3,4})(?:[A-Z]\d?)?)(?!\d)",part)
        level = re.search(r"(?<![0-9])(?:(지하|B)(\d)(?:층|F)?|(\d{1,2})(?:층|F))",part)
        number = re.search(r"(?<!\d)(\d{1,2})동",part)
        wing = number[1].zfill(2) if number else room[1][:2] if room else next(
            (w for name,w in names.items() if name in part and (name!="학관" or part.startswith("학관"))), None)
        if wing is None and wings and re.fullmatch(r"(?:지하|B)?\d(?:층|F)?(?:까지|으로|로|가는법|길안내|이동|실내|경로)*",part):
            wing = wings[0]
        if not wing or wing not in places_by_no:
            return
        wings.append(wing)
        if level:
            options[side+"_floor"] = "B"+level[2] if level[1] else level[3]+"F"
        if room:
            options[side+"_room"] = room[1]

    mixed = wings[0]!=wings[1] and not any(set(wings)<=group for group in (
            SCIENCE_BUILDINGS,{"36","37"},{"21","22","23","25","26","27"},{"33","40"}))
    if not options:
        return
    places = [places_by_no[n] for n in dict.fromkeys(wings)]
    start, end = places[0]["id"], places[-1]["id"]
    request = dict(mode="named",origin_building_id=start,kind="building",id=end,
                   preference="rain",indoor_segment=True,**options)
    answer = {"references":[{"kind":"building","id":p["id"]} for p in places],"show_pins":True}
    result = dict(query=asdict(replace(query,kind="facility")),match_type="exact",places=places,
                  analysis={**analysis,"source":"campus-indoor-guide"},relaxed_conditions=[],message="",answer=answer)
    if mixed:
        if any(w in {"36","37"} and (options.get(side+"_floor") in {"B2","B1","7F","8F"} or
                re.match(r"3[67](?:B|0?[78])",options.get(side+"_room","")))
               for side,w in zip(("origin","destination"),wings)):
            answer["text"]="E센터·CNS센터는 지하층 및 7·8층에서 1층까지 이어지는 계단 동선을 확인하지 못했습니다. 건물 출입구를 목적지로 선택하고 층간 이동은 현장 안내를 확인해 주세요."
            return result
        if any(w not in supported and any(key.startswith(side+"_") for key in options)
               for side,w in zip(("origin","destination"),wings)):
            answer["text"]="지정한 층이나 호실의 실내 이동 경로를 확인할 수 없습니다."
            return result
        request.update(indoor_segment=False, through_plan=True,
                       preference="rain" if re.search("우천|비안|비를|실내|비맞",raw) else "shortest")
    elif wings[0] not in supported:
        answer["text"]=places[0]["name"]+"은 실내 복도와 계단 위치가 확인되지 않아 층별 경로를 안내할 수 없습니다. 건물 위치와 현장 안내판을 확인해 주세요."
        return result

    try:
        preview = route(db,request)
    except ValueError as exc:
        answer["text"] = str(exc)
        if set(wings)<={"36","37"} and "호의 위치" not in str(exc):
            answer["text"] += " E센터와 CNS센터는 현재 1↔2층과 7↔8층 사이만 층간 이동을 안내합니다."
        return result

    if mixed:
        outside = preview["outdoor_distance_m"]
        departure = preview["origin"].get("access_point")
        if not departure or departure=="건물 주변 보행 접근점":
            departure = places[0]["name"]
        parts = [departure,*preview["transitions"],
                 preview["access_point"].get("name") or places[-1]["name"]]
        message = " → ".join(parts)
        if outside:
            message += f" · 실외 약 {round(outside)}m"
            if request["preference"]=="rain":
                message += " (실외 이동 필요)"
        answer.update(text=message+" · "+preview["approach_note"],route_note=message,show_pins=False,
                      named_route=dict(origins=[start],destinations=[end],preference=request["preference"],
                                       floor_options=dict(options,through_plan=True),preview=preview))
        return result

    names = {p["id"]:p["building_no"] for p in places_by_no.values()}
    # 층 번호를 안내 문구로 변환
    def floor_name(code):
        return "지하 "+code[1:]+"층" if code.startswith("B") else code[:-1]+"층"
    sequence = [f"{wings[0]}동 "+floor_name(preview["origin"]["floor"])]

    for edge in preview["edges"]:
        label = f"{names[edge['end_building']]}동 "+floor_name(edge["end_floor"])
        if edge["kind"]=="stairs":
            sequence.append(edge["name"].split("층 ")[-1])
        elif edge["kind"]=="bridge":
            sequence.append("구름다리")
        if label!=sequence[-1]:
            sequence.append(label)

    message = " → ".join(sequence)
    if preview.get("map_estimated"):
        message += " · 지도 점선은 실내 예상 경로입니다. 실내 경로 도면에서 층을 전환하세요."
    else:
        message += f" · 실내 약 {round(preview['distance'])}m."

    if any(k.endswith("_room") for k in options):
        message += " 호실 위치는 도면상 가까운 복도를 기준으로 계산합니다."
    if wings[0]!=wings[1]:
        message += " 연결부에 짧은 계단이 있을 수 있습니다."
    answer.update(text=message,route_note=message,show_pins=False,
                  named_route=dict(origins=[start],destinations=[end],preference="rain",
                                   indoor_segment=True,floor_options=options,preview=preview))

    return result


# 실내 통로 구간을 따라 경로 구성
def indoor_segment_route(db, origin, destination):
    start, end = origin["id"], destination["id"]
    if not segment_endpoints(dataset(db), start, end):
        return None
    request = {"mode": "named", "origin_building_id": start, "kind": "building",
               "id": end, "preference": "rain", "indoor_segment": True}

    try:
        preview = route(db, request)
    except ValueError:
        return None
    return {"origins": [start], "destinations": [end], "preference": "rain",
            "indoor_segment": True, "preview": preview}


# 실내 연결 통로와 이용 층 안내
def indoor_guide_result(db, query, analysis, proposed):
    raw = normalize(query.text)
    sources = ()
    level = None
    if re.search(r"휠체어|계단없이|무단차|승강기|엘리베이터", raw):
        return None

    if "에서" in raw and (engineering_rear_wing(raw) or re.search(r"출입구|출입문|1층입구",raw)):
        return None
    if re.search(r"(?:디도|삼성학술정보관|48동)(?:의|에있는|의어느층에)?(?:지하1층|1층)?(?:출입구|입구|게이트|정문|후문)", raw):
        numbers, message, sources = ("48",), LIBRARY_ENTRANCE_GUIDE, LIBRARY_ENTRANCE_SOURCES
    else:
        indoor_request = re.search(r"실내|통로|이어|연결|구름다리|우천|비(?:가)?오|비(?:를|가)?안맞|비(?:를)?피해|비(?:를)?맞지않", raw)
        explicit_wings = set(re.findall(r"(?<!\d)(\d{2})동", raw))
        same_engineering = (len(explicit_wings) == 2 and
                            (explicit_wings <= ENGINEERING_FIRST or explicit_wings <= ENGINEERING_SECOND) and
                            re.search(r"에서|↔|사이", raw) and not re.search(r"실외|야외|밖으로|지상도로", raw))
        if not indoor_request and not same_engineering and not ("23" in explicit_wings and explicit_wings & {"25", "26", "27"}):
            return None
        endpoints = []
        model_origin = normalize(proposed["origin"]) if proposed else ""
        for place in building_places(db):
            number = place["building_no"]
            if not number:
                continue
            bare_name = re.sub(r"\d{2}동$", "", place["name"])
            names = [number + "동"]
            if re.fullmatch(r"제[12]과학관", bare_name):
                names.extend((bare_name, bare_name.removeprefix("제")))
            elif number == "51" or number == "61" and not explicit_wings & {"61", "62"}:
                names.append(bare_name)
            starts = [raw.index(key) for name in names if (key := normalize(name)) and key in raw]
            if starts:
                endpoints.append((model_origin not in map(normalize, names), min(starts), number))
        ordered = [number for _, _, number in sorted(endpoints)]
        if not ordered and "구름다리" in raw:
            toward_second = re.search(r"(?:제)?1공(?:학관)?에서.*(?:제)?2공(?:학관)?", raw)
            ordered = ["23", "25"] if toward_second else ["25", "23"]
        bridge_request = len(ordered) == 2 and "23" in ordered and bool(set(ordered) & {"25", "26", "27"})
        if not indoor_request and not bridge_request and not same_engineering:
            return None
        if not indoor_request and "에서" in raw and set(ordered) == {"23", "25"}:
            return None
        # A building name shared by multiple wings needs a concrete wing number.
        if len(ordered)==2 and set(ordered)<=SCIENCE_BUILDINGS:
            requested = set(re.findall(r"(?:지하)?[0-9]+층", raw))
            if len(requested)>1:
                return None
            if requested:
                token = requested.pop()
                level = -1 if token.startswith("지하") else int(token[:-1])
        if len(ordered) != 2 or not (guide := passage_guide(*ordered, level=level)):
            return None
        numbers, message, sources = guide

    places_by_number = {place["building_no"]: place for place in building_places(db)}
    places = [places_by_number[number] for number in numbers if number in places_by_number]
    answer = {"text": message, "show_pins": True,
              "sources": [{"title": title, "url": url} for title, url in sources],
              "references": [{"kind": "building", "id": place["id"]} for place in places]}
    if level in (1,2,3) and len(numbers)>=2 and set(numbers)<=SCIENCE_BUILDINGS:
        pair = f"{numbers[0]}동 {level}층에서 {numbers[-1]}동 {level}층"
        guided = indoor_level_result(db,replace(query,text=pair),analysis)
        if guided:
            guided["query"] = asdict(replace(query,kind="facility"))
            return guided

    if level is not None and level != (1 if set(numbers)=={"61","62"} else 3):
        # Do not pair floor-specific text with a preview of a different floor.
        answer["route_note"] = "건물 상세에서 해당 층의 연결도를 확인하세요."
    elif len(places) >= 2 and (segment := indoor_segment_route(db, places[0], places[-1])):
        answer.update(named_route=segment, show_pins=False,
                      route_note="표시된 층의 실내 구간입니다. 해당 층까지 이동하는 경로는 건물 출입구 안내를 확인하세요.")
    elif len(places) == 2 and set(numbers) <= SCIENCE_BUILDINGS:
        answer["text"] += " 현재 실내 경로를 계산할 수 없습니다. 연결된 층과 현장 표지를 확인하세요."
        answer["route_note"] = "건물 상세에서 해당 층의 연결도를 확인하세요."

    return {"query": asdict(replace(query, kind="facility")), "match_type": "exact", "places": places,
            "analysis": {**analysis, "source": "campus-indoor-guide"}, "relaxed_conditions": [], "message": "",
            "answer": answer}


# AI 해석 여부와 검색 유형에 맞춰 조회·추천·경로 결과 반환
def search(db, request):  # [진입] serve.post_search에서 받은 요청을 유형별로 처리한다.
    kind, text = request.get("kind", "facility"), request.get("q")
    use_ai = request.get("use_ai", False)
    category = request.get("category", "")

    if (
        kind not in {"facility", "restaurant"}
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 200
        or type(use_ai) is not bool
    ):
        raise ValueError("검색어와 분석 방식을 확인해 주세요.")
    if use_ai and not ai_status(AI_CONFIG)["available"]:  # AI 설정이 없으면 여기서 거절한다. 호출 중 실패와 구분한다.
        raise PermissionError("AI 추천을 사용할 수 없습니다. 일반 검색을 이용해 주세요.")
    if kind != "restaurant" and request.get("meal") is not None:
        raise ValueError("식사 조건은 식당 검색에서 사용할 수 있습니다.")
    if not isinstance(category, str) or len(category) > 100 or (category and kind != "restaurant"):
        raise ValueError("식당 종류를 확인해 주세요.")

    previous_ids = request.get("previous_recommendation_ids", [])
    if (not isinstance(previous_ids, list) or len(previous_ids) > 2
            or any(type(identifier) is not int or identifier <= 0 for identifier in previous_ids)):
        raise ValueError("이전 식당 추천을 확인해 주세요.")

    analysis = {"source": "rules", "fallback_reason": None}  # [해석] 기본 출처는 규칙이며, AI 해석에 성공하면 아래에서 바뀐다.
    intent = None
    places, match_type, message = [], "empty", ""
    query = SearchQuery(kind, text.strip(), "", None)

    if use_ai:
        try:
            if contains_private_input(text):
                raise AIUnavailable("private_input")

            intent = interpret_question(text, kind)  # 질문을 구조화한다. 실제 장소와 경로는 이후 서버가 확인한다.
            analysis["source"] = "openai"
        except AIUnavailable as error:  # 호출 실패 시 원인을 남기고 아래의 검색 분기를 계속한다.
            analysis["fallback_reason"] = (
                "private_input" if error.args == ("private_input",) else "provider_unavailable"
            )

            if analysis["fallback_reason"] == "private_input":
                text = private_free_text(text)
                query = replace(query, text=text)
        except (ValueError, TypeError, KeyError, RecursionError, OSError):
            analysis["fallback_reason"] = "provider_unavailable"

    # A single explicit amount takes precedence over model rounding, including catalog requests.
    if intent and intent["scope"] == "restaurant" and "원" in text:
        try:
            _, stated = parse_menu_budget(normalize_menu_prices(text))
        except MealInputError:
            stated = None  # The normal search path handles ambiguous or invalid budgets.
        if stated is not None and 0 <= stated <= 1_000_000:
            intent = {**intent, "max_price": stated}

    detail = detail_request(db, text)  # [조기 반환 1] 특정 제휴점의 영업시간·메뉴 요청인지 확인한다.
    if detail and not category and not partner_question(text):
        rid, topic = detail
        place = get_place(db, "restaurant", rid)

        if topic == "hours":
            info = place.get("operating_hours") or "등록된 영업시간이 없습니다."
            if place.get("phone"):
                info += "\n문의 " + place["phone"]
            if "월요일" in text.replace(" ", ""):
                info = "\n".join(line for line in info.splitlines() if line.startswith(("월:", "월(", "문의 "))) or info
            summary = place["name"] + " 영업시간\n" + info
        else:
            menus = place["menus"]
            summary = f'{place["name"]} 등록 메뉴 {len(menus)}개입니다. 전체 가격은 매장 상세에서 확인하세요.'
            for menu in menus[:5]:
                sale = sale_menu(menu, place)
                price = (sale.get("price_label") or f"{sale['price']:,}원") if sale else "가격 확인 필요"
                summary += f"\n{menu['name']} · {price}"
        sources = []

        if (topic == "menu" and (place.get("source_url") or "").endswith("/menu/list")
                and (place.get("naver_url") or "").startswith("https://map.naver.com/p/entry/place/")):
            sources.append({"title":"네이버 지도 메뉴판 사진", "url":place["naver_url"]+"?placePath=%2Fmenu%2Flist"})
        analysis.update(operation="partner_detail", interpreted_by=analysis["source"], source="catalog")

        return {"query": asdict(replace(query, kind="restaurant")), "analysis": analysis,
                "match_type": "exact", "places": [place], "message": "", "relaxed_conditions": [],
                "answer": {"text": summary, "sources": sources, "references": [{"kind":"restaurant", "id":rid}]}}

    # 제휴 목록 요청은 일반 식당 추천보다 먼저 처리한다.
    if partner_question(text) or (intent and (intent.get("catalog") or {}).get("operation") == "partner"):
        places, answer = catalog_answer(restaurant_places(db), CatalogQuery("partner", "all", dish=text),
                                        datetime.now(KST), normalize, canonical_dish, None, category=category)
        analysis.update(operation="partner", interpreted_by=analysis["source"], source="catalog")

        return {"query": asdict(replace(query, kind="restaurant")), "analysis": analysis,
                "match_type": "exact" if places else "empty", "places": places,
                "message": "", "relaxed_conditions": [], "answer": answer}

    can_review = use_ai and analysis["fallback_reason"] != "private_input"  # [조기 반환 2] AI가 경로로 분류해도 건물 내 시설 조회인지 먼저 확인한다.
    if intent and intent["scope"] == "route" and (facility_name := in_building_lookup(db, text)):
        intent = {**intent, "scope": "facility", "target": "facility", "keyword": facility_name,
                  "route": None, "catalog": None}
        analysis["scope_resolution"] = "registered_facility"

    proposed = intent.get("route") if intent and intent["scope"] == "route" else None
    if (kind == "facility" or use_ai) and analysis["fallback_reason"] != "private_input":
        # 두 호실이나 연결층을 식별하면 도면 경로를 반환한다.
        if guided := indoor_level_result(db,query,analysis):
            return guided

    room_lookup = re.search(r"(?:\d{2}[Bb]?\d{2,4})\s*호", text) and not re.search(r"에서.+까지|길안내", text)
    if room_lookup and intent and intent["scope"] == "route":
        intent = None

    raw = normalize(text)
    if kind == "facility" or use_ai:
        if "투어" in raw and re.search(r"어디서보|어디에서.*보|어느탭|어떤탭|무슨탭|보는법", raw):
            return {"query": asdict(replace(query, kind="facility")), "places": [], "match_type": "empty",
                    "analysis": analysis, "message": "", "relaxed_conditions": [],
                    "answer": {"text": "상단 캠퍼스 투어 탭을 누르면 추천 방문 순서와 각 건물 설명을 볼 수 있습니다.", "references":[]}}

        if re.search(r"모바일학생증|전자학생증", raw) and re.search(r"앱|어플", raw) and not re.search(r"분실|재발급",raw):
            return campus_guide_result(db, text, analysis, get_guide(db, "student-id-mobile"))  # 모바일 학생증 앱 안내

    skip_shuttle = re.search(r"(?:셔틀(?:버스)?|통학버스)(?:은|는|을)?(?:말고|대신|제외)", raw)
    if use_ai and "지하철" in raw and re.search(r"노선|환승|시간표", raw):
        return {"query": asdict(query), "places": [], "match_type": "empty", "analysis": analysis,
                "message": OUTSIDE_ANSWER, "relaxed_conditions": [],
                "answer": {"text": OUTSIDE_ANSWER, "references": []}}

    if (kind == "facility" or use_ai) and not room_lookup and analysis["fallback_reason"] != "private_input":
        if not skip_shuttle and (advisory := campus_advisory_result(db, query, analysis, normalize)):
            return advisory  # 셔틀 또는 흡연구역 전용 답변

        if access := campus_access_result(db, query, analysis):
            return access  # 출입구와 이동 편의시설 안내

        if indoor_guide := indoor_guide_result(db, query, analysis, proposed):
            return indoor_guide  # 연결층과 구름다리를 이용한 실내 안내

        if named_route := named_walking_result(db, text, proposed):
            named_route["analysis"]["fallback_reason"] = analysis["fallback_reason"]
            # 출발지와 도착지를 이름으로 지정한 경로
            return review_compound_result(named_route, can_review)

        if study_room := named_study_room_result(db, query, analysis):
            return study_room  # 이름이 지정된 스터디룸

    if kind == "facility" or use_ai:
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

            return {"query": asdict(replace(query, kind="facility")), "match_type": "exact", "places": requested,
                    "analysis": analysis, "relaxed_conditions": [], "message": "", "answer": answer}

    raw = normalize(text)
    casual_meal = bool(CASUAL_MEAL.fullmatch(raw))
    food_profile = requested_profile(raw) if kind == "restaurant" or use_ai else None
    simple_dish_discovery = (
        (kind == "restaurant" or use_ai) and DISH_DISCOVERY.search(raw)
        and not ORDERED_RESULTS.search(raw)
        and not re.search(r"말고|대신|제외|영업|마감|가격|예산|이하|미만|\d+분|주소", raw)
        and any(dish in canonical_dish(text) for dish in COMMON_DISHES)
    )

    # Aggregate operations cannot enforce per-store menus or a walking time budget.
    time_request = bool(re.search(r"\d+분|(?:한|두|\d+)시간", raw) and
                        re.search(r"왕복|도보|걸어|먹|식사|돌아|공강|이동|다녀|남았", raw))
    address_request = "주소" in raw and (kind == "restaurant" or "메뉴" in raw or "점" in raw)
    specific_menu = bool(re.search(r"메뉴이름|메뉴명|파는지|대신|말고.*파는", raw))
    price_search = (restaurant_scope(raw) in {"all", "outside"}
                    and re.search(r"원(?:까지|이하|이내|아래|미만|뿐|을넘기지|으로|을넘지|을넘으면|을초과하면)|예산", raw)
                    and not re.search(r"몇개|개수|평균|표로|최저|제일싼|가장싼|정렬|영업|마감|오픈|문열|지금주문",raw))

    if use_ai and analysis["fallback_reason"] != "private_input" and not (
            casual_meal or food_profile or simple_dish_discovery or time_request or address_request or specific_menu or price_search):
        catalog_intent = intent if intent and intent["scope"] == "restaurant" and intent.get("catalog") else None
        # [집계] 조건이 맞으면 식당별 개수·가격·시간 등을 집계한다.
        catalog = restaurant_catalog_result(db, request, text, kind, category, catalog_intent)
        if catalog is None and catalog_intent:
            catalog = restaurant_catalog_result(db, request, text, kind, category)

        if catalog is not None:
            catalog["analysis"]["fallback_reason"] = analysis["fallback_reason"]
            return review_compound_result(catalog, can_review)

    plan = None
    if not text:
        return {"query": asdict(query), "match_type": "empty", "places": [], "analysis": analysis,
                "relaxed_conditions": [], "message": "",
                "answer": {"text": "장소 이름이나 필요한 일을 입력해 주세요.", "references": []}}

    direct_guide = guide_key(raw)  # [범위] 원문에서 직접 확인할 수 있는 안내 주제를 찾는다.
    amenity_keyword = amenity_facility_keyword(raw) if kind == "facility" or use_ai else ""
    if casual_meal or food_profile or simple_dish_discovery:
        intent = None
    if direct_guide in STUDY_GUIDE_KEYS and not can_use_study_guide(db, text):
        direct_guide = ""

    campus_guide = direct_guide in AMENITY_GUIDE_KEYS or direct_guide in LIBRARY_GUIDE_KEYS or direct_guide in STUDY_GUIDE_KEYS
    scope = ("restaurant" if casual_meal or food_profile or simple_dish_discovery else  # 음식·교내 안내 등 명시된 목적을 우선해 검색 범위를 정한다.
             "guide" if campus_guide or direct_guide == "disability-support"
             else "facility" if amenity_keyword
             else intent["scope"] if intent else kind)

    if (kind == "restaurant" or use_ai) and (address_request or time_request and re.search(r"식사|먹|밥|식당|메뉴|원", raw)):
        scope = "restaurant"
    if (kind == "restaurant" or use_ai) and price_search and re.search(r"먹|식당|카페|메뉴|밥|식사", raw) and scope != "out_of_scope":
        scope = "restaurant"

    if not use_ai and kind == "facility":
        if re.search(r"캠퍼스투어|신입생투어", raw) and re.search(r"순서|방문|코스", raw):
            scope = "tour"
        elif re.search(r"이앱|지도앱|이지도", raw) and re.search(r"이용|사용|여는방법", raw) and re.search(r"도면|도보|현재위치", raw):
            scope = "help"
        elif scope == "facility" and re.search(r"조용히공부", raw) and not re.search(r"팀플|회의|스터디룸", raw):
            amenity_keyword = "열람실"

    if scope == "route":  # 출발지·도착지가 확정되지 않은 경로 요청은 재입력을 안내한다.
        return {"query": asdict(query), "match_type": "empty", "places": [], "analysis": analysis,
                "relaxed_conditions": [], "message": "",
                "answer": {"text": "등록된 출발·도착 건물을 모두 확인하지 못했습니다. 건물 이름이나 동 번호로 다시 검색해 주세요.",
                           "references": []}}

    target = "meal" if casual_meal else intent["target"] if intent else "general"
    meal_style = "" if food_profile else meal_preference(raw, target)
    meal_before_class = bool(use_ai and re.search(r"밥먹고|식사하고", raw)
                             and re.search(r"(?:수업|강의).*(?:들어가|가야|가려)", raw))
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
    if scope == "restaurant" and not food_profile and (target != "restaurant" or dish_request or
                                  re.search(r"메뉴|세트|단품|파는지", text) and (store_term or "주소" not in text)):
        explicit_dish = requested_menu(db, text, keyword, target)
        if explicit_dish:
            meal_style, target = "", "menu"

    if not use_ai and scope == "restaurant" and not (explicit_dish or store_term or food_profile) and re.search(r"(?:아침|점심|저녁)까지먹",raw):
        meal_style = "meal"
    if scope == "facility" and "도면" in text and "검색" in text and re.search(r"이\s*(?:지도|앱)|건물의\s*층별", text):
        scope = "help"

    explicit_meal = meal_preference(raw, "general")
    facility = (
        named_facility(db, text, keyword)
        if not (explicit_meal or explicit_dish or store_term)
        and scope not in {"out_of_scope", "tour", "help"}
        else ""
    )
    if not facility and amenity_keyword and scope == "facility":
        facility = normalize(amenity_keyword)
    if not facility and scope == "facility":
        facility = scoped_facility_keyword(text)

    if not use_ai and scope == "facility":
        codes = {normalize(code) for code in ROOM_CODE.findall(text)}
        specific = [code for code in codes if code[-1:].isalpha() and code[:-1] in codes]
        if len(specific) == 1 and "뒤에" in text and "붙" in text:
            facility = specific[0]
        elif not facility and "gs25" in raw:
            facility = "gs25"

    if facility:
        scope, target, meal_style = "facility", "facility", ""

    key = direct_guide if scope not in {"out_of_scope", "restaurant", "tour"} else ""
    if not key and scope == "guide" and intent:
        key = guide_key(normalize(intent["keyword"]))
    if key in STUDY_GUIDE_KEYS and not can_use_study_guide(db, text):
        key = ""

    # [안내] 등록된 가이드가 있으면 후보 정렬을 생략한다.
    guide = get_guide(db, key) if key else None
    if guide:
        return campus_guide_result(db, text, analysis, guide, campus_guide)

    restaurant_area = restaurant_scope(raw) if scope == "restaurant" else "all"
    if scope == "out_of_scope":
        message = OUTSIDE_ANSWER
    elif scope == "guide":
        message = "등록한 학교 공식 안내에서 이 절차를 확인하지 못했습니다. 학생증, 증명서, 유실물 안내를 찾아볼 수 있습니다."
    elif scope == "tour":
        query = replace(query, kind="facility")
        # 검색창에서 요청한 투어 코스다. GET /api/tour는 이 함수를 거치지 않는다.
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
        try:  # [후보 1] 검색어와 예산, 식사·이동 시간 조건을 조합한다.
            search_text = normalize_meal_times(text) if scope == "restaurant" else text
            if scope == "restaurant" and not use_ai:
                search_text = re.sub(r"먹는\s*데만\s*(?=\d+\s*분)", "식사 시간 ", search_text)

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
                elif ROUND_TRIP.search(search_text) or meal_before_class:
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
            if food_profile:
                query = replace(query, terms="")
                analysis["food_profile"] = food_profile.key
            elif meal_style:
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

            if query.terms or query.max_price is not None or plan or suggest or meal_style or food_profile:
                places, match_type = rank_places(  # [후보 2] 첫 검색
                    db, query, plan, meal_form, category, suggest,
                    target=target,
                    meal_style=meal_style,
                    store_term=store_term,
                    restaurant_area=restaurant_area,
                    food_profile=food_profile
                )

                if (query.terms and (match_type != "exact" or len(places) < 2)
                        and not (explicit_dish or store_term or facility or target == "room" or ROOM_CODE.search(text))):
                    # 약한 결과만 DB 별칭·분류로 보완한다. 특정 호실·메뉴 등은 제외한다.
                    for term in registered_search_terms(db, query):
                        retry_query = replace(query, terms=term)
                        recovered, quality = rank_places(db, retry_query, plan, meal_form, category, False,
                                                         target=target, restaurant_area=restaurant_area)
                        if quality == "exact" and (match_type != "exact" or len(recovered) > len(places)):
                            if match_type == "exact":
                                known = {(p["kind"], p["id"]) for p in places}
                                places += [p for p in recovered if (p["kind"], p["id"]) not in known]
                            else:
                                places = recovered
                            query, match_type = retry_query, quality
                            analysis["search_expansion"] = term  # 더 나은 정확 일치를 찾은 경우에만 보완어를 기록한다.
                            break

                if meal_before_class and plan and plan.limit_minutes is not None:
                    now = datetime.now(KST)
                    open_places = []
                    for place in places:
                        travel = place["meal_estimate"]["travel_minutes"]
                        arrival = now + timedelta(minutes=math.ceil(travel / plan.legs))
                        active = active_hours(place.get("operating_hours"), arrival)
                        if active and active[0].order_status(active[1]) is not False and active[0].covers(active[1] + plan.dining_minutes):
                            open_places.append(place)
                    places = open_places
                    if not places:
                        match_type = "empty"
                        message = "이동·식사 시간과 도착 시 등록 영업시간을 모두 충족하는 식당을 찾지 못했습니다."
        except MealInputError as error:
            if not use_ai:
                raise
            message = str(error)

        if not message and match_type == "similar":
            message = "비슷한 이름이나 업무를 표시합니다."
        if plan and plan.limit_minutes is not None and plan.dining_minutes > plan.limit_minutes:
            places, match_type = [], "empty"
            message = (f"전체 {plan.limit_minutes}분보다 식사 시간 {plan.dining_minutes}분이 길어 "
                       "이동과 식사를 마칠 수 없습니다. 전체 시간을 늘려 주세요.")

        if not message and match_type == "empty":
            message = ("예산과 시간 조건에 맞는 식당이 없습니다. 조건을 조정해 다시 검색해 주세요."
                       if query.max_price is not None or (plan and plan.limit_minutes is not None) else
                       "검색 결과가 없습니다. 등록 자료에서 맞는 장소를 찾지 못했습니다. "
                       "자연과학캠퍼스 시설·호실이나 주변 식당을 안내합니다. 이 범위에서 질문해 주세요.")

        if plan:
            analysis["meal"] = {"limit_minutes": plan.limit_minutes, "legs": plan.legs,
                                "dining_minutes": plan.dining_minutes}

    building_alias_only = analysis.get("search_expansion") and places and all(p["kind"] == "building" for p in places)
    if can_review and scope in {"facility", "guide"} and (match_type != "exact" or building_alias_only):
        # [용도] 등록된 목적과 다시 연결할 수 있으면 해당 안내로 종료한다.
        if result := registered_purpose_result(db, text, analysis):
            return result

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
        and (casual_meal or food_profile or explicit_dish and DISH_DISCOVERY.search(raw))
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

    result = {  # [반환] 목록과 답변을 한 응답에 담는다.
        "query": asdict(query),
        "match_type": match_type,
        "places": places,
        "analysis": analysis,
        "relaxed_conditions": ["검색어 철자"] if match_type == "similar" else [],
        "message": message,
        "answer": answer
    }

    # 조건에 맞는 복합 질문만 근거를 재검토한다.
    return review_compound_result(result, can_review and not casual_meal)
