"""Parse search terms, menu prices and meal time conditions for the visitor API."""

import re
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from meal_search import MealForm, MealInputError, MealPlan, interpret_meal


_MEAL_PRICE = re.compile(
    r'(?:(?P<sign>[+−-])\s*|(?<![\d.+−-])(?<!\d,))'
    r'(?:(?:(?P<man>\d+)\s*|(?<!\w))만\s*(?:(?P<cheon>\d+)\s*천\s*)?'
    r'|(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>만|천)?\s*)원'
    r'(?:\s*(?P<comparison>이하|이내|미만|이상|초과|부터|대|[~∼–-])(?:(?:인|로|의)(?!\w))?)?'
)


@dataclass
class SearchQuery:
    """`parse_query()`가 만들고 방문자 검색에서 사용하는 조건이다.

    `kind`는 `facility`(건물과 시설) 또는 `restaurant`(식당)이다. `text`는
    응답에 담을 입력 원문에서 양끝 공백만 제거한 문자열이고, `terms`는 후보의
    이름·분류·업무·메뉴와 비교할 정규화 문자열이다. `max_price`는 정수 원 단위의
    최대 허용 메뉴 가격이며 `None`이면 가격으로 거르지 않는다.
    """
    kind: str
    text: str
    terms: str
    max_price: int | None = None


@dataclass(frozen=True)
class PreparedSearch:
    """로컬 검색 조건, 외부 분석 가능한 잔여 질문과 방문 시간 조건을 분리한다."""

    query: SearchQuery
    provider_text: str
    meal: MealPlan | None = None
    price_source: str | None = None


def normalize(text):
    """입력 문자열과 DB 검색용 필드를 같은 형태의 비교 문자열로 바꾼다.

    영문 대문자는 소문자로 만들고 숫자, 영문 소문자, 한글 완성형 음절을 남긴다.
    공백과 문장부호가 다른 `삼성 학술 정보관`과 `삼성학술정보관`은 따라서 같은
    키가 된다. 빈 문자열도 허용하며 비교할 글자가 없으면 빈 문자열을 반환한다.
    문자열이 아닌 값은 지원하지 않는다.
    """
    return re.sub(r'[^0-9a-z가-힣]', '', text.lower())


def parse_query(text, kind):
    """검색 문장 `text`와 검색 종류 `kind`에서 `SearchQuery`를 만든다.

    `kind`는 `facility` 또는 `restaurant`여야 한다. `text`는 공백 외 문자가
    있는 길이 200 이하의 문자열이어야 하며 조건을 위반하면 `ValueError`가 난다.
    식당 검색에서는 첫 금액 표현을 정수 원 단위 상한으로 옮기고 가격 표현,
    관용적 요청 문구를 지운 뒤 남은 문자열을 검색용 키로 정규화한다.
    """
    if kind not in ('facility', 'restaurant'):
        raise ValueError('시설 검색 또는 식당 검색을 선택하세요.')
    if not isinstance(text, str) or not text.strip() or len(text) > 200:
        raise ValueError('검색어를 1자 이상 200자 이하로 입력하세요.')
    terms = text.lower().replace(',', '')
    price = None
    match = re.search(r'(\d+(?:\.\d+)?)\s*(만|천)?\s*원', terms)
    if match and kind == 'restaurant':
        # `1.2만원`이나 `12,000원`을 정수 원으로 환산한다. 가격 비교는 `<=`를
        # 쓰므로 금액 직후에 `미만`이 오면 1원을 빼서 경계값을 제외한다.
        unit = {'만': 10000, '천': 1000, None: 1}[match.group(2)]
        price = int(float(match.group(1)) * unit)
        if '미만' in terms[match.end():match.end() + 6]:
            price -= 1
        terms = terms[:match.start()] + terms[match.end():]
    return SearchQuery(kind, text.strip(), _query_terms(terms), price)


