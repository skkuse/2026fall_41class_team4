"""Interpret the dated and weekly hours recorded in the public restaurant catalog."""

from dataclasses import dataclass
from datetime import timedelta
import re


DAYS = "월화수목금토일"
CLOCK = r"(?:(익일|다음\s*날)\s*)?(\d{1,2}):([0-5]\d)(?:\s*\(\+1\))?"
SPAN = re.compile(r"(?P<start>" + CLOCK + r")\s*[-–~]\s*(?P<end>" + CLOCK + r")")
ENTRY = re.compile(r"^([월화수목금토일])(?:\((\d{4}-\d\d-\d\d)\))?\s*:\s*(.+)$")
LAST_ORDER = re.compile(r"(?:LO|L\.O\.?|라스트\s*오더|주문\s*마감)\s*[:：]?\s*((?:" + CLOCK + r")(?:\s*,\s*(?:" + CLOCK + r"))*)", re.I)
BREAK = re.compile(r"(?:BT|B\.T\.?|브레이크\s*타임|휴게\s*시간)\s*[:：]?\s*", re.I)
OFF = re.compile(r"^(?:정기\s*)?휴무|^영업\s*안\s*함")


# 하루 기준 시각을 분으로 변환
def clock_minutes(text):
    match = re.fullmatch(CLOCK, text.strip())
    if not match or int(match[2]) > 24 or int(match[2]) == 24 and int(match[3]) != 0:
        return None
    return int(match[2]) * 60 + int(match[3]) + (1440 if match[1] or "(+1)" in text else 0)


# 분 값을 표시용 시각으로 변환
def display_clock(minutes):
    day, clock = divmod(minutes, 1440)
    return ("익일 " if day else "") + f"{clock // 60:02}:{clock % 60:02}"


@dataclass(frozen=True)
class Schedule:
    spans: tuple
    breaks: tuple = ()
    last_orders: tuple = ()

    # 지정 시각이 시간 구간에 속하는지 검사
    def covers(self, minute):
        return (any(start <= minute < end for start, end in self.spans)
                and not any(start <= minute < end for start, end in self.breaks))

    # 브레이크타임과 주문 마감에 따른 상태 판정
    def order_status(self, minute):
        """Return True when a relevant last order is recorded, or None when absent."""
        if not self.covers(minute):
            return False
        start, end = next(span for span in self.spans if span[0] <= minute < span[1])
        for pause, resume in self.breaks:
            if resume <= minute:
                start = max(start, resume)
            elif minute < pause:
                end = min(end, pause)
        stops = [order for order in self.last_orders if start <= order <= end]
        return minute <= max(stops) if stops else None


# 영업 시작과 종료 시각 추출
def parsed_span(match):
    start, end = (clock_minutes(match[key]) for key in ("start", "end"))
    if start is None or end is None or start == end:
        return None
    return start, end if end > start else end + 1440


# 요일별 영업시간 문자열 분석
def parse_schedule(text):
    if OFF.search(text):
        return Schedule(())
    if "정보" in text and not SPAN.search(text) or "미확인" in text:
        return None
    spans, breaks = [], []
    for match in SPAN.finditer(text):
        span = parsed_span(match)
        if span:
            before = text[:match.start()]
            is_break = any(not before[tag.end():].strip() for tag in BREAK.finditer(before))
            (breaks if is_break else spans).append(span)
    if re.search(r"24\s*시간", text) and not spans:
        spans.append((0, 1440))
    if not spans:
        return None
    orders = []
    for match in LAST_ORDER.finditer(text):
        for label in match[1].split(","):
            clock = clock_minutes(label)
            if clock is None:
                continue
            if not any(a <= clock <= b for a, b in spans) and any(a <= clock+1440 <= b for a, b in spans):
                clock += 1440
            if any(a <= clock <= b for a, b in spans):
                orders.append(clock)
    return Schedule(tuple(spans), tuple(breaks), tuple(orders))


# 등록된 영업시간 정보 조회
def registered_hours(text, day):
    target = DAYS[day.weekday()]
    weekly, dated = None, None
    for line in (text or "").splitlines():
        match = ENTRY.fullmatch(line.strip())
        if not match or match[1] != target:
            continue
        if match[2] == day.isoformat():
            dated = match[3]
        elif not match[2]:
            weekly = match[3]
    value = dated if dated is not None else weekly
    return parse_schedule(value) if value else None


# 요청 시각에 적용할 영업 구간 선택
def active_hours(text, now):
    minute = now.hour * 60 + now.minute
    for shift in (0, 1):
        schedule = registered_hours(text, now.date()-timedelta(days=shift))
        check = minute + shift * 1440
        if schedule and schedule.covers(check):
            return schedule, check
    return None
