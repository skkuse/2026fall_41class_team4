import re
from collections import defaultdict
from dataclasses import replace
from backend.dining.context import EXTRAS
from backend.dining.meal import MealForm, Point
from backend.search.query import normalize, parse_menu_budget, prepare_search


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
    query, plan = prepare_search(spoken or text, kind, form)
    if kind == "restaurant" and not plan:
        residual, price = parse_menu_budget(spoken)
        query, _ = prepare_search(residual.strip() or "추천", kind, MealForm())
        query = replace(query, max_price=price)

    if kind == "restaurant" and form.max_price is not None:
        price = form.max_price if query.max_price is None else query.max_price
        if typed_price is not None:
            price = min(price, typed_price)
        query = replace(query, max_price=price)

    if query.max_price is not None and not -1 <= query.max_price <= 1_000_000:
        raise ValueError("메뉴 예산은 100만원 이내로 입력해 주세요.")
    return query, plan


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
