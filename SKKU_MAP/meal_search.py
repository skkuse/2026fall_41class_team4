"""식당 방문 시간 조건을 해석하고 출발점 기준 직선거리 추정치를 계산한다."""

import math
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

WALK_METERS_PER_MINUTE = 75
DEFAULT_DINING_MINUTES = 20
MAX_MINUTES = 1440
MAX_PRICE = 1_000_000
_DURATION = re.compile(r'(?<![\d.])([-−]?\s*\d+(?:\.\d+)?)\s*분(?=\s|[^가-힣]|$|내|안|이|미|정|만|까|으|쯤|식|걸|동안|거리)')
_HOUR_DURATION = re.compile(r'\d+(?:\.\d+)?\s*시간')
_LIMIT_SUFFIX = re.compile(r'\s*(미만|이내(?:로|에)?|이하|안(?:으로|에|쪽)?|내(?:로|에)?|까지|정도|쯤)')
_DISTANCE_SUFFIX = re.compile(r'\s*거리(?:의)?(?=\s|$|[,.!?])')
_MEAL_PREFIX = re.compile(r'(?:식사(?:\s*시간)?|먹는\s*시간)\s*(?:은|는|을|를|으로)?\s*[:=]?\s*$')
_MEAL_SUFFIX = re.compile(r'\s*(?:동안\s*)?(?:식사\s*시간|식사(?:\s*(?:포함|하고|는|를)|(?=\s|$)))')
_CURRENT = re.compile(r'(?:현재\s*위치|내\s*위치|지금\s*위치|내가\s*있는\s*곳|현\s*위치)\s*(?:에서|기준(?:으로)?|근처(?:에서)?|주변(?:에서)?)?|여기에서|여기서')
_DIRECTION = re.compile(r'(편도|왕복)\s*(?:으로|로|기준(?:으로)?)?')
_RETURN = re.compile(r'돌아(?:올|오는|오기|와)|다녀(?:올|오는|오기|와)')
_TRAVEL_ONLY = re.compile(r'(?:도보|이동|걷기|가는\s*시간)\s*만(?:\s*(?:으로|계산))?|(?:식사|먹는\s*시간)\s*(?:시간\s*)?제외')
_DINING_CONTEXT = re.compile(r'(?:식사|먹는\s*시간)\s*(?:시간\s*)?(?:포함|까지)|식사|먹(?:고|을|기|는|어|으러)')
_DINING_INCLUDED = re.compile(r'(?:식사|먹는\s*시간)\s*(?:시간\s*)?(?:포함|까지)')
_FILLERS = re.compile(
    r'먹을\s*만한|먹을\s*수\s*있는|먹고\s*(?:올\s*수\s*있는|올\s*만한|돌아올\s*수\s*있는)?|'
    r'식사할\s*만한|식사할\s*수\s*있는|식사\s*가능한|(?:걸어(?:서)?\s*)?갈\s*(?:만한|수\s*있는)|'
    r'(?:식당|음식점|맛집)(?:[이은을는](?=\s|$|[,.!?]))?|추천(?:해\s*줘)?|찾아\s*줘|알려\s*줘|걸어서|도보(?:로)?|'
    r'돌아(?:올|오는)|다녀(?:올|오는)|먹으러|근처|주변|가능한|있을까요|있나요|'
    r'어디(?:에)?\s*있(?:어요|어|나요|을까요|습니까)|어디(?:야|에)?|(?:^|\s)곳(?:을|이|은|도)?(?=\s|$)'
)
_COORDINATE_TEXT = re.compile(
    r'(?:위도|경도|좌표|latitude|longitude|\b(?:lat|lng|lon)\b|geo:|[°º]|지도\s*핀)|'
    r'(?<!\d)[+\-−]?\d{1,3}\.\d{2,}|'
    r'(?<!\d)[+\-−]?\d{1,3}(?:\.\d+)?\s*[,;/，]\s*[+\-−]?\d{1,3}(?:\.\d+)?(?![\d.,])|'
    r'(?<![\d.])[+\-−]?\d{1,3}(?:\.\d+)?\s+[+\-−]?\d{1,3}(?:\.\d+)?(?![\d.]|\s*[원분])|'
    r'(?<!\w)[+\-−]?\d{1,3}(?:\.\d+)?\s*[NS][,;/\s]*[+\-−]?\d{1,3}(?:\.\d+)?\s*[EW](?!\w)|'
    r'(?<!\w)[NS]\s*\d{1,3}(?:\.\d+)?[,;/\s]*[EW]\s*\d{1,3}(?:\.\d+)?(?![\d.])',
    re.IGNORECASE,
)


class MealInputError(ValueError):
    """사용자에게 그대로 알릴 수 있는 고정 한국어 식당 조건 오류다."""


@dataclass(frozen=True)
class Point:
    """검증된 위도·경도 쌍이다. 도 단위 좌표를 서버 계산에서만 사용한다."""

    latitude: float
    longitude: float


@dataclass(frozen=True)
class NamedOrigin:
    """브라우저에서 명시 선택한 교내 출발점의 등록 ID다."""

    node_id: int


