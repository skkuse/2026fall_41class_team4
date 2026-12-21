"""업종·메뉴·가격 조건과 이동 가능한 범위를 확인한다."""

import math
import re
from data.restaurant_distance import distance
from backend.dining.context import CAFE_DESSERT, DIET_LABEL, EXTRA_MENU, EXTRAS, priority as meal_priority
from backend.dining.catalog import restaurant_in_scope, sale_menu
from backend.dining.meal import Point, estimate_meal, in_time_budget
from backend.search.matching import match_fields, similarity
from backend.search.query import matching_menus, normalize
from backend.search.terms import DIET_MENU_LABELS, QUOTED_MENU, canonical_dish, meal_origin, nearby_dish
from backend.storage.repository import restaurant_places


def reference_point(db, origin, meal_form):
    point = origin or (meal_origin(db, meal_form.origin) if meal_form.origin else None)
    if point:
        coords = point.latitude, point.longitude
        return coords if None not in coords else None
    row = db.execute("SELECT latitude,longitude FROM buildings WHERE building_no='48'").fetchone()
    return tuple(row) if row and None not in row else None


def restaurant_candidates(db, query, category, command, origin, reference):
    term = query.terms
    food_profile = command.food_profile
    dish = "" if command.meal_style or command.categories else nearby_dish(query.text, term, command.target)
    raw = normalize(query.text)
    diet = DIET_LABEL.search(raw)
    required = required_words(query.text, raw, diet) if dish else []
    exact_dish = bool(dish and dish not in DIET_MENU_LABELS and (QUOTED_MENU.search(query.text) or re.search(r"(?:메뉴이름|메뉴명).*등록", raw)))
    for place in restaurant_places(db):
        if command.categories and place["category"] not in command.categories:
            continue
        if category and place["category"] != category:
            continue
        if not restaurant_in_scope(place, command.restaurant_area):
            continue
        if food_profile and not re.search(food_profile.categories, place["category"]):
            continue
        fields, matched = match_fields(place, term)
        name = normalize(place["name"])
        if command.store_term and command.store_term not in name:
            continue
        rank = 2 if term in fields else 1 if matched or not term else 0
        closeness = similarity(term, fields, rank)
        if not dish and not rank and closeness < 0.68:
            continue
        rank = select_menus(place, query, rank, command, dish, exact_dish, required, diet)
        if rank is None:
            continue
        if reference and place["latitude"] is not None:
            place["reference_distance_m"] = round(distance(reference, (place["latitude"], place["longitude"])))
        if (not term and not origin and not food_profile and not command.categories
                and place.get("reference_distance_m", math.inf) > 1000):
            continue
        yield place, rank, closeness, matched


def required_words(text, raw, diet):
    required_menu_words = []
    if re.search(r"밥(?:이|도)?포함", raw):
        required_menu_words.append("밥")
    if "플레인맛" in raw:
        required_menu_words.append("플레인")
    if weight := re.search(r"(?<!\d)(\d+)\s*[gG](?![a-zA-Z])", text):
        required_menu_words.append(weight[1] + "g")
    if diet:
        required_menu_words.append(diet[0])
    return required_menu_words


def select_menus(place, query, rank, command, dish, exact_dish, required_menu_words, diet):
    """메뉴와 예산을 확인한다. None은 제외, 0은 유사 검색 후보를 뜻한다."""
    food_profile, meal_style = command.food_profile, command.meal_style
    term = query.terms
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
            return None
        rank = ranked[0][0]
        menus = [menu for _, menu in ranked[:2]]
    elif dish:
        menus = [menu for menu in place["menus"] if dish in canonical_dish(menu["name"]) and
                 (not EXTRAS.search(canonical_dish(menu["name"])) or EXTRAS.search(dish)) and
                 all(word in normalize(menu["name"]) for word in required_menu_words)]
        if exact_dish:
            menus = [menu for menu in menus if canonical_dish(menu["name"]) == dish]
        if not menus:
            return None
        rank = max(rank, 1)
    else:
        menus = matching_menus(place, term)
    if diet:
        menus = [menu for menu in menus if diet[0] in normalize(menu["name"])]
        if not menus:
            return None
    if meal_style:
        fixed = menus
    else:
        priced = (sale_menu(menu, place, canonical_dish, meal_only=bool(food_profile and food_profile.meal_only))
                  for menu in menus)
        fixed = sorted((menu for menu in priced if menu), key=lambda row: row["price"])
    eligible = [row for row in fixed if query.max_price is None or row["price"] <= query.max_price]
    if (query.max_price is not None or food_profile) and not eligible:
        return None
    place["matching_menu"] = eligible[:2]
    return rank


def apply_time_budget(place, origin, plan):
    if place["latitude"] is None:
        return False
    estimate = estimate_meal(origin, Point(place["latitude"], place["longitude"]), plan)
    if not in_time_budget(estimate, plan):
        return False
    place["meal_estimate"] = {"distance_m": estimate.distance, "travel_minutes": estimate.travel_minutes,
                              "total_minutes": estimate.total_minutes}
    return True
