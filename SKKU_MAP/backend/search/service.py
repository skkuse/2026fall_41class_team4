"""방문자 검색의 처리 순서와 AI 호출 정책."""

from dataclasses import replace

from backend.ai.client import CONFIG_PATH, AIUnavailable, ai_status
from backend.ai.intent import interpret_question, private_free_text
from backend.dining.lookup import lookup_catalog, partner_detail, partner_list
from backend.dining.meal import MealInputError
from backend.search.answers import (
    build_answer, campus_guide_result, notice, registered_purpose_result,
)
from backend.search.composition import compose_answer
from backend.search.campus import campus_lookup, restroom_answer
from backend.search.actions import ACTIONS
from backend.search.planning import ai_command, food_signals, plan_search
from backend.search.requests import prepare_request
from backend.storage.repository import search_options
from backend.search.query import parse_menu_budget
from backend.search.terms import normalize_menu_prices
from data.campus_guides import get_guide
from data.partner_search import partner_question


def search(db, request):
    """검증을 통과한 AI 질문은 가장 먼저 해석한다. 로컬 검색은 일반 요청과 실패 시에 사용한다."""
    ctx = prepare_request(request)
    if ctx.ai_allowed:
        if not ai_status(CONFIG_PATH)["available"]:
            raise PermissionError("AI 추천을 사용할 수 없습니다. 일반 검색을 이용해 주세요.")
        interpret_request(db, ctx)

    if not ctx.text:
        return notice(ctx, "장소 이름이나 필요한 일을 입력해 주세요.")
    if ctx.intent and ctx.intent.get("action"):
        action = ctx.intent["action"]
        result = AI_ACTIONS[action](db, ctx)
        result["analysis"]["action"] = action
        return compose_answer(result, ctx.text)
    return local_search(db, ctx)


def place_search(db, ctx):
    """음식·시설명과 사용자가 명시한 조건을 적용한다."""
    return execute(db, ctx, ai_command(db, ctx))


def campus_search(db, ctx):
    return restroom_answer(db, ctx) or campus_lookup(db, ctx) or place_search(db, ctx)


def restaurant_detail(db, ctx):
    return partner_detail(db, ctx) or place_search(db, ctx)


def statistics(db, ctx):
    result = lookup_catalog(db, ctx)
    if result is None:
        return notice(ctx, "집계 조건을 확인할 수 없습니다. 메뉴명이나 비교할 항목을 입력해 주세요.")
    return result


def route_search(db, ctx):
    return campus_lookup(db, ctx) or place_search(db, ctx)


# 한 번에 한 기능만 호출한다. 장소 추천은 집계 코드에 들어가지 않는다.
AI_ACTIONS = {
    "search_facility": campus_search,
    "find_route": route_search,
    "get_guide": campus_search,
    "get_menu": restaurant_detail,
    "get_hours": restaurant_detail,
    "get_partners": partner_list,
    "get_statistics": statistics,
    "search_restaurant": place_search,
    "recommend_restaurant": place_search,
    "tour": place_search,
    "help": campus_search,
    "out_of_scope": place_search,
}


def local_search(db, ctx):
    """일반 요청과 해석 실패 시 기존 별칭, 장소, 제휴 및 시간 조건을 사용한다."""
    if partner_question(ctx.text):
        return partner_list(db, ctx)
    if result := partner_detail(db, ctx):
        return result
    if ctx.search_campus:
        if result := campus_lookup(db, ctx):
            return result
    food = food_signals(ctx)
    if ctx.use_ai and ctx.analysis["fallback_reason"] != "private_input" and food.allow_catalog and not (ctx.intent or {}).get("categories"):
        if result := lookup_catalog(db, ctx):
            return result
    return execute(db, ctx, plan_search(db, ctx, food))


def execute(db, ctx, command):
    """전용 조회에서 확정하지 못한 경로와 안내를 확인하고 검색 명령을 실행한다."""
    if command.scope == "route":
        return notice(ctx, "등록된 출발·도착 건물을 모두 확인하지 못했습니다. 건물 이름이나 동 번호로 다시 검색해 주세요.")
    if command.guide_key and (guide := get_guide(db, command.guide_key)):
        return campus_guide_result(db, ctx.text, ctx.analysis, guide, command.campus_guide)

    handler = ACTIONS[command.scope]
    matches = handler(db, ctx, command)
    if ctx.ai_allowed and command.scope in {"facility", "guide"} and matches.needs_purpose_check(ctx):
        if result := registered_purpose_result(db, ctx.text, ctx.analysis):
            return result
    return build_answer(db, ctx, command, matches)


def interpret_request(db, ctx):
    text = ctx.text
    try:
        intent = interpret_question(text, ctx.kind, search_options(db))
    except AIUnavailable as error:
        if error.args == ("private_input",):
            ctx.analysis["fallback_reason"] = "private_input"
            ctx.request["q"] = private_free_text(text)
            ctx.query = replace(ctx.query, text=ctx.text)
        else:
            ctx.analysis["fallback_reason"] = "provider_unavailable"
        return
    except (ValueError, TypeError, KeyError, RecursionError, OSError):
        ctx.analysis["fallback_reason"] = "provider_unavailable"
        return

    ctx.analysis["source"] = "openai"
    # AI가 잘못 해석했을 경우를 방지하기 위해 입력 기준으로 가격 값 보정
    if intent and intent["scope"] == "restaurant" and "원" in text:
        try:
            _, stated = parse_menu_budget(normalize_menu_prices(text))
        except MealInputError:
            stated = None  # 모호한 금액은 일반 검색에서 처리한다.
        if stated is not None and 0 <= stated <= 1_000_000:
            intent = {**intent, "max_price": stated}
    ctx.intent = intent