@dataclass(frozen=True)
class MealForm:
    """식당 폼에서 보낸 조건이다. None은 사용자가 값을 지정하지 않았음을 뜻한다."""

    origin: NamedOrigin | Point | None = None
    limit_minutes: int | None = None
    legs: int | None = None
    dining_minutes: int | None = None
    max_price: int | None = None


@dataclass(frozen=True)
class MealPlan:
    """문장과 폼을 합친 시간 검색 조건이다. 시간 상한 없는 위치 검색도 지원한다."""

    origin: NamedOrigin | Point
    limit_minutes: int | None
    limit_exclusive: bool
    legs: int
    dining_minutes: int
    limit_source: str | None
    legs_source: str
    dining_source: str


@dataclass(frozen=True)
class MealIntent:
    """시간·위치 문구를 걷어낸 음식·가격 문장과 서버에서 계산할 조건이다."""

    residual: str
    plan: MealPlan | None = None


@dataclass(frozen=True)
class MealEstimate:
    """식당 한 곳의 직선 편도 미터와 정수 분이다. 비교에도 같은 총 분을 쓴다."""

    distance: float
    travel_minutes: int
    total_minutes: int


def valid_point(latitude, longitude) -> Point | None:
    """자료 또는 GPS의 좌표 쌍을 확인한다. 불리언과 비유한 수, 범위 밖 수는 거부한다."""
    if (type(latitude) not in (int, float) or type(longitude) not in (int, float)
            or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
        return None
    return Point(latitude, longitude)


def parse_meal_form(data) -> MealForm:
    """JSON 형태의 선택값을 좁힌다. 명시적 null, 형 변환과 추가 필드를 허용하지 않는다."""
    if not isinstance(data, dict) or data.keys() - {'origin', 'limit_minutes', 'legs', 'dining_minutes', 'max_price'}:
        raise MealInputError('식당 출발지와 시간 조건 형식을 확인하세요.')
    for key, low, high in (('limit_minutes', 1, MAX_MINUTES), ('legs', 1, 2),
                           ('dining_minutes', 0, MAX_MINUTES), ('max_price', 0, MAX_PRICE)):
        if key in data and (type(data[key]) is not int or not low <= data[key] <= high):
            raise MealInputError('시간·방향·메뉴 예산의 입력 범위를 확인하세요.')
    if 'origin' not in data:
        return MealForm(**data)
    value = data['origin']
    if isinstance(value, dict):
        if value.keys() == {'kind', 'latitude', 'longitude'} and value['kind'] == 'gps':
            point = valid_point(value['latitude'], value['longitude'])
            if point:
                return MealForm(**dict(data, origin=point))
        if (value.keys() == {'kind', 'node_id'} and value['kind'] == 'named'
                and type(value['node_id']) is int and 1 <= value['node_id'] <= 2**63 - 1):
            return MealForm(**dict(data, origin=NamedOrigin(value['node_id'])))
    raise MealInputError('현재 위치를 다시 확인하거나 등록된 출발지를 선택하세요.')


def coordinate_text(text: str) -> bool:
    """좌표 표현은 URL 인코딩이 여러 번 적용된 경우도 검사한다."""
    normalized = unicodedata.normalize('NFKC', text)
    while not _COORDINATE_TEXT.search(normalized):
        decoded = unicodedata.normalize('NFKC', unquote(normalized))
        if decoded == normalized:
            return False
        normalized = decoded
    return True


def _resolve_value(query, form, default):
    """이번 문장의 명시값, 직접 입력값, 앱 기본값 순으로 값과 출처를 반환한다."""
    if query is not None:
        return query, 'query'
    if form is not None:
        return form, 'form'
    return default, 'default'


def interpret_meal(text: str, form: MealForm) -> MealIntent:
    """시간 표현을 상한과 식사 시간으로 나눈다.

    역할을 명시한 식사 시간 한 개와 전체 상한 한 개를 조합할 수 있다. 같은 역할에
    시간 여러 개를 쓰거나 지원하지 않는 단위를 쓰면 예시와 함께 다시 입력을 요청한다.
    분 단위가 없어도 현재 위치 표현과 폼 시간 상한은 출발점 기준 검색을 시작한다.
    """
    normalized = unicodedata.normalize('NFKC', text)
    matches = list(_DURATION.finditer(normalized))
    current = _CURRENT.search(normalized)
    if _HOUR_DURATION.search(normalized):
        raise MealInputError('시간 조건은 분으로 입력하세요. 예를 들어 1시간 대신 60분을 입력하세요.')
    if not (matches or current or form.limit_minutes is not None or form.origin is not None):
        return MealIntent(text)

    directions = set(_DIRECTION.findall(normalized))
    if _RETURN.search(normalized):
        directions.add('왕복')
    if len(directions) > 1:
        raise MealInputError('문장에 편도와 왕복 중 한 가지만 입력하세요.')
    query_legs = {'편도': 1, '왕복': 2}.get(next(iter(directions), ''))
    travel_only = bool(_TRAVEL_ONLY.search(normalized))
    dining_context = bool(_DINING_CONTEXT.search(normalized))
    limits, dining_times, spans = [], [], []
    for match in matches:
        amount = match[1].strip()
        if not amount.isdecimal() or int(amount) > MAX_MINUTES:
            raise MealInputError('시간 조건은 0분 이상 1,440분 이하의 정수로 입력하세요.')
        minutes = int(amount)
        before, after = normalized[:match.start()], normalized[match.end():]
        prefix, suffix = _MEAL_PREFIX.search(before), _MEAL_SUFFIX.match(after)
        comparison = _LIMIT_SUFFIX.match(after)
        # 상한 표현은 뒤의 '식사'와 분리한다. 다만 수식어로 시작한 식사 시간은
        # 전체 상한과 역할이 다르므로 별도의 정확한 식사 시간으로 해석한다.
        if prefix or suffix and not comparison and not _DIRECTION.search(before[-8:]):
            dining_times.append(minutes)
            following = match.end() + (suffix.end() if suffix else 0)
            include = re.match(r'\s*포함(?:해서|하고|해)?', normalized[following:])
            spans.append((prefix.start() if prefix else match.start(),
                          following + (include.end() if include else 0)))
        else:
            limits.append((minutes, bool(comparison and comparison[1] == '미만')))
            ending = comparison.end() if comparison else 0
            distance = _DISTANCE_SUFFIX.match(after, ending)
            spans.append((match.start(), match.end() + (distance.end() if distance else ending)))
    if (len(limits) > 1 or len(dining_times) > 1
            or re.search(r'\d\s*[~～–-]\s*\d+\s*분', normalized)):
        raise MealInputError('시간 조건이 여러 가지입니다. 예를 들어 40분 이내, 식사 15분처럼 각각의 역할을 적으세요.')
    if (travel_only and (dining_times or _DINING_INCLUDED.search(normalized))
            or dining_times and not (limits or current or form.limit_minutes is not None)):
        raise MealInputError('이동만 계산하거나 식사 시간을 포함할 수 있습니다. 전체 제한은 예를 들어 40분 이내로 입력하세요.')
    if form.origin is None:
        raise MealInputError('시간·현재 위치 검색에는 출발지가 필요합니다. 내 현재 위치를 누르거나 출발지를 선택하세요.')

    limit, limit_source = _resolve_value(limits[0][0] if limits else None, form.limit_minutes, None)
    if limit == 0:
        raise MealInputError('전체 시간 제한은 1분 이상으로 입력하세요.')
    legs, legs_source = _resolve_value(query_legs, form.legs, 2)
    # '편도 10분'은 이동 자체에 대한 상한이다. 음식을 먹거나 식사를 포함한다는
    # 문구가 있으면 편도 이동에 식사 시간도 더한다. 명시적으로 쓴 식사 시간이 우선이다.
    implied_travel_only = query_legs == 1 and limits and not dining_context
    query_dining = dining_times[0] if dining_times else 0 if travel_only or implied_travel_only else None
    if query_dining is None and _DINING_INCLUDED.search(normalized) and form.dining_minutes == 0:
        query_dining = DEFAULT_DINING_MINUTES
    dining, dining_source = _resolve_value(query_dining, form.dining_minutes, DEFAULT_DINING_MINUTES)
    plan = MealPlan(form.origin, limit, bool(limits and limits[0][1]), legs, dining,
                    limit_source if limit is not None else None, legs_source, dining_source)

    # 원본 문장은 응답에 보존하고 시간·출발지를 지운 문장만 키워드와 예산 분석에 넘긴다.
    residual = normalized
    for start, end in reversed(spans):
        residual = residual[:start] + ' ' + residual[end:]
    for phrase in (_CURRENT, _DIRECTION, _TRAVEL_ONLY, _DINING_INCLUDED, _FILLERS):
        residual = phrase.sub(' ', residual)
    residual = re.sub(r'^\s*(?:에서|에|안에|내에|안으로|내로)(?=\s|$)\s*', '', residual)
    return MealIntent(' '.join(residual.split()).strip(' ,.!?·'), plan)


def estimate_meal(origin: Point, place: Point, plan: MealPlan) -> MealEstimate:
    """Haversine 편도 거리의 방향별 이동분을 한 번 올림하고 식사 시간을 더한다."""
    lat_a, lat_b = map(math.radians, (origin.latitude, place.latitude))
    delta_lat = lat_b - lat_a
    delta_lon = math.radians(place.longitude - origin.longitude)
    arc = math.sin(delta_lat / 2)**2 + math.cos(lat_a) * math.cos(lat_b) * math.sin(delta_lon / 2)**2
    distance = 2 * 6_371_000 * math.asin(math.sqrt(min(1, max(0, arc))))
    travel = math.ceil(plan.legs * distance / WALK_METERS_PER_MINUTE)
    return MealEstimate(distance, travel, travel + plan.dining_minutes)


def in_time_budget(estimate: MealEstimate, plan: MealPlan) -> bool:
    """카드에 표시하는 총 분으로 이내·미만 경계를 비교한다."""
    if plan.limit_minutes is None:
        return True
    return estimate.total_minutes < plan.limit_minutes if plan.limit_exclusive else estimate.total_minutes <= plan.limit_minutes