def _query_terms(terms: str) -> str:
    """장소 이름과 비교할 키에서 공통 검색 요청 문구를 지운다."""
    # 등록된 목적이나 분류가 문장 가운데 남도록 자주 쓰는 요청 문구를 제거한다.
    # 긴 문구를 먼저 치환한 뒤 마지막에 검색 데이터가 사용하는 표현으로 통일한다.
    for filler in ('할 수 있는', '할수있는', '하고 싶어', '하고싶어', '어디야', '어디에',
                   '어디', '알려줘', '추천해줘', '추천', '찾아줘', '찾기', '이하', '미만',
                   '이내', '정도', '근처', '먹을', '있는', '가능한', '곳', '좀', '은?', '는?'):
        terms = terms.replace(filler, '')
    terms = terms.replace('프린트', '인쇄').replace('밥집', '한식').replace('커피', '카페')
    return normalize(terms)


def parse_menu_budget(text: str) -> tuple[str, int | None]:
    """문장에 적힌 메뉴 예산 하나를 정수 원 단위 상한으로 해석한다."""
    matches = list(_MEAL_PRICE.finditer(text))
    if not matches:
        return text, None
    match = matches[0]
    comparison = match['comparison']
    if len(matches) > 1 or comparison not in (None, '이하', '이내', '미만'):
        raise MealInputError('메뉴 예산은 상한으로 입력하세요. 예를 들어 1만원 이하로 입력하세요.')
    if match['sign'] in ('-', '−'):
        raise MealInputError('메뉴 예산은 0원 이상으로 입력하세요.')
    if match['amount'] is None:
        amount = int(match['man'] or 1) * 10000 + int(match['cheon'] or 0) * 1000
    else:
        unit = {'만': 10000, '천': 1000, None: 1}[match['unit']]
        amount = Decimal(match['amount'].replace(',', '')) * unit
    # 메뉴 가격은 정수다. 소수 금액 '미만'에서는 금액 이하의 최대 정수를 쓴다.
    price = int(amount)
    if comparison == '미만' and amount == price:
        price -= 1
    return text[:match.start()] + ' ' + text[match.end():], price


def prepare_search(text: str, kind: str, form: MealForm = MealForm()) -> PreparedSearch:
    """기존 검색은 유지하고 식사 시간 검색에서만 음식·가격 문장을 따로 만든다.

    API 응답에는 로컬 원문을 남긴다. 시간·현재 위치 표현은 서버 모델의 조건이므로
    외부 분석에 넘기는 문장과 기존 식당 이름·메뉴 비교에서 제외한다.
    """
    if kind not in ('facility', 'restaurant') or not text.strip() or len(text) > 200:
        return PreparedSearch(parse_query(text, kind), text)
    if kind != 'restaurant':
        return PreparedSearch(parse_query(text, kind), text.strip())
    intent = interpret_meal(text, form)
    if intent.plan is None:
        return PreparedSearch(parse_query(text, kind), text.strip())
    residual, explicit_price = parse_menu_budget(intent.residual)
    price_source = 'query' if explicit_price is not None else 'form' if form.max_price is not None else None
    price = explicit_price if explicit_price is not None else form.max_price
    query = SearchQuery(kind, text.strip(), _query_terms(residual.lower().replace(',', '')), price)
    # 키워드가 없는 시간·가격 조건은 로컬에서 이미 해석을 마쳤다.
    provider_text = intent.residual if query.terms else ''
    return PreparedSearch(query, provider_text, intent.plan, price_source)


def matching_menus(place, terms):
    """식당 `place`의 메뉴 목록에서 가격 비교에 사용할 부분 목록을 고른다.

    `place`는 DB에서 받은 이름, 분류, `menus`가 있는 식당 사전이고 `terms`는
    정규화한 검색 문자열이다. 가격만 입력했거나 조건이 식당 이름·분류와 같으면
    전체 메뉴를 반환한다. 그 외에는 서로 포함되는 메뉴 이름, 철자 유사도 0.65
    이상인 메뉴 순서로 찾고 둘 다 없으면 전체 메뉴를 돌려준다.
    """
    menus = place['menus']
    if terms in ('', normalize(place['category']), normalize(place['name'])):
        return menus
    named = [menu for menu in menus
             if normalize(menu['name']) in terms or terms in normalize(menu['name'])]
    if named:
        return named
    misspelled = [menu for menu in menus
                  if SequenceMatcher(None, terms, normalize(menu['name'])).ratio() >= 0.65]
    return misspelled or menus
