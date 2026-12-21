"""건물·호실을 먼저 좁히고 시설명과 별칭을 비교한다."""

import re
from backend.search.matching import match_fields, similarity
from backend.search.query import normalize
from backend.search.terms import SUGGESTED_FACILITIES, facility_target
from backend.storage.repository import facility_places


def facility_candidates(db, query, category, command, suggest):
    term, buildings, rooms, building_only = facility_target(db, query.text, query.terms, command.target)
    raw = normalize(query.text)
    candidates = []
    for place in facility_places(db):
        if category and place["category"] != category:
            continue
        building_id = place["id"] if place["kind"] == "building" else place["building_id"]
        if (buildings and building_id not in buildings or building_only and place["kind"] != "building"
                or rooms and normalize(place.get("room") or "") not in rooms):
            continue
        fields, matched = match_fields(place, term)
        name = normalize(place["name"])
        if command.store_term and command.store_term not in name:
            continue
        if suggest:
            suggestion = next((name for name in SUGGESTED_FACILITIES if name in fields), None)
            if not suggestion or place["kind"] != "facility":
                continue
            rank = len(SUGGESTED_FACILITIES) - SUGGESTED_FACILITIES.index(suggestion)
            matched = suggestion
        else:
            rank = facility_score(place, term, name, fields, matched, raw, buildings, building_only)
        closeness = similarity(term, fields, rank)
        if rank or (not rooms and closeness >= 0.68):
            candidates.append((place, rank, closeness, matched))

    # 학과명을 포함한 사무실이 일치하면 '사무실' 자체를 별도 장소로 추천하지 않는다.
    if buildings and any(score and normalize(p["name"]) == term for p, score, _, _ in candidates):
        for suffix in ("학생회실", "행정실", "사무실", "연구실", "세미나실"):
            if raw.count(suffix) == 1 and term != suffix and term.endswith(suffix) and term in raw:
                return [item for item in candidates if not item[1] or normalize(item[0]["name"]) != suffix]
    return candidates


def facility_score(place, term, name, fields, matched, raw, buildings, building_only):
    """건물 지정, 등록 명칭, 소속 사무실, 부분 일치를 구별한다."""
    rank = 2 if term in fields else 1 if matched or not term else 0
    if building_only and buildings:
        rank = 100
    elif place["kind"] == "facility":
        office = re.fullmatch(r"(.+?)(?:사무실|행정실|학생회실)", name)
        if term in fields:
            rank = 90 + len(term)
        elif buildings and term and name == normalize(place["building_name"]) + term:
            rank = 85 + len(term)
        elif office and len(office[1]) >= (2 if buildings else 3) and office[1] in raw and (
            re.search(r"사무실|행정실", name) and re.search(r"사무실|행정실", raw) or
            name.endswith("학생회실") and "학생회" in raw
        ):
            rank = 80 + len(office[1])
        elif len(name) >= 3 and name in raw:
            rank = 40 + len(name)
        elif matched:
            rank = 10 + len(term)
    return rank
