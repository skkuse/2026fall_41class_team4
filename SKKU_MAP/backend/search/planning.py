import re
from data.campus_guides import (
    AMENITY_GUIDE_KEYS, LIBRARY_GUIDE_KEYS, OTHER_CAMPUS, STUDY_GUIDE_KEYS, guide_key,
)
from backend.storage.repository import registered_categories
from backend.search.models import FoodSignals, SearchCommand
from backend.dining.context import preference as meal_preference, requested_profile
from backend.search.query import normalize
from backend.dining.catalog import restaurant_scope
from backend.search.terms import (
    CASUAL_MEAL, COMMON_DISHES, DISH_DISCOVERY, LOCATION_WORDS, ORDERED_RESULTS, ROOM_CODE,
    amenity_facility_keyword, canonical_dish, facility_target, named_facility,
    requested_menu, scoped_facility_keyword,
)


def food_signals(ctx):
    text, kind, use_ai = ctx.text, ctx.kind, ctx.use_ai
    raw = ctx.raw
    casual_meal = bool(CASUAL_MEAL.fullmatch(raw))
    food_profile = requested_profile(raw) if kind == "restaurant" or use_ai else None
    simple_dish_discovery = (
        (kind == "restaurant" or use_ai) and DISH_DISCOVERY.search(raw)
        and not ORDERED_RESULTS.search(raw)
        and not re.search(r"말고|대신|제외|영업|마감|가격|예산|이하|미만|\d+분|주소", raw)
        and any(dish in canonical_dish(text) for dish in COMMON_DISHES)
    )

    # 1개 메뉴나 이동 시간 조건은 식당별 집계에서 처리할 수 없다.
    time_request = bool(re.search(r"\d+분|(?:한|두|\d+)시간", raw) and
                        re.search(r"왕복|도보|걸어|먹|식사|돌아|공강|이동|다녀|남았", raw))
    address_request = "주소" in raw and (kind == "restaurant" or "메뉴" in raw or "점" in raw)
    specific_menu = bool(re.search(r"메뉴이름|메뉴명|파는지|대신|말고.*파는", raw))
    price_search = (restaurant_scope(raw) in {"all", "outside"}
                    and re.search(r"원(?:까지|이하|이내|아래|미만|뿐|을넘기지|으로|을넘지|을넘으면|을초과하면)|예산", raw)
                    and not re.search(r"몇개|개수|평균|표로|최저|제일싼|가장싼|정렬|영업|마감|오픈|문열|지금주문",raw))
    return FoodSignals(casual_meal, food_profile, bool(simple_dish_discovery),
                       time_request, address_request, specific_menu, bool(price_search))


def resolve_scope(db, ctx, signals):
    """원문에 명시된 조건과 등록된 장소 이름을 AI 추정보다 우선한다."""
    text, raw, kind, use_ai = ctx.text, ctx.raw, ctx.kind, ctx.use_ai
    time_request, address_request = signals.time_request, signals.address_request
    price_search = signals.price_search
    intent = ctx.intent
    direct_guide = guide_key(raw)  # [범위] 원문에서 직접 확인할 수 있는 안내 주제를 찾는다.
    amenity_keyword = amenity_facility_keyword(raw) if kind == "facility" or use_ai else ""
    if direct_guide in STUDY_GUIDE_KEYS and not can_use_study_guide(db, text):
        direct_guide = ""

    campus_guide = direct_guide in AMENITY_GUIDE_KEYS or direct_guide in LIBRARY_GUIDE_KEYS or direct_guide in STUDY_GUIDE_KEYS
    if signals.direct_search:
        scope = "restaurant"
    elif campus_guide or direct_guide == "disability-support":
        scope = "guide"
    elif amenity_keyword:
        scope = "facility"
    else:
        scope = intent["scope"] if intent else kind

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
    return scope, direct_guide, campus_guide, amenity_keyword


def venue_categories(db, ctx):
    """업종 추천은 DB 분류로 좁히고, 단순한 술자리 질문은 AI 장애 시에도 처리한다."""
    selected = (ctx.intent or {}).get("categories")
    if selected:  # AI 스키마 검증에서 일반 식당 추천에만 허용한다.
        return tuple(selected)
    if re.fullmatch(r"(?:친구들이랑|친구랑|가볍게|근처|학교근처|성대근처)*"
                    r"(?:술집|술(?:을)?(?:한잔)?(?:마실만한곳|마실곳|마시기좋은곳|마시고싶어|한잔|하고싶어|할곳|하기좋은곳)|2차갈만한곳)"
                    r"(?:좀)?(?:추천(?:해줘|해주세요)?)?[?!.]*", ctx.raw):
        return tuple(name for name in registered_categories(db)
                     if re.search(r"주점|호프|바\(BAR\)|이자카야|포장마차", name))
    return ()


def requested_store(db, text, scope, target):
    """주소나 위치 질문에서 가장 길게 일치하는 등록 상호를 찾는다."""
    address = "주소" in text
    by_name = scope in {"restaurant", "facility"} and (target == "restaurant" or LOCATION_WORDS.search(text))
    if scope == "out_of_scope" or not (address or by_name):
        return ""
    raw = normalize(text)
    spoken = normalize(re.sub(r"(?:은|는|이|가)\s+(?=[가-힣a-zA-Z0-9])", "", text))
    names = (normalize(name) for name, in db.execute("SELECT name FROM restaurants"))
    return max((name for name in names if len(name) >= 3 and (name in raw or address and name in spoken)),
               key=len, default="")


