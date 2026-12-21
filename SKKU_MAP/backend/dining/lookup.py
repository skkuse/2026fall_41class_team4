"""제휴점 상세 조회와 식당 목록·가격·영업시간 집계."""

import re
from dataclasses import replace
from datetime import datetime

from backend.ai.intent import contains_private_input
from backend.dining.catalog import CatalogQuery, catalog_answer, resolve_catalog_query, restaurant_scope, sale_menu
from backend.dining.duration import parse_time_fields
from backend.dining.meal import MealForm, NamedOrigin, parse_meal_form
from backend.navigation.routing import KST
from backend.search.answers import search_result
from backend.search.query import SearchQuery, normalize, parse_menu_budget
from backend.search.terms import canonical_dish, meal_origin, normalize_menu_prices
from backend.storage.repository import get_place, restaurant_places
from data.partner_search import detail_request


def hours_summary(place, text):
    info = place.get("operating_hours") or "등록된 영업시간이 없습니다."
    if place.get("phone"):
        info += "\n문의 " + place["phone"]
    if "월요일" in text.replace(" ", ""):
        info = "\n".join(line for line in info.splitlines() if line.startswith(("월:", "월(", "문의 "))) or info
    summary = place["name"] + " 영업시간\n" + info
    return summary


def menu_summary(place):
    menus = place["menus"]
    summary = f'{place["name"]} 등록 메뉴 {len(menus)}개입니다. 전체 가격은 매장 상세에서 확인하세요.'
    for menu in menus[:5]:
        sale = sale_menu(menu, place)
        price = (sale.get("price_label") or f"{sale['price']:,}원") if sale else "가격 확인 필요"
        summary += f"\n{menu['name']} · {price}"
    return summary


def partner_detail(db, ctx):
    text, query, analysis = ctx.text, ctx.query, ctx.analysis
    detail = detail_request(db, text)
    intent = ctx.intent or {}
    if not detail and intent.get("action") in {"get_menu", "get_hours"}:
        # 모델이 뽑은 상호가 실제 질문과 등록 자료 모두에 있을 때만 사용한다.
        name = normalize(intent["keyword"])
        if name and name in ctx.raw:
            topic = "hours" if intent["action"] == "get_hours" else "menu"
            detail = detail_request(db, name + ("영업시간" if topic == "hours" else "메뉴"))
            if not detail:
                ids = [rid for rid, label in db.execute("SELECT id, name FROM restaurants")
                       if normalize(label) == name]
                if len(ids) == 1:
                    detail = ids[0], topic
    if not detail or ctx.category:
        return None
    rid, topic = detail
    place = get_place(db, "restaurant", rid)
    summary = hours_summary(place, text) if topic == "hours" else menu_summary(place)
    sources = []

    if (topic == "menu" and (place.get("source_url") or "").endswith("/menu/list")
            and (place.get("naver_url") or "").startswith("https://map.naver.com/p/entry/place/")):
        sources.append({"title":"네이버 지도 메뉴판 사진", "url":place["naver_url"]+"?placePath=%2Fmenu%2Flist"})
    analysis.update(operation="partner_detail", interpreted_by=analysis["source"], source="catalog")

    answer = {"text": summary, "sources": sources, "references": [{"kind": "restaurant", "id": rid}]}
    return search_result(replace(query, kind="restaurant"), analysis, [place], answer)


def partner_list(db, ctx):
    text, category = ctx.text, ctx.category
    analysis, query = ctx.analysis, ctx.query
    places, answer = catalog_answer(restaurant_places(db), CatalogQuery("partner", "all", dish=text),
                                    datetime.now(KST), normalize, canonical_dish, None, category=category)
    analysis.update(operation="partner", interpreted_by=analysis["source"], source="catalog")

    return search_result(replace(query, kind="restaurant"), analysis, places, answer,
                         "exact" if places else "empty")


def lookup_catalog(db, ctx):
    intent = ctx.intent
    if intent and intent["scope"] == "restaurant" and intent.get("catalog"):
        if result := restaurant_catalog_result(db, ctx, intent):
            return result
    return restaurant_catalog_result(db, ctx)


def restaurant_catalog_result(db, ctx, intent=None):
    request, text, kind, category = ctx.request, ctx.text, ctx.kind, ctx.category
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
    if intent and query.operation in {"cheapest", "ascending"} and intent.get("catalog"):
        requested = intent["catalog"].get("limit")
        if requested:
            query = replace(query, limit=requested)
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

    search_query = SearchQuery("restaurant", text.strip(), query.dish, query.price)
    analysis = {"source": "catalog", "operation": query.operation, "interpreted_by": interpreted_by,
                "fallback_reason": ctx.analysis["fallback_reason"]}
    return search_result(search_query, analysis, places, answer, "exact" if places else "empty")
