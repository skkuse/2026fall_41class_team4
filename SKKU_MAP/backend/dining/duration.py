"""Visitor search duration and deadline formats, normalized to minutes."""

from datetime import datetime, timedelta
from decimal import Decimal
import re
import unicodedata

from backend.dining.meal import MAX_MINUTES, MealInputError
from backend.navigation.routing import KST


HOURS = re.compile(r"(?<![\d.])(?P<hours>\d+(?:\.\d+)?|한|두|세|네)\s*시간"
                   r"(?:(?P<half>\s*반)|\s*(?P<minutes>\d{1,4})\s*분)?")
DEADLINE = re.compile(r"(?<!\d)(?P<day>오늘|내일)?\s*(?:(?P<period>오전|오후)\s*)?"
                      r"(?P<hour>\d{1,2})(?:시\s*(?:(?P<minute>\d{1,2})\s*분|(?P<half>반))?|:(?P<clock>\d{2}))\s*까지")
KOREAN_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4}
KOREAN_DIGITS = {word: number for number, word in enumerate("일이삼사오육칠팔구", 1)}
KOREAN_MINUTES = re.compile(r"(?<![가-힣\d])(?P<tens>[이삼사오육칠팔구])?십(?P<ones>[일이삼사오육칠팔구])?\s*분")
EXPLICIT_TOTAL = re.compile(r"(?:(?:총|전체|공강(?:이|은)?)\s*(\d+)\s*분|(\d+)\s*분\s*(?:짜리\s*공강|밖에|남(?:았|아)|뒤에|후(?:엔|에)|이내|이하|안(?:에|쪽)|내에))")
ROUND_TRIP = re.compile(r"왕복|복귀|갔?다\s*오|갔다\s*오|다녀|돌아(?:오|올|가|와)|다시\s*(?:들어|오|와)")
TRAVEL_ONLY = re.compile(r"(?:가는\s*(?:길|데)|도보|이동|걷기)\s*만|(?:식사|먹는|마시는|사는|받는)\s*시간(?:은|을)?\s*(?:빼|제외|없이)")
ONE_WAY = re.compile(r"편도|가는\s*(?:길|데)\s*만")
DINING_BEFORE = re.compile(r"먹(?:는|을)\s*데(?:에는|에|는|은)?\s*(\d+)\s*분")
DINING_AFTER = re.compile(r"(?<!\d)(\d+)\s*분\s+식사(?:까지|를|는|에)?(?![가-힣])")


# 시간·분 표현을 분으로 환산
def duration_minutes(match):
    hours = match["hours"]
    minutes = Decimal(KOREAN_HOURS.get(hours, hours)) * 60 + int(match["minutes"] or 0)
    if match["half"]:
        minutes += 30
    if not 0 <= minutes <= MAX_MINUTES or minutes != int(minutes):
        raise MealInputError("시간 조건은 0분 이상 24시간 이하의 분 단위로 입력해 주세요.")
    return int(minutes)


# 여러 식사 시간 표현을 통일
def normalize_meal_times(question, now=None):
    text = unicodedata.normalize("NFKC", question)
    text = KOREAN_MINUTES.sub(lambda m: f"{10 * KOREAN_DIGITS.get(m['tens'], 1) + KOREAN_DIGITS.get(m['ones'], 0)}분", text)

    # 지정 시각까지 남은 분 계산
    def deadline_minutes(match):
        current = now or datetime.now(KST)
        hour = int(match["hour"])
        minute = int(match["minute"] or match["clock"] or (30 if match["half"] else 0))
        period = match["period"]
        if minute >= 60 or hour >= 24 or (period and not 1 <= hour <= 12):
            raise MealInputError("마감 시각을 확인해 주세요. 예를 들어 오후 2시 또는 14:30으로 입력할 수 있습니다.")
        if period:
            hour = hour % 12 + (12 if period == "오후" else 0)
        target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if match["day"] == "내일":
            target += timedelta(days=1)
        remaining = int((target - current).total_seconds() // 60)
        if not 1 <= remaining <= MAX_MINUTES:
            raise MealInputError("마감 시각은 현재부터 24시간 안에서 입력해 주세요.")
        return f" {remaining}분 이내 "

    text = re.sub(r"한\s*시간도?\s*안\s*남았[^.?!]*[.?!]\s*(?=총\s*\d+\s*분)", "", text)
    text = HOURS.sub(lambda match: f"{duration_minutes(match)}분 ", text)
    text = re.sub(r"(?:식사에는|(?:밥\s*)?먹(?:을|는))\s*(?=\d+\s*분)", "식사 시간 ", text)
    text = re.sub(r"(\d+\s*분)\s*(?:정도\s*)?앉아\s*먹", r"식사 시간 \1 먹", text)
    text = DINING_BEFORE.sub(r"식사 시간 \1분", text)
    text = DINING_AFTER.sub(r"식사 시간 \1분", text)
    return DEADLINE.sub(deadline_minutes, text)


# 질문에서 이동 및 식사 시간 조건 분리
def parse_time_fields(data):
    if not isinstance(data, dict):
        return data
    parsed = dict(data)
    for key in ("limit_minutes", "dining_minutes"):
        value = parsed.get(key)
        if not isinstance(value, str):
            continue
        text = unicodedata.normalize("NFKC", value).strip()
        hours = HOURS.fullmatch(text)
        if hours:
            parsed[key] = duration_minutes(hours)
        elif re.fullmatch(r"\d{1,4}\s*(?:분)?", text):
            parsed[key] = int(text.removesuffix("분").strip())
        elif clock := re.fullmatch(r"(\d{1,2}):([0-5]\d)", text):
            parsed[key] = int(clock[1]) * 60 + int(clock[2])
        else:
            raise MealInputError("시간은 90분, 1시간 30분 또는 1:30처럼 입력할 수 있습니다.")
    return parsed
