"""Read-only restaurant operations over the registered catalog."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import re
import unicodedata

from data.partner_search import matching_partners, offer_lines
from data.restaurant_distance import distance
from backend.dining.context import EXTRAS, priority
from backend.dining.hours import DAYS, active_hours, display_clock, registered_hours


CAFES = re.compile(r"카페|디저트|커피")
MEAT = re.compile(r"고깃집|육류|고기구이|돼지고기구이|소고기구이|정육식당|삼겹살|갈비|곱창|막창")
SOUP = re.compile(r"국밥|찌개|설렁탕|곰탕|갈비탕|삼계탕|해장국|육개장|수제비|칼국수|쌀국수|우동|짬뽕|라멘|된장국|추어탕|국물")
SIDES = re.compile(r"^(?:군만두|공기|공깃|탕수육|소스|샷추가|기본반찬)|추가(?:메뉴|선택|옵션)?$|양념장|소스(?:\(|$)")
MINIMUM = re.compile(r"최소\s*(?:주문\s*)?([\d,]+)\s*원")
LOCATION = re.compile(r"(?P<basement>지하|B)?\s*(?P<floor>\d+)\s*층", re.I)
CLOCK_WORD = re.compile(r"(오전|오후|새벽|밤|저녁)?(\d{1,2})(?:시(?:(\d{1,2})분|(반))?|:([0-5]\d))")
MENU_OPERATIONS = {"menu", "price", "cheapest", "ascending", "count", "average", "names", "table", "budget"}
SCHEDULE_OPERATIONS = {"schedule", "currently_open", "open_cheapest", "weekend", "after", "closed_at",
                       "last_order", "latest_close", "order_at", "open_at"}
REGISTERED = "등록 자료 기준입니다. 임시 휴무나 당일 운영 변경은 매장에서 확인하세요."
SCHEDULE_SOURCE = {"title": "학교 자과캠 식단·배식 안내", "url": "https://www.skku.edu/skku/campus/support/welfare_11_1.do"}


# 가격 비교에 쓸 이름의 문자 폭과 대소문자 및 공백 통일
def price_name(value):
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


# 등록되었지만 가격 미확인인 항목 식별
def known_unconfirmed_price(menu, place):
    return (place["name"], price_name(menu["name"]), menu["price"]) == ("짱식당", "보쌈1인정식", 800)


# 실제 지불 가격으로 비교할 수 있는 판매 메뉴 반환
def sale_menu(menu, place, normalize=price_name, *, meal_only=False):
    """Return a comparable menu with the amount a visitor can actually pay."""
    name = normalize(menu["name"])
    if (menu["price_status"] != "fixed" or not isinstance(menu["price"], int) or menu["price"] <= 0
            or known_unconfirmed_price(menu, place)):
        return None
    minimum = MINIMUM.search(menu["name"])
    unit_pricing = bool(re.search(r"\(\s*\d+\s*(?:g|그램)\s*(?:당|[,)]|기준)", menu["name"], re.I) or
                        re.search(r"\d+\s*(?:g|그램)\s*당", menu["name"], re.I))
    if unit_pricing and not minimum:
        return None
    if meal_only and (EXTRAS.search(name) or SIDES.search(name)):
        return None
    if menu["name"].endswith(" (시작가)"):
        return {**menu, "price_label": f"{menu['price']:,}원부터"}
    if minimum:
        floor = int(minimum[1].replace(",", ""))
        label = f"표시가 {menu['price']:,}원 · 최소 주문 {floor:,}원"
        return {**menu, "unit_price": menu["price"], "price": max(menu["price"], floor), "price_label": label}
    return menu


# 층수를 읽기 쉬운 문자열로 변환
def floor_label(place):
    match = LOCATION.search(place.get("address") or "")
    if not match:
        return "층 미등록"
    return ("지하 " if match["basement"] else "") + match["floor"] + "층"


# 문장에 적힌 시각 추출
def words_at(raw):
    match = CLOCK_WORD.search(raw)
    if not match:
        return None
    period, hour, minute, half, colon = match.groups()
    hour, minute = int(hour), int(minute or colon or (30 if half else 0))
    if hour >= 24 or minute >= 60 or period and not 1 <= hour <= 12:
        return None
    if period:
        hour = hour % 12 + (12 if period in {"오후", "밤", "저녁"} and not (period == "밤" and hour == 12) else 0)
    return hour * 60 + minute


@dataclass(frozen=True)
class CatalogQuery:
    operation: str
    scope: str
    category: str = ""
    dish: str = ""
    limit: int | None = None
    price: int | None = None
    minute: int | None = None
    weekdays: tuple = ()
    landmark: str = ""
    store_name: str = ""


MODEL_OPERATIONS = tuple(sorted(MENU_OPERATIONS | SCHEDULE_OPERATIONS | {
    "group_floors", "vendors", "solo", "group", "mild", "soup", "near_cafe",
    "nearest_second", "nutrition", "partner", "directions",
}))
MODEL_SCOPES = ("all", "campus", "student_hall", "haengdangol", "haeeoreum")
MODEL_CATEGORIES = ("", "cafe", "korean", "meat")
MODEL_LANDMARKS = ("", "북문", "북서문", "정문", "후문", "서문")
CATALOG_SCHEMA = {
    "type":["object", "null"],
    "additionalProperties":False,
    "required":["operation", "scope", "category", "dish", "limit", "minute", "weekdays", "landmark"],
    "properties":{
        "operation":{"type":"string", "enum":list(MODEL_OPERATIONS)},
        "scope":{"type":"string", "enum":list(MODEL_SCOPES)},
        "category":{"type":"string", "enum":list(MODEL_CATEGORIES)},
        "dish":{"type":"string"},
        "limit":{"type":["integer", "null"], "minimum":1, "maximum":45, "description":"요청한 목록 개수만. 가격과 시간은 제외하며 개수 미지정 시 null"},
        "minute":{"type":["integer", "null"]},
        "weekdays":{"type":"array", "items":{"type":"integer"}},
        "landmark":{"type":"string", "enum":list(MODEL_LANDMARKS)},
    },
}


# 모델의 집계 조건을 검색 객체로 변환
def model_catalog_query(value, price):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != set(CATALOG_SCHEMA["required"]):
        raise ValueError("Invalid restaurant operation")
    for field, allowed in (("operation",MODEL_OPERATIONS),("scope",MODEL_SCOPES),
                           ("category",MODEL_CATEGORIES),("landmark",MODEL_LANDMARKS)):
        if value[field] not in allowed:
            raise ValueError("Invalid restaurant condition")
    limit, minute, weekdays, dish = (value[key] for key in ("limit","minute","weekdays","dish"))
    if (limit is not None and (type(limit) is not int or not 1 <= limit <= 45) or
            minute is not None and (type(minute) is not int or not 0 <= minute < 1440) or
            not isinstance(weekdays,list) or len(weekdays)>7 or any(type(i) is not int or not 0<=i<7 for i in weekdays) or
            not isinstance(dish,str) or len(dish)>60):
        raise ValueError("Invalid restaurant query fields")
    op = value["operation"]
    if op in {"last_order","closed_at","after","order_at","open_at"} and minute is None:
        return None
    if op == "near_cafe" and not value["landmark"] or op == "directions" and not dish:
        return None
    return CatalogQuery(**{**value,"weekdays":tuple(weekdays),"price":price})


# 교내와 교외 식당 요구 구분
def restaurant_scope(raw):
    if re.search(r"교외|학교(?:근처|주변|밖|앞)|캠퍼스(?:근처|주변|밖|앞)|자과캠(?:근처|주변|밖|앞)", raw):
        return "outside"
    if "행단골" in raw:
        return "haengdangol"
    if "해오름" in raw:
        return "haeeoreum"
    if "구시재" in raw:
        return "gusijae"
    if re.search(r"더에스라운지|(?:the)?slounge|에스라운지", raw):
        return "s_lounge"
    if re.search(r"학생회관(?!근처|주변|에서출발|부터)", raw):
        return "student_hall"
    if re.search(r"교내|학교안|캠퍼스안|자과캠내|학식|학교식당|학생식당|기숙사식당", raw):
        return "campus"
    return "all"


# 현재 질문과 직전 질문에서 집계 조건 추출
def catalog_query(text, previous, normalize, parse_budget):
    raw = normalize(text)
    previous = normalize(previous or "")
    follows = bool(re.search(r"^(?:그중|그가운데|아까|그결과)", raw))
    if "→" in text:
        first, last = text.split("→", 1)
        return catalog_query(last, first, normalize, parse_budget)
    if follows and not previous:
        return CatalogQuery("needs_context", "all")
    if follows and re.search(r"최저가|제일싸|가장저렴", raw):
        dish = re.search(r"돈가스|돈까스|돈카츠|국밥|마라탕|짜장면|자장면|국수|김밥", previous)
        return CatalogQuery("cheapest", restaurant_scope(previous), dish=dish[0]) if dish else CatalogQuery("needs_context", "all")
    scope = restaurant_scope(raw)
    dining = bool(re.search(r"식당|카페|밥|메뉴|한식집|고깃집|혼밥|해오름|행단골|먹|맛집|폐점|라스트오더|마라탕|돈[가까]스", raw))
    if not dining:
        return None
    category = "cafe" if "카페" in raw else "korean" if "한식" in raw else "meat" if re.search(r"고깃집|고기집", raw) else ""
    time = words_at(raw)
    weekday = re.search(r"(월|화|수|목|금|토|일)요일", raw)
    days = (DAYS.index(weekday[1]),) if weekday else (5, 6) if "주말" in raw else tuple(range(5)) if "평일" in raw else ()
    limit = re.search(r"(?<!\d)(\d{1,2}|[한두세네다섯여섯일이삼사오육])(?:곳|개매장)만", raw)
    quantities = dict(zip("한두세네일이삼사오육", (1, 2, 3, 4, 1, 2, 3, 4, 5, 6)))
    quantities.update({"다섯":5, "여섯":6})
    count = int(limit[1]) if limit and limit[1].isdigit() else quantities.get(limit[1]) if limit else None
    try:
        _, price = parse_budget(text)
    except ValueError:
        price = None

    if re.search(r"\d+(?:\.\d+)?kcal|칼로리|열량", raw):
        op = "nutrition"
    elif re.search(r"스꾸패스|skkupass|제휴(?:식당|매장)", raw):
        op = "partner"
    elif re.search(r"지금|현재", raw) and re.search(r"영업|문연|열려|여는", raw):
        op = "open_cheapest" if re.search(r"최저가|가장저렴", raw) else "currently_open"
    elif re.search(r"주말|토요일|일요일", raw) and re.search(r"열|여는|영업|문연", raw) and time is None:
        op = "weekend"
    elif "가장늦게" in raw and re.search(r"문닫|마감|폐점", raw):
        op = "latest_close"
    elif time is not None and re.search(r"라스트오더|주문마감|lastorder", raw):
        op = "last_order"
    elif time is not None and re.search(r"주문가능|주문할|주문되는", raw):
        op = "order_at"
    elif time is not None and re.search(r"넘어서|이후에도|넘어도", raw) and re.search(r"하는|영업|여는|열", raw):
        op = "after"
    elif time is not None and re.search(r"문닫|폐점|영업종료", raw):
        op = "closed_at"
    elif time is not None and re.search(r"영업|문연|열려|여는", raw):
        op = "open_at"
    elif scope in {"haengdangol", "haeeoreum", "gusijae", "s_lounge", "student_hall"} and re.search(r"몇시까지|운영시간|영업시간|마감시간|폐점", raw):
        op = "schedule"
    elif scope in {"all", "outside", "campus"} and re.search(r"두번째|2번째", raw) and "가까" in raw:
        op = "nearest_second"
    elif scope in {"all", "outside", "campus"} and re.search(r"공학관|[12]공|2[1-7]동", raw) and re.search(r"제일가까|가장가까", raw):
        op = "nearest_origin"
    elif scope in {"all", "outside", "campus"} and category == "cafe" and re.search(r"북문|정문|북서문|후문|서문", raw):
        op = "near_cafe"
    elif "혼밥" in raw:
        op = "solo"
    elif category == "meat" and re.search(r"여섯|6명|단체|회식", raw):
        op = "group"
    elif re.search(r"맵지않|안매운|순한맛", raw):
        op = "mild"
    elif re.search(r"국물(?:있는|요리|음식)", raw):
        op = "soup"
    elif re.search(r"최저가|가장저렴|제일싼", raw) and scope not in {"all", "outside"}:
        op = "cheapest"
    elif scope not in {"all", "outside"} and re.search(r"몇개|개수|봐야할갯수", raw) and "메뉴" in raw:
        op = "count"
    elif scope not in {"all", "outside"} and "평균" in raw and "가격" in raw:
        op = "average"
    elif scope not in {"all", "outside"} and re.search(r"오름차순|낮은순|저렴한순|싼순", raw) and "메뉴" in raw:
        op = "ascending"
    elif scope not in {"all", "outside"} and "층별" in raw:
        op = "group_floors"
    elif scope not in {"all", "outside"} and re.search(r"메뉴|가격", raw) and not re.search(r"추천|골라", raw):
        op = ("budget" if price is not None else "table" if "표로" in raw else
              "names" if "이름만" in raw else "price" if "가격" in raw else "menu")
    elif scope == "haengdangol" and re.search(r"어디|위치", raw):
        op = "location"
    elif scope in {"haengdangol", "student_hall"} and re.search(r"식당|매장", raw):
        op = "vendors"
        if not category and "식당" in raw:
            category = "dining"
    elif price is not None and re.search(r"먹을수|먹을만|먹을곳|식사할", raw) and not re.search(r"\d+분|시간", raw):
        op = "budget"
    elif re.search(r"가는길|길찾기", raw) and re.search(r"마라탕|국밥|돈[가까]스|김밥", raw):
        dish = re.search(r"마라탕|국밥|돈[가까]스|김밥", raw)[0]
        return CatalogQuery("directions", scope, dish=dish)
    else:
        return None
    gate = re.search(r"북서문|북문|정문|후문|서문", raw)
    return CatalogQuery(op, scope, category, limit=count, price=price, minute=time, weekdays=days,
                        landmark=gate[0] if gate else "")


# 직접 해석한 조건과 모델 조건 조정
def resolve_catalog_query(text, previous, normalize, parse_budget, intent):
    """Keep explicit catalog operations and constraints when the model disagrees."""
    query = catalog_query(text, previous, normalize, parse_budget)
    if query is not None:
        return query, "registered-rules"
    if intent:
        query = model_catalog_query(intent.get("catalog"), intent.get("max_price"))
        if query is not None:
            return query, "openai"
    return None, "registered-rules"


# 분류와 질의 범위에 맞는 장소 순회
def scope_places(places, query, category):
    for place in places:
        name, kind = place["name"], place["category"]
        if category and kind != category:
            continue
        if query.store_name and query.store_name != name:
            continue
        if not restaurant_in_scope(place, query.scope):
            continue
        if query.category == "cafe" and not CAFES.search(kind):
            continue
        if query.category == "dining" and CAFES.search(kind):
            continue
        if query.category == "korean" and kind not in {"한식", "국밥"}:
            continue
        if query.category == "meat" and not MEAT.search(name + " " + kind):
            continue
        if query.operation in {"currently_open", "weekend", "after", "open_at", "open_cheapest",
                               "nearest_origin", "nearest_second", "solo"} and not query.category and CAFES.search(kind):
            continue
        yield place


# 식당의 교내외 범위 일치 검사
def restaurant_in_scope(place, scope):
    if scope == "outside":
        return not place["is_on_campus"]
    if scope == "campus":
        return bool(place["is_on_campus"])
    if scope == "student_hall":
        return bool(place["is_on_campus"]) and "학생회관" in (place.get("address") or "")
    if scope == "haengdangol":
        return place["name"].startswith("행단골(")
    if scope == "haeeoreum":
        return place["name"] == "해오름식당"
    if scope == "gusijae":
        return place["name"] == "구시재식당"
    if scope == "s_lounge":
        return place["name"].startswith("THE S LOUNGE(")
    return True


# 영업 일정 표시 문구 생성
def schedule_text(schedule):
    if schedule is None:
        return "정보 없음"
    if not schedule.spans:
        return "휴무"
    value = " / ".join(f"{display_clock(a)}–{display_clock(b)}" for a, b in schedule.spans)
    if schedule.last_orders:
        value += " · 주문 마감 " + ", ".join(map(display_clock, schedule.last_orders))
    if schedule.breaks:
        value += " · 휴게 " + " / ".join(f"{display_clock(a)}–{display_clock(b)}" for a, b in schedule.breaks)
    return value


# 질문에 포함된 요일 추출
def weekdays_from(now, weekdays):
    # Compare each next occurrence. The exact-date exception, when present, wins.
    return [now.date()+timedelta(days=offset) for offset in range(7)
            if not weekdays or (now.weekday()+offset)%7 in weekdays]


# 안내 문장과 표와 장소 목록 조립
def answer_data(text, places=(), columns=(), rows=(), sources=(), *, place_limit=None):
    ordered = list(places)
    chosen = ordered[:place_limit] if place_limit is not None else ordered
    # Action buttons are a single shortcut row. All matching places remain in the map list.
    refs = [{"kind": place["kind"], "id": place["id"]} for place in chosen[:8]]
    answer = {"text":text, "references":refs, "sources":list(sources)}
    if columns:
        answer["table"] = {"columns":list(columns), "rows":list(rows)}
    return chosen, answer


# 지정한 시점의 영업 상태 분석
def analyze_schedule(places, query, now):
    op = query.operation
    schedules = [(place, [(day, registered_hours(place.get("operating_hours"), day))
                          for day in weekdays_from(now, query.weekdays)]) for place in places]
    source = (SCHEDULE_SOURCE,) if query.scope in {"haengdangol", "haeeoreum", "gusijae", "s_lounge", "campus", "student_hall"} else ()
    if op == "schedule":
        rows = []
        for restaurant, days in schedules:
            by_hours = {}
            for day, schedule in sorted(days, key=lambda value: value[0].weekday()):
                by_hours.setdefault(schedule_text(schedule), []).append(DAYS[day.weekday()])
            rows.extend([restaurant["name"], "·".join(names), label] for label, names in by_hours.items())
        if query.scope == "haeeoreum":
            return answer_data("해오름은 등록 평일 석식 기준 18:20에 배식을 마칩니다. 중식은 13:30에 종료됩니다. " + REGISTERED,
                               places, ("식당", "요일", "등록 운영시간"), rows, source)
        summary = "매장별 마지막 배식·영업 종료 시각입니다. " + REGISTERED
        return answer_data(summary, places, ("식당", "요일", "등록 운영시간"), rows, source)

    if op == "latest_close":
        rows, matched = [], {}
        for day in weekdays_from(now, query.weekdays):
            known = [(max(b for _, b in schedule.spans), place) for place, entries in schedules
                     for date, schedule in entries if date == day and schedule and schedule.spans]
            if known:
                latest = max(hour for hour, _ in known)
                for hour, place in known:
                    if hour == latest:
                        matched[place["id"]] = place
                        rows.append([DAYS[day.weekday()], place["name"], display_clock(hour)])
        return answer_data("등록된 운영시간 중 요일별 가장 늦게 닫는 카페입니다. " + REGISTERED,
                           matched.values(), ("요일", "카페", "폐점"), rows, source)

    minute = query.minute
    status = set()
    unconfirmed_order = {}
    matches, rows = [], []
    for place, days in schedules:
        selected = []
        if op == "currently_open":
            active = active_hours(place.get("operating_hours"), now)
            if active:
                schedule, _ = active
                selected.append(("현재", schedule))
        for day, schedule in days:
            if schedule is None:
                status.add(place["id"])
            if minute is not None and op in {"open_at", "order_at"}:
                previous_day = day - timedelta(days=1)
                previous = registered_hours(place.get("operating_hours"), previous_day)
                weekday = DAYS[day.weekday()]
                choices = ((weekday, schedule, minute),
                           (f"{weekday}({DAYS[previous_day.weekday()]}요일부터)", previous, minute + 1440))
                active = [(label, candidate, at) for label, candidate, at in choices
                          if candidate and candidate.covers(at)]
                confirmed = [(label, candidate) for label, candidate, at in active
                             if op == "open_at" or candidate.order_status(at) is True]
                if confirmed:
                    selected.append(confirmed[0])
                elif op == "order_at" and any(candidate.order_status(at) is None for _, candidate, at in active):
                    label, candidate, _ = next((item for item in active if item[1].order_status(item[2]) is None))
                    unconfirmed_order.setdefault(place["id"], (place, {}))[1].setdefault(schedule_text(candidate), []).append(label)
                continue
            if schedule is None:
                continue
            if op == "weekend" and schedule.spans:
                selected.append((DAYS[day.weekday()], schedule))
            if minute is None:
                continue
            if op == "closed_at" and schedule.spans and max(end for _, end in schedule.spans) % 1440 == minute:
                selected.append((DAYS[day.weekday()], schedule))
            if op == "last_order" and any(order % 1440 == minute for order in schedule.last_orders):
                selected.append((DAYS[day.weekday()], schedule))
            if op == "after" and any(end > minute and end > start for start, end in schedule.spans):
                selected.append((DAYS[day.weekday()], schedule))
        if not selected:
            continue
        matches.append(place)
        grouped = {}
        for day, schedule in selected:
            grouped.setdefault(schedule_text(schedule), []).append(day)
        rows.extend([place["name"], "·".join(labels), value] for value, labels in grouped.items())
    labels = {"currently_open":f"한국 시각 {now:%m-%d %H:%M}에 등록 일정상 영업시간 안에 있는 식당",
              "weekend":"등록 일정상 주말에 영업하는 교내 식당" if query.scope=="campus" else "등록 일정상 주말에 영업하는 식당",
              "after":f"{display_clock(minute or 0)} 이후 영업하는 요일이 등록된 식당",
              "last_order":f"주문 마감이 {display_clock(minute or 0)}으로 등록된 식당",
              "closed_at":f"폐점 또는 배식 종료가 {display_clock(minute or 0)}으로 등록된 식당",
              "open_at":f"{display_clock(minute or 0)}에 영업하는 요일이 등록된 식당",
              "order_at":f"{display_clock(minute or 0)}에 영업하며 라스트오더가 지나지 않은 식당"}
    if matches:
        summary = f"{labels[op]} {len(matches)}곳입니다. "
    elif op == "open_at" and query.scope == "campus":
        summary = f"교내에서 {display_clock(minute or 0)}에 영업하는 등록 식당은 없습니다. "
        if minute is not None and minute < 6 * 60 and not query.weekdays:
            starts = ((datetime.combine(day, time.min, now.tzinfo) + timedelta(minutes=start), place["name"])
                      for place, days in schedules for day, schedule in days if schedule for start, _ in schedule.spans
                      if (datetime.combine(day, time.min, now.tzinfo) + timedelta(minutes=start)) >= now)
            if next_start := min(starts, default=None):
                start_at, name = next_start
                summary += f"조회 시점 이후 가장 이른 등록 시작은 {name} {start_at:%m-%d %H:%M}입니다. "
    else:
        summary = f"{labels[op]}을 확인하지 못했습니다. "
    columns = ("식당", "요일", "등록 운영시간")
    if op == "order_at":
        columns += ("주문 마감 확인",)
        rows = [row + ["확인"] for row in rows]
        if unconfirmed_order:
            summary += f"해당 시각에 영업하지만 주문 마감이 미등록인 후보는 {len(unconfirmed_order)}곳입니다. "
            rows.extend([place["name"], "·".join(labels), hours, "미등록"]
                        for place, groups in unconfirmed_order.values() for hours, labels in groups.items())
    if op in {"last_order", "order_at"}:
        summary += "주문 마감이 기록된 매장만 주문 가능 여부를 확인했습니다. "
    if status:
        summary += f"요일별 운영 기록이 비어 있는 매장도 {len(status)}곳 있습니다. "
    results = matches or [place for place, _ in unconfirmed_order.values()]
    return answer_data(summary + REGISTERED, results, columns, rows, source)


# 질문 유형에 따라 집계 답변 생성
def catalog_answer(places, query, now, normalize, canonical_dish, origin, *, origin_name="", category="", location=None):
    op = query.operation
    places = list(scope_places(places, query, category))
    if op == "needs_context":
        return answer_data("비교할 이전 식당이나 메뉴 이름을 함께 입력해 주세요.")
    if op == "nutrition":
        return answer_data("등록 메뉴에는 제공량당 열량 정보가 없어 요청하신 기준을 확인할 수 없습니다.")
    if op == "partner":
        found = matching_partners(places, query.dish, category)
        if not found:
            return answer_data("조건에 맞는 총학생회 제휴 업체를 등록 자료에서 찾지 못했습니다.")
        for place in found:
            place["recommendation_reason"] = offer_lines(place)
        summary = (found[0]["name"] + " · " + offer_lines(found[0]) if len(found) == 1 else
                   f"총학생회 제휴 업체 {len(found)}곳입니다. 매장을 선택하면 혜택과 유의사항을 볼 수 있어요.")
        summary += "\n제58대 총학생회 자료에 유효기간이 없어 방문 전 매장에 확인해 주세요."
        return answer_data(summary, found)
    if op in SCHEDULE_OPERATIONS and op != "open_cheapest":
        return analyze_schedule(places, query, now)
    if op == "location" and places:
        return answer_data("행단골은 성균관대학교 자연과학캠퍼스 학생회관 1·2층에 있습니다.", places)
    if op in {"group_floors","vendors"}:
        rows = sorted(places, key=lambda p: (floor_label(p),p["name"]))
        total = len(rows)
        rows = rows[:query.limit] if query.limit is not None else rows
        if not rows:
            return answer_data("요청하신 건물에서 조건과 일치하는 등록 식당을 찾지 못했습니다.")
        if op == "vendors" and query.scope == "student_hall" and query.category == "dining" and query.limit is not None:
            table = []
            for place in rows:
                menus = (sale_menu(menu, place, canonical_dish, meal_only=True) for menu in place["menus"]
                         if priority(canonical_dish(menu["name"]), "meal"))
                menu = min((menu for menu in menus if menu), key=lambda item: (item["price"], item["name"]), default=None)
                if menu:
                    price = menu.get("price_label") or f"{menu['price']:,}원"
                    place.update(matching_menu=[menu], recommendation_reason=f"{menu['name']} · {price}",
                                 list_price=price)
                else:
                    place["list_price"] = ""
                table.append([floor_label(place), place["name"], place["category"],
                              place.get("recommendation_reason", "대표 식사 메뉴와 가격 미등록")])
            return answer_data(f"학생회관에 있는 등록 식당 {len(rows)}곳입니다.", rows,
                               ("층", "식당", "종류", "등록 식사 메뉴와 가격"), table)
        summary = f"등록 식당 {total}곳을 층별로 정리했습니다." if op == "group_floors" else f"조건에 맞는 등록 식당 {len(rows)}곳입니다."
        return answer_data(summary, rows, ("층","식당","종류"),
                           ([floor_label(p),p["name"],p["category"]] for p in rows))

    # 기준점에서 장소까지의 거리 계산
    def from_point(place, point):
        return distance(point, (place["latitude"], place["longitude"])) if point and place["latitude"] is not None else float("inf")

    # 주변 장소를 거리 기준으로 비교
    def nearby(pl, point):
        return sorted((p for p in pl if from_point(p, point) < float("inf")),
                      key=lambda p: (from_point(p, point), p["name"], p["id"]))

    if op in {"nearest_second","nearest_origin","near_cafe"}:
        point = location if query.landmark else origin
        ranked = nearby(places, point)
        label = query.landmark or origin_name or "삼성학술정보관"
        if op == "near_cafe":
            ranked = [p for p in ranked if from_point(p, point) <= 400]
        if op == "nearest_second":
            ranked = ranked[1:2]
        if op == "nearest_origin":
            ranked = ranked[:1]
        if not ranked:
            return answer_data(f"{label} 기준으로 비교할 수 있는 식당 좌표가 부족합니다.")
        note = " 우천 시 비를 피할 수 있는 도보 경로는 확인되지 않았습니다." if op == "nearest_origin" else ""
        summary = f"{label} 기준 등록 좌표의 직선거리로 비교했습니다." + note
        if op == "nearest_second":
            summary += " 거리가 같으면 매장명 순으로 정렬했습니다."
        if op == "near_cafe":
            summary += " 기준점에서 400m 이내입니다."
        measured = [{**p, "catalog_distance_m": from_point(p, point), "catalog_distance_origin": label} for p in ranked]
        return answer_data(summary, measured, ("장소","직선거리"),
                           ([p["name"],f"{round(p['catalog_distance_m'])}m"] for p in measured))
    if op == "group":
        ranked = nearby(places, origin)[:8]
        return answer_data("등록 업종·상호에서 찾은 고깃집 후보입니다. 6인 좌석, 예약 가능 여부는 매장에 확인해야 합니다.",
                           ranked, ("고깃집 후보","주소"), ([p["name"],p["address"] or "주소 미등록"] for p in ranked))
    if op == "open_cheapest":
        places = [p for p in places if active_hours(p.get("operating_hours"), now)]
    if op == "mild":
        tagged = [(p,m) for p in places for m in p["menus"]
                  if re.search(r"안\s*매운|맵지\s*않|순한\s*맛",m["name"])
                  and not ("추가" in m["name"] or SIDES.search(price_name(m["name"])) or EXTRAS.search(price_name(m["name"])))]
        if not tagged:
            return answer_data("등록 메뉴에서 맵지 않음을 확인할 수 있는 항목을 찾지 못했습니다. 맵기 조절은 매장에 확인해 주세요.")
        chosen = {p["id"]:p for p,m in tagged}
        return answer_data("등록 메뉴명에 ‘안 매운’ 또는 ‘순한 맛’ 표기가 있는 후보입니다.",
                           chosen.values(), ("식당","메뉴"), ([p["name"],m["name"]] for p,m in tagged))
    meal_only = op in {"budget","solo","soup","open_cheapest"}
    entries = []
    dish = canonical_dish(query.dish)
    top_stores = op in {"ascending", "cheapest"} and query.limit is not None and bool(dish)
    for place in places:
        for raw in place["menus"]:
            name = canonical_dish(raw["name"])
            if top_stores and re.search(r"사이즈업|추가|변경|주문시|주문가능|구매시|세트|리필|할인|쿠폰", name):
                continue
            if (dish and dish not in name) or (op == "soup" and not SOUP.search(name)):
                continue
            if op in {"solo","budget","open_cheapest"} and not dish and not priority(name,"meal"):
                continue
            if op == "directions":
                entries.append((place, raw))
                continue
            menu = sale_menu(raw, place, canonical_dish, meal_only=meal_only)
            if menu is None:
                if op in {"menu","names","table","price"} and query.price is None:
                    entries.append((place, {**raw,"price":None,"price_label":"비교 가능한 가격 미확인"}))
                continue
            if query.price is None or menu["price"] <= query.price:
                entries.append((place, menu))
    registered = len(entries)
    if not entries:
        extra = " 운영 정보가 없거나 휴무인 매장은 집계에서 제외했습니다." if op == "open_cheapest" else ""
        return answer_data("요청 조건과 일치하는 등록 메뉴를 확인하지 못했습니다." + extra)
    if op in {"cheapest","ascending","open_cheapest","count","average"}:
        entries.sort(key=lambda item:(item[1]["price"],item[0]["name"],item[1]["name"]))
    if top_stores:
        # 매장별 최저 단품 가격 한 건씩만 비교한다.
        cheapest = {}
        for place, menu in entries:
            cheapest.setdefault(place["id"], (place, menu))
        entries = list(cheapest.values())[:query.limit]
        op = "ascending"
    if op in {"cheapest","open_cheapest"}:
        lowest = entries[0][1]["price"]
        entries = [row for row in entries if row[1]["price"] == lowest]
    if op in {"budget","solo","soup","directions"}:
        entries.sort(key=lambda item:(from_point(item[0],origin), item[0]["name"], item[1]["price"] or 0, item[1]["name"]))
    chosen = {}
    chosen_menus = {}
    for place, menu in entries:
        chosen[place["id"]] = place
        chosen_menus.setdefault(place["id"], menu)
    if op in {"budget","solo","soup","directions"} and query.scope in {"all", "outside"}:
        chosen = dict(list(chosen.items())[:12])
        entries = [(p,chosen_menus[k]) for k,p in chosen.items()]
    for identifier, p in chosen.items():
        first = chosen_menus[identifier]
        if isinstance(first["price"], int) and op != "directions":
            p["matching_menu"] = [first]
    if op == "directions":
        return answer_data("요청하신 메뉴가 등록된 식당입니다. 목적지를 선택한 뒤 식당 상세의 도보 길찾기를 열 수 있습니다.",
                           chosen.values(), ("식당","주소"), ([p["name"],p["address"] or "주소 미등록"] for p in chosen.values()))
    if op == "names":
        return answer_data("\n".join(dict.fromkeys(menu["name"] for _,menu in entries)), chosen.values())
    context = ""
    if query.scope in {"haengdangol","student_hall"}:
        context = f"등록 매장 {len(places)}곳 중 메뉴 기록이 있는 {sum(bool(p['menus']) for p in places)}곳을 확인했습니다."
    if op == "count":
        label = f"{query.price:,}원 이하 등록 메뉴" if query.price is not None else "비교 가능한 등록 메뉴"
        return answer_data(f"{label}는 {registered}개입니다. {context}".strip())
    if op == "average":
        mean = sum(menu["price"] for _, menu in entries) / registered
        return answer_data(f"비교 가능한 등록 가격 {registered}개의 평균은 {mean:,.2f}원입니다. {context}".strip())
    summaries = {
        "cheapest":f"확인된 등록 메뉴의 최저가는 {entries[0][1]['price']:,}원입니다.",
        "open_cheapest":f"한국 시각 {now:%m-%d %H:%M}의 등록 영업시간과 식사 가격을 비교한 최저가는 {entries[0][1]['price']:,}원입니다. {REGISTERED}",
        "ascending":"비교 가능한 메뉴를 등록 가격이 낮은 순서로 정리했습니다.",
        "solo":"1인 식사로 주문할 만한 등록 메뉴입니다. 1인 좌석과 매장 이용 조건은 확인되지 않았습니다.",
        "soup":"메뉴명에서 국·탕·찌개·국물 면류를 확인한 식당입니다.",
        "budget":f"{query.price:,}원 이하로 가격이 확인된 식사 메뉴입니다." if query.price is not None else "가격이 확인된 식사 메뉴입니다.",
    }
    summary = " ".join(filter(None,[summaries.get(op,"등록 메뉴와 가격입니다."),context]))
    return answer_data(summary, chosen.values(), ("식당","메뉴","등록가 또는 최소 주문액"),
                       ([p["name"],m["name"],m.get("price_label") or f"{m['price']:,}원"] for p,m in entries))
