"""가격, 출발지와 왕복 시간 등 사용자가 지정한 식사 조건을 우선 적용한다."""

import re
from dataclasses import replace
from backend.dining.duration import EXPLICIT_TOTAL, ONE_WAY, ROUND_TRIP, TRAVEL_ONLY, normalize_meal_times
from backend.dining.meal import MAX_MINUTES, MealInputError, NamedOrigin
from backend.search.query import parse_menu_budget
from backend.search.terms import normalize_menu_prices, search_terms


def restaurant_conditions(db, ctx, command, meal_form):
    """폼 입력, AI 추정, 원문의 명시적 시간과 가격 조건을 합친다."""
    text, use_ai = ctx.text, ctx.use_ai
    typed_price = meal_form.max_price
    search_text = normalize_meal_times(text)
    if not use_ai:
        search_text = re.sub(r"먹는\s*데만\s*(?=\d+\s*분)", "식사 시간 ", search_text)

    fields = {key: value for key, value in (
        ("limit_minutes", command.limit_minutes), ("dining_minutes", command.dining_minutes),
        ("legs", command.legs)) if value is not None}
    if fields.get("dining_minutes") == 0 and not TRAVEL_ONLY.search(text) and not re.search(r"(?<!\d)0\s*분", text):
        fields.pop("dining_minutes")
    if command.max_price is not None:
        fields["max_price"] = (command.max_price if meal_form.max_price is None
                               else min(meal_form.max_price, command.max_price))
    meal_form = replace(meal_form, **fields)

    total = EXPLICIT_TOTAL.search(search_text)
    if total and 0 < (minutes := int(total[1] or total[2])) <= MAX_MINUTES:
        meal_form = replace(meal_form, limit_minutes=minutes)
    if TRAVEL_ONLY.search(search_text):
        meal_form = replace(meal_form, dining_minutes=0)
    if ONE_WAY.search(search_text):
        meal_form = replace(meal_form, legs=1)
    elif ROUND_TRIP.search(search_text) or command.meal_before_class:
        meal_form = replace(meal_form, legs=2)

    if meal_form.origin is None and (
            meal_form.limit_minutes is not None or re.search(r"\d+\s*분", search_text)):
        origin = db.execute("SELECT node_id FROM buildings WHERE building_no='48'").fetchone()
        if origin and origin[0] is not None:
            meal_form = replace(meal_form, origin=NamedOrigin(origin[0]))

    try:
        query, plan = search_terms(search_text, "restaurant", meal_form, typed_price=typed_price)
    except MealInputError as error:
        has_interpreted_time = command.limit_minutes is not None or command.dining_minutes is not None
        has_interpreted_budget = command.max_price is not None
        if not (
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
        query, plan = search_terms(command.keyword or "추천", "restaurant", meal_form, typed_price=typed_price)

    query = replace(query, text=text.strip())
    if plan and total and meal_form.limit_minutes is not None:
        plan = replace(plan, limit_minutes=meal_form.limit_minutes)
    if plan and TRAVEL_ONLY.search(search_text):
        plan = replace(plan, dining_minutes=0)
    return query, plan, meal_form