def ai_command(db, ctx) -> SearchCommand:
    """모델이 정한 기능은 유지하고 DB에서 쓸 조건만 만든다."""
    intent = ctx.intent
    scope, target = intent["scope"], intent["target"]
    keyword = normalize(intent["keyword"])
    if scope == "guide":
        key = intent.get("guide_key") or guide_key(ctx.raw) or guide_key(keyword)
        if key in STUDY_GUIDE_KEYS and not can_use_study_guide(db, ctx.text):
            key = ""
        return SearchCommand(scope=scope, guide_key=key,
                             campus_guide=key in (AMENITY_GUIDE_KEYS | LIBRARY_GUIDE_KEYS | STUDY_GUIDE_KEYS))
    if scope == "facility":
        building = normalize(intent.get("building", ""))
        if building and target != "building" and building in ctx.raw:
            keyword = keyword.removeprefix(building) or keyword
        amenity = amenity_facility_keyword(ctx.raw)
        facility = named_facility(db, ctx.text, keyword) or amenity
        return SearchCommand(scope=scope, target=target, keyword=keyword or building,
                             facility=normalize(facility or ""), amenity_keyword=amenity)
    if scope != "restaurant":
        return SearchCommand(scope=scope)

    categories = tuple(intent.get("categories", ()))
    # 특정 가게가 목적에 적합한지 물었다면 해당 상호를 우선한다.
    if re.search(r"어때|어떨까|괜찮|적합", ctx.raw) and not re.search("말고|제외|대신", ctx.raw):
        target = "restaurant"
    store = requested_store(db, ctx.text, scope, target)
    if store:
        keyword = store
    profile = requested_profile(ctx.raw) if not store else None
    casual = bool(CASUAL_MEAL.fullmatch(ctx.raw)) and not (store or categories)
    dish = requested_menu(db, ctx.text, keyword, target) if not (categories or profile or store) else ""
    style = "" if categories or profile or dish or store else meal_preference(ctx.raw, "meal" if casual else target)
    return SearchCommand(
        scope=scope, target="menu" if dish else target, keyword=keyword, suggest=not keyword,
        categories=categories if not store else (), store_term=store, explicit_dish=dish,
        restaurant_area=restaurant_scope(ctx.raw), casual_meal=casual, food_profile=profile, meal_style=style,
        meal_before_class=bool(re.search(r"(밥먹고|식사하고).*(수업|강의).*(들어가|가야|가려)", ctx.raw)),
        max_price=intent.get("max_price"), limit_minutes=intent.get("limit_minutes"),
        dining_minutes=intent.get("dining_minutes"), legs=intent.get("legs"),
    )


def plan_search(db, ctx, signals) -> SearchCommand:
    """일반 검색과 이전 검색 기록의 조건을 해석한다."""
    scope, direct_guide, campus_guide, amenity_keyword = resolve_scope(db, ctx, signals)
    categories = venue_categories(db, ctx)
    if categories:
        scope = "restaurant"

    if scope == "route":
        return SearchCommand(scope="route")

    text, raw, use_ai, intent = ctx.text, ctx.raw, ctx.use_ai, ctx.intent
    casual_meal, food_profile = signals.casual_meal, signals.food_profile
    target = "meal" if casual_meal else intent["target"] if intent else "general"
    meal_style = "" if food_profile or categories else meal_preference(raw, target)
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
    direct_address = "주소" in text
    store_term = requested_store(db, text, scope, target)
    if store_term and LOCATION_WORDS.search(text):
        scope = "restaurant"
        if not re.search(r"메뉴|가격|파는지", text):
            target, meal_style = "restaurant", ""

    dish_request = not store_term and not direct_address and (
        not LOCATION_WORDS.search(text) or re.search(r"먹을|먹고|먹으러|파는", text))
    if scope == "restaurant" and not categories and not food_profile and (target != "restaurant" or dish_request or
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
        if not (categories or explicit_meal or explicit_dish or store_term)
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
        key = intent.get("guide_key") or guide_key(normalize(keyword))
        campus_guide = key in AMENITY_GUIDE_KEYS or key in LIBRARY_GUIDE_KEYS or key in STUDY_GUIDE_KEYS
    if key in STUDY_GUIDE_KEYS and not can_use_study_guide(db, text):
        key = ""
    conditions = intent or {}
    return SearchCommand(
        keyword=normalize(keyword), suggest=bool(intent and not keyword and scope == "restaurant"),
        max_price=conditions.get("max_price"), limit_minutes=conditions.get("limit_minutes"),
        dining_minutes=conditions.get("dining_minutes"), legs=conditions.get("legs"),
        categories=categories if not store_term else (),
        scope=scope, target=target, facility=facility, amenity_keyword=amenity_keyword,
        guide_key=key, campus_guide=campus_guide, casual_meal=casual_meal,
        food_profile=food_profile, meal_style=meal_style, meal_before_class=meal_before_class,
        store_term=store_term, explicit_dish=explicit_dish,
        restaurant_area=restaurant_scope(raw) if scope == "restaurant" else "all",
    )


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
