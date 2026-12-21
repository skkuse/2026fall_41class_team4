"""사용자 입력 → 검색 명령 → 조회 결과."""

from dataclasses import dataclass
from backend.dining.context import FoodProfile
from backend.dining.meal import MealPlan
from backend.search.query import SearchQuery, normalize


@dataclass
class SearchContext:
    """검색 한 건에 사용하는 질문, 입력 조건과 분석 결과."""
    request: dict
    query: SearchQuery
    analysis: dict
    intent: dict | None = None

    @property
    def text(self):
        return self.request["q"]

    @property
    def search_campus(self):
        return self.kind == "facility" or self.use_ai

    @property
    def raw(self):
        return normalize(self.text)

    @property
    def kind(self):
        return self.query.kind

    @property
    def use_ai(self):
        return self.request.get("use_ai", False)

    @property
    def category(self):
        return self.request.get("category", "")

    @property
    def ai_allowed(self):
        return self.use_ai and not self.analysis["fallback_reason"]


@dataclass(frozen=True)
class FoodSignals:
    casual_meal: bool
    food_profile: FoodProfile | None
    simple_dish_discovery: bool
    time_request: bool
    address_request: bool
    specific_menu: bool
    price_search: bool

    @property
    def direct_search(self):
        return bool(self.casual_meal or self.food_profile or self.simple_dish_discovery)

    @property
    def allow_catalog(self):
        return not (self.direct_search or self.time_request or self.address_request
                    or self.specific_menu or self.price_search)


@dataclass(frozen=True, kw_only=True)
class SearchCommand:
    """일반 검색과 AI 검색 모두 이 조건을 확정한 뒤 기능을 실행한다."""
    scope: str
    target: str = "general"
    keyword: str = ""
    suggest: bool = False

    # 시설과 학교 안내
    facility: str = ""
    amenity_keyword: str = ""
    guide_key: str = ""
    campus_guide: bool = False

    # 식당과 이동 조건
    max_price: int | None = None
    limit_minutes: int | None = None
    dining_minutes: int | None = None
    legs: int | None = None
    casual_meal: bool = False
    food_profile: FoodProfile | None = None
    meal_style: str = ""
    meal_before_class: bool = False
    store_term: str = ""
    explicit_dish: str = ""
    restaurant_area: str = "all"
    categories: tuple[str, ...] = ()


@dataclass
class Matches:
    query: SearchQuery
    places: list
    match_type: str = "empty"
    message: str = ""
    plan: MealPlan | None = None

    def needs_purpose_check(self, ctx):
        if self.match_type != "exact":
            return True
        return bool(ctx.analysis.get("search_expansion") and self.places
                    and all(p["kind"] == "building" for p in self.places))
