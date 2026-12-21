"""시설과 식당의 공통 문자열 비교."""

import re
from difflib import SequenceMatcher
from backend.search.query import normalize


def match_fields(place, term):
    """장소명, 별칭, 호실, 메뉴 중 검색어와 일치한 등록 문구를 찾는다."""
    keys = [place["name"], place["category"], place.get("room"), place.get("building_no"), place.get("address"),
            *place.get("aliases", []), *place.get("keywords", []), *(m["name"] for m in place.get("menus", []))]
    fields = {normalize(key): key for key in keys if key}
    if place["kind"] == "facility":
        specific_name = re.sub(r"^제[12]공학관(?:\d+동)?\s*", "", place["name"])
        fields.update({normalize(part): part for part in re.split(r"[()/]", specific_name) if part.strip()})
    matched = fields.get(term) or next((label for key, label in fields.items() if term and term in key), None)
    return fields, matched


def similarity(term, fields, rank):
    if rank or len(term) < 3:
        return 0
    return max((SequenceMatcher(None, term, key).ratio()
                for key in fields if key.startswith(term[0])), default=0)
