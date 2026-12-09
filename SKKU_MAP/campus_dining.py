"""Read dated meal listings and published service windows for the science campus."""

from dataclasses import dataclass
from datetime import date as calendar_date, datetime
from functools import lru_cache
from http.client import HTTPException
from html import unescape
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from routing import KST


URL = "https://www.skku.edu/skku/campus/support/welfare_11_1.do"
MEALS = {"breakfast": ("B", "조식"), "lunch": ("L", "중식"), "dinner": ("D", "석식")}


@dataclass(frozen=True)
class Cafeteria:
    name: str
    building: str
    location: str
    pattern: str
    area: str
    resource: str
    view: str
    meals: dict[str, tuple[str, str]]
    saturday: tuple[str, str] | None = None
    venue_hours_only: bool = False


RESTAURANTS = {
    "haeeoreum": Cafeteria("해오름", "26", "제2공학관 26동 지하 1층",
        r"해오름|공대식당|공식(?:오늘|메뉴|식단|점심|저녁|중식|석식|추천|뭐)", "20201251", "12", "D", {
            "lunch": ("11:00", "13:30"), "dinner": ("17:00", "18:20"),
    }),
    "haengdangol": Cafeteria("행단골", "03", "학생회관 1층",
        r"행단골|학생회관식당|천원(?:의)?아침밥", "20201104", "3", "W", {
            "breakfast": ("08:00", "09:00"), "lunch": ("11:30", "13:30"),
    }),
    "gusijae": Cafeteria("구시재", "04", "복지회관 3층",
        r"구시재", "20201040", "11", "W", {
            "lunch": ("11:30", "13:30"), "dinner": ("17:00", "18:30"),
    }),
    "s_lounge": Cafeteria("THE S LOUNGE", "37", "CNS센터 7층",
        r"(?:the)?slounge|(?:더)?에스라운지|s라운지|스카이라운지|구시아푸드마켓", "20201289", "17", "W",
        {"lunch": ("10:30", "19:30"), "dinner": ("10:30", "19:30")},
        saturday=("10:30", "15:00"), venue_hours_only=True),
}


def cafeteria_choices():
    """Export the school menu list without duplicating restaurant rules in the browser."""
    choices = []
    for key, place in RESTAURANTS.items():
        item = {"id": key, "name": place.name, "location": place.location,
                "building": place.building, "pattern": place.pattern, "meals": list(place.meals)}
        if place.venue_hours_only:
            item["venue_hours"] = {"weekday": next(iter(place.meals.values())), "saturday": place.saturday}
        choices.append(item)
    return choices


def plain(text):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())


def menu_rows(page, date, category, weekly=False):
    date_match = re.search(r'id="srDt"[^>]*\bvalue="([^"]+)"', page)
    meal_match = re.search(r'id="srCategory"[^>]*\bvalue="([^"]+)"', page)
    if not date_match or date_match[1] != date or not meal_match or meal_match[1] != category:
        raise ValueError("The official menu does not match the requested date and meal.")
    if weekly:
        return weekly_menu_rows(page, date)
    rows = []
    for block in re.split(r'<div\s+class="corner_box\b[^"]*"\s*>', page)[1:]:
        menu = re.search(r'<div\s+class="menu_title">\s*<pre>(.*?)</pre>', block, re.S)
        name = plain(menu[1]) if menu else ""
        if not name:
            continue
        category_match = re.search(r"<h5[^>]*>(.*?)</h5>", block, re.S)
        price = re.search(r"가격\s*:\s*([0-9][0-9,]*)\s*(?:원)?\s*</span>", block)
        rows.append({"name": name, "counter": plain(category_match[1]) if category_match else "",
                     "price": int(price[1].replace(",", "")) if price else None})
    return rows


