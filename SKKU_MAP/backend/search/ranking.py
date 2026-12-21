"""시설과 식당의 후보 정렬, 추천 근거와 보완 검색어."""

import math
import re
from backend.dining.restaurant import apply_time_budget, reference_point, restaurant_candidates
from backend.search.facility import facility_candidates
from backend.search.query import normalize
from backend.search.terms import meal_origin


# 일치도에 따라 장소 후보 정렬
def rank_places(db, query, plan, meal_form, category, suggest, command):
    """장소 유형별 후보를 만든 뒤, 일치도와 이동 조건을 같은 순서로 비교한다."""
    origin = meal_origin(db, plan.origin) if plan else None
    if query.kind == "facility":
        candidates = facility_candidates(db, query, category, command, suggest)
    else:
        reference = reference_point(db, origin, meal_form)
        candidates = restaurant_candidates(db, query, category, command, origin, reference)

    exact, similar = [], []
    for place, rank, closeness, matched in candidates:
        if origin and not apply_time_budget(place, origin, plan):
            continue
        explain_match(place, query.kind, matched, suggest)
        if rank:
            exact.append((rank, place))
        else:
            similar.append((closeness, place))

    matches = exact or similar
    matches.sort(key=lambda item: (-item[0], item[1].get("meal_estimate", {}).get("total_minutes", 0),
                                   item[1].get("reference_distance_m", math.inf), item[1]["name"]))
    places = [place for score, place in matches]
    return places, "exact" if exact else "similar" if similar else "empty"


def explain_match(place, kind, matched, suggest):
    if kind == "restaurant" and place["matching_menu"]:
        menu = place["matching_menu"][0]
        place["recommendation_reason"] = f'{menu["name"]} {menu["price"]:,}원'
        if "meal_estimate" in place:
            place["recommendation_reason"] += f' · 이동·식사 총 {place["meal_estimate"]["total_minutes"]}분 예상'
    elif matched and (suggest or matched != place["name"]):
        place["recommendation_reason"] = "등록 정보 · " + matched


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
