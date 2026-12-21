"""일반·AI 검색의 공통 입력 검증과 개인정보 처리"""

from backend.ai.intent import contains_private_input, private_free_text
from backend.search.models import SearchContext
from backend.search.query import SearchQuery


def prepare_request(request):
    """입력 검증과 개인정보 처리는 모든 검색에 공통으로 적용한다."""
    kind, text = request.get("kind", "facility"), request.get("q")
    use_ai = request.get("use_ai", False)
    category = request.get("category", "")

    if (
        kind not in {"facility", "restaurant"}
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 200
        or type(use_ai) is not bool
    ):
        raise ValueError("검색어와 분석 방식을 확인해 주세요.")
    if kind != "restaurant" and request.get("meal") is not None:
        raise ValueError("식사 조건은 식당 검색에서 사용할 수 있습니다.")
    if not isinstance(category, str) or len(category) > 100 or (category and kind != "restaurant"):
        raise ValueError("식당 종류를 확인해 주세요.")

    previous_ids = request.get("previous_recommendation_ids", [])
    if (not isinstance(previous_ids, list) or len(previous_ids) > 2
            or any(type(identifier) is not int or identifier <= 0 for identifier in previous_ids)):
        raise ValueError("이전 식당 추천을 확인해 주세요.")

    analysis = {"source": "rules", "fallback_reason": None}
    if use_ai and contains_private_input(text):
        text = private_free_text(text)
        analysis["fallback_reason"] = "private_input"
    query = SearchQuery(kind, text.strip(), "", None)
    return SearchContext(request={**request, "q": text}, query=query, analysis=analysis)