def weekly_menu_rows(page, date):
    if 'class="weekly_list"' not in page:
        raise ValueError("The weekly menu layout was not found.")
    day = "(" + date[5:].replace("-", ".") + ")"
    weekday = "월화수목금토일"[calendar_date.fromisoformat(date).weekday()]
    for block in re.split(r'<div\s+class="weeListWrap"\s*>', page)[1:]:
        title = re.match(r'\s*<div\s+class="weeListTit"\s*>(.*?)</div>', block, re.S)
        if not title or not plain(title[1]).endswith(day):
            continue
        rows = []
        for counter, menu in re.findall(r'<div\s+class="weeListCont"\s*>\s*<h6>(.*?)</h6>\s*'
                                        r'<ul>\s*<li>\s*<span>메뉴</span>\s*<pre>(.*?)</pre>', block, re.S):
            label = plain(re.sub(r"<span>.*?</span>", "", counter, flags=re.S))
            lines = [plain(line).lstrip("/ ") for line in re.split(r"\r?\n|<br\s*/?>", menu)]
            replacements = [replacement[1] for line in lines if (replacement := re.fullmatch(
                weekday + r"요일(?:은|에는)\s+기존 메뉴 대신\s+(.+?)\s+메뉴 제공[.\s]*", line))]
            for line in replacements or lines:
                dated = re.match(r"^\[([월화수목금토일])\]\s*(.+)$", line)
                if dated and dated[1] != weekday:
                    continue
                if not line or re.match(r"[월화수목금토일]요일(?:은|에는)\s+기존 메뉴 대신", line):
                    continue
                for name in re.split(r"(?<=[)\]])\s*/\s*", dated[2] if dated else line):
                    name = name.strip()
                    if name:
                        rows.append(weekly_menu_item(name, label))
        return rows
    return []


def weekly_menu_item(name, counter):
    price = re.fullmatch(r"([^()\[\]/]+?)\s*[\[(]([0-9,]+|[0-9]+\.[0-9])\s*(?:원)?[\])]", name)
    if price:
        number = price[2].replace(",", "")
        value = int(number.replace(".", "")) * 100 if "." in number else int(number)
        if value >= 500:
            return {"name": price[1].strip(), "counter": counter, "price": value}
    return {"name": name, "counter": counter, "price": None}


@lru_cache(maxsize=24)
def fetch_menu(source, date, category, weekly, cache_window):
    with urlopen(Request(source, headers={"User-Agent": "SKKU MAP"}), timeout=4.5) as response:
        contents = response.read(2_097_153)
    if len(contents) > 2_097_152:
        raise ValueError("Official page exceeds the read limit.")
    return menu_rows(contents.decode("utf-8"), date, category, weekly=weekly)


def today_menu(meal, cafeteria="haeeoreum"):
    place = RESTAURANTS.get(cafeteria)
    if place is None or meal not in place.meals:
        raise ValueError("학교가 운영 시간을 안내한 식당과 식사를 선택해 주세요.")
    now = datetime.now(KST)
    date = now.date().isoformat()
    category, label = MEALS[meal]
    query = urlencode({"mode": "info", "conspaceCd": place.area, "srResId": place.resource, "srShowTime": place.view,
                       "srCategory": category, "srDt": date})
    source = URL + "?" + query
    saturday = now.weekday() == 5 and place.saturday is not None
    result = {"date": date, "meal": label, "source": source, "restaurant": place.name,
              "hours": place.saturday if saturday else place.meals[meal], "location": place.location,
              "now": now.strftime("%H:%M"), "weekday": now.weekday() < 5,
              "schedule_matches_day": now.weekday() < 5 or saturday,
              "hours_label": "토요일" if saturday else "평일",
              "venue_hours_only": place.venue_hours_only,
              "verified": False, "menus": []}
    if cafeteria == "haengdangol" and meal == "lunch":
        result["hours_note"] = "학기 중 11:00, 방학 중 11:30 시작"
    if place.venue_hours_only:
        result["hours_note"] = "식당 전체 운영시간 · 일요일·공휴일 휴무 · 코너별 주문 시간은 학교 안내에서 확인"
    try:
        menus = fetch_menu(source, date, category, place.view == "W", int(now.timestamp() // 300))
    except (OSError, HTTPException, ValueError):
        return result
    return {**result, "verified": True, "menus": menus}
