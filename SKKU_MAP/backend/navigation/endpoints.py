"""일반 검색과 AI 검색에서 출발지와 도착지를 구분하는 표현."""
import re

SEPARATOR = re.compile(r"에서|부터|→|↔|->|~")


def route_text(text, proposed=None):
    """명시된 방향이 우선이다. 자유 문장에서는 원문에 있는 AI 후보만 사용한다."""
    if SEPARATOR.search(text):
        return SEPARATOR.sub("에서", text, count=1)
    # 출발지와 목적지를 문장으로 따로 지정해도 순서를 보존한다.
    compact = re.sub(r"\s+", "", text)
    labeled = re.search(r"출발지?(?:는|은|:)(.+?)(?:이고|,|\.)(?:목적지|도착지)(?:는|은|:)(.+)", compact)
    if labeled:
        return f"{labeled[1]}에서{labeled[2]}까지길안내"
    reverse = re.search(r"^(.+?)(?:으로|로)가고싶.+?출발지?(?:는|은|:)(.+)", compact)
    if reverse:
        return f"{reverse[2]}에서{reverse[1]}까지길안내"
    if proposed:
        start, end = proposed["origin"], proposed["destination"]
        raw = re.sub(r"\s+", "", text).casefold()
        if all(re.sub(r"\s+", "", part).casefold() in raw for part in (start, end)):
            return f"{start}에서 {end}까지"
    return text
