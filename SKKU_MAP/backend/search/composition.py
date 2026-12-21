"""AI는 본문만 작성한다. 지도, 표, 출처와 다시 추천할 대상은 서버가 정한다."""
import json
import re

from backend.ai.intent import AIUnavailable, contains_private_input, generate_answer
from backend.dining.catalog import sale_menu

PRICE = re.compile(r"가격|얼마|예산|저렴|최저|싼|싸게|가성비|\d[\d,.]*\s*[천만]?원")
SIDE = re.compile(r"바게트|콜라|사이다|스프라이트|공깃밥|공기밥|추가|사이드")


def restaurant_facts(place, question, detail):
    """대표 메뉴를 최저가로 가정하지 않는다. 매장 상세 질문은 사이드도 조회한다."""
    priced = bool(PRICE.search(question))
    cheapest = re.search("가장 저렴|제일 저렴|최저|가장 싼|제일 싼", question)
    facts = {"name": place["name"], "category": place["category"]}
    if not priced and not detail and place.get("description"):
        facts["description"] = place["description"][:200]
    menus = place.get("menus", []) if detail or not priced else place.get("matching_menu", [])
    include_sides = SIDE.search(question) or detail and not re.search("둘이|두 명|식사|데이트|2인", question)
    choices = []
    prices = []
    for menu in menus:
        name = menu["name"]
        if not include_sides and SIDE.search(name):
            continue
        if priced:
            sale = sale_menu(menu, place)
            if not sale:
                continue
            prices.append((sale["price"], name))
            name += " " + (sale.get("price_label") or f"{sale['price']:,}원")
        choices.append(name.removesuffix(" (시작가)"))
    if detail and cheapest and prices:
        choices = [choices[prices.index(min(prices))]]
        facts["selection"] = "등록 가격을 비교한 최저가 메뉴"
    else:
        choices.sort(key=lambda name: (name.split(" (")[0] not in question, "2인" not in name))
    # 함께 먹을 세트가 있으면 관련 없는 단품과 긴 매장 소개는 생략한다.
    sharing = (not priced and re.search("데이트|소개팅", question)) or (detail and priced and re.search("둘이|두 명|2인", question))
    if sharing and not cheapest and (sets := [item for item in choices if "2인" in item]):
        choices = sets
    if not detail and not priced and choices:
        facts.pop("description", None)
    facts["menus"] = choices[:30 if detail else 2]
    if estimate := place.get("meal_estimate"):
        facts["estimated_minutes"] = estimate["total_minutes"]
    return facts


def answer_facts(result, question):
    answer = result["answer"]
    action = result["analysis"]["action"]
    location = re.search("주소|위치|가는 길", question) or ("어디" in question and action == "search_restaurant")
    if action in {"recommend_restaurant", "get_menu", "search_restaurant"} and not location:
        places = {p["id"]: p for p in result["places"] if p["kind"] == "restaurant"}
        stores = [restaurant_facts(places[ref["id"]], question, action == "get_menu")
                  for ref in answer["references"] if ref["id"] in places]
        if stores:
            facts = {"stores": stores}
            if any("estimated_minutes" in store for store in stores):
                facts["conditions"] = answer["text"].partition("\n")[2]
            if re.search("조용|소음|한적", question):
                facts["notice"] = "소음 수준은 확인할 수 없습니다. 조용하다고 추측하거나 다른 장소와 비교하지 마세요."
            return facts

    facts = {"summary": answer["text"][:1500]}
    if action == "search_facility" and re.search("조용|한적|소음", question):
        facts["notice"] = "현재 소음과 좌석 이용 가능 여부는 확인할 수 없습니다."
    if table := answer.get("table"):
        facts["columns"] = table["columns"]
        facts["rows"] = table["rows"][:5]
    return facts


def numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)))


def valid_stores(text, stores, amounts):
    """상호의 위치나 줄바꿈과 무관하게 매장과 가격을 확인한다."""
    if len(stores) == 1 and text.strip() in stores[0]["menus"]:
        return True
    if any(s["name"] not in text for s in stores):
        return False
    # 가격이 있는 문장에서는 언급된 매장의 가격만 허용한다.
    current = stores if len(stores) == 1 else []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        current = [s for s in stores if s["name"] in sentence] or current
        prices = set(re.findall(r"\d[\d,]*\s*[천만]?원", sentence))
        menus = " ".join(menu for s in current for menu in s["menus"])
        if prices - set(amounts) - set(re.findall(r"\d[\d,]*\s*원", menus)):
            return False
    return True


def compose_answer(result, question):
    """근거가 없거나 검증에 실패하면 기존 본문을 그대로 돌려준다."""
    analysis, answer = result["analysis"], result["answer"]
    if result["match_type"] != "exact" or not answer.get("text") or contains_private_input(question):
        return result
    # 경로는 AI 재작성 없이 실제 출발지·도착지와 연결 통로만 표시한다.
    if analysis.get("action") == "find_route" or answer.get("named_route"):
        return result
    facts = answer_facts(result, question)
    stores = facts.get("stores", [])
    # 모델이 응답하지 않아도 식당 추천에 최저가 사이드 메뉴를 붙이지 않는다.
    if stores and not PRICE.search(question) and re.search("데이트|소개팅", question):
        answer["text"] = "\n".join(s["name"] + " · " + (s.get("description") or s["category"]) for s in stores)
    source = json.dumps(facts, ensure_ascii=False)
    if contains_private_input(source) or len(source) > 4500:
        return result

    analysis["answer_review"] = "fallback"
    try:
        text = generate_answer(question, facts)
    except (AIUnavailable, OSError, ValueError, RecursionError):
        return result
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 600:
        return result
    amounts = re.findall(r"\d[\d,]*\s*[천만]?원", question)
    verified = source + " ".join(amounts)
    if contains_private_input(text) or re.search(r"https?://|[<>]|\[매장", text) or numbers(text) - numbers(verified):
        return result
    if "notice" in facts and not re.search("확인|알 수 없|보장", text):
        return result
    if stores and not valid_stores(text, stores, amounts):
        return result
    answer["text"] = text.strip()
    analysis["answer_review"] = "applied"
    return result
