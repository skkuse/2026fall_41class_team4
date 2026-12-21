import math
from dataclasses import replace
from datetime import datetime, timedelta
from backend.dining.conditions import restaurant_conditions
from backend.dining.duration import parse_time_fields
from backend.dining.meal import MealForm, MealInputError, parse_meal_form
from backend.dining.hours import active_hours
from backend.navigation.routing import KST
from backend.search.models import Matches
from backend.search.ranking import rank_places, registered_search_terms
from backend.search.terms import ROOM_CODE, SUGGESTION_QUERIES, search_terms


def select_terms(ctx, command, query):
    """음식 유형 → 메뉴·상호 → 추천 → 시설 → AI 검색어 순으로 선택한다."""
    suggest = ctx.raw in SUGGESTION_QUERIES or command.suggest
    if command.categories:
        ctx.analysis["categories"] = list(command.categories)
        return replace(query, terms=""), True
    if command.food_profile:
        ctx.analysis["food_profile"] = command.food_profile.key
        terms = ""
    elif command.meal_style:
        ctx.analysis["meal_preference"] = command.meal_style
        terms = ""
    elif command.explicit_dish or command.store_term:
        terms = command.explicit_dish or command.store_term
        suggest = False
    elif suggest:
        terms = ""
    else:
        terms = command.facility or command.keyword or query.terms
    return replace(query, terms=terms), suggest


def ranked_matches(db, ctx, command, query, plan, meal_form, suggest):
    category = ctx.category if command.scope == ctx.kind else ""
    places, match_type = rank_places(db, query, plan, meal_form, category, suggest, command)
    exact_target = (command.explicit_dish or command.store_term or command.facility
                    or command.target == "room" or ROOM_CODE.search(ctx.text))
    if query.terms and not exact_target and (match_type != "exact" or len(places) < 2):
        # 약한 결과만 DB 별칭·분류로 보완한다. 특정 호실·메뉴 등은 제외한다.
        retry = replace(command, meal_style="", store_term="", food_profile=None)
        for term in registered_search_terms(db, query):
            retry_query = replace(query, terms=term)
            recovered, quality = rank_places(db, retry_query, plan, meal_form, category, False, retry)
            if quality == "exact" and (match_type != "exact" or len(recovered) > len(places)):
                if match_type == "exact":
                    known = {(p["kind"], p["id"]) for p in places}
                    places += [p for p in recovered if (p["kind"], p["id"]) not in known]
                else:
                    places = recovered
                query, match_type = retry_query, quality
                ctx.analysis["search_expansion"] = term  # 더 나은 정확 일치를 찾은 경우에만 보완어를 기록한다.
                break
    return Matches(query, places, match_type, plan=plan)


def find_candidates(db, ctx, command):
    """조건을 적용하고, 필요한 경우 DB 별칭으로 한 번 더 검색한다."""
    kind, scope, request = ctx.kind, command.scope, ctx.request
    query, analysis, use_ai = ctx.query, ctx.analysis, ctx.use_ai
    places, match_type, message, plan = [], "empty", "", None
    meal_form = (parse_meal_form(parse_time_fields(request.get("meal", {})))
                 if kind == scope == "restaurant" else MealForm())
    try:
        if scope == "restaurant":
            query, plan, meal_form = restaurant_conditions(db, ctx, command, meal_form)
        else:
            query, plan = search_terms(ctx.text, scope, meal_form)
            query = replace(query, text=ctx.text.strip())
        query, suggest = select_terms(ctx, command, query)
        if (query.terms or query.max_price is not None or plan or suggest
                or command.meal_style or command.food_profile):
            matches = ranked_matches(db, ctx, command, query, plan, meal_form, suggest)
            places, query, match_type = matches.places, matches.query, matches.match_type
            if command.meal_before_class and plan and plan.limit_minutes is not None:
                places = open_at_arrival(places, plan)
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
    return Matches(query, places, match_type, message, plan)

def open_at_arrival(places, plan):
    """수업 전 식사라면 도착부터 식사 종료까지 영업하는 매장만 남긴다."""
    now = datetime.now(KST)
    available = []
    for place in places:
        travel = place["meal_estimate"]["travel_minutes"]
        arrival = now + timedelta(minutes=math.ceil(travel / plan.legs))
        active = active_hours(place.get("operating_hours"), arrival)
        if active:
            hours, minute = active
            if hours.order_status(minute) is not False and hours.covers(minute + plan.dining_minutes):
                available.append(place)
    return available
