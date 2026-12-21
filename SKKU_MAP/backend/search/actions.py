"""검색 명령을 실행한다. 같은 모양의 Matches를 돌려주면 답변 형식을 공유할 수 있다."""

from dataclasses import replace

from backend.search.campus import tour
from backend.search.candidates import find_candidates
from backend.search.models import Matches
from backend.search.terms import OUTSIDE_ANSWER


def tour_stops(db, ctx, command):
    places = tour(db)["places"]
    message = "캠퍼스 투어 순서입니다. " + " → ".join(place["name"] for place in places)
    return Matches(replace(ctx.query, kind="facility"), places, "exact", message)


def help_text(db, ctx, command):
    message = ("시설이나 호실을 검색하고 장소 상세에서 층을 선택하세요. 도면 크게 보기로 전체 도면을 열 수 있습니다. "
               "교내 도보 경로를 보려면 목적지를 선택한 뒤 현재 위치 사용에 동의해 주세요. "
               "캠퍼스 투어 탭에서는 추천 방문 순서를 볼 수 있습니다.")
    return Matches(ctx.query, [], message=message)


def missing_guide(db, ctx, command):
    message = "등록한 학교 공식 안내에서 이 절차를 확인하지 못했습니다. 학생증, 증명서, 유실물 안내를 찾아볼 수 있습니다."
    return Matches(ctx.query, [], message=message)


def outside_campus(db, ctx, command):
    return Matches(ctx.query, [], message=OUTSIDE_ANSWER)


ACTIONS = {
    "facility": find_candidates,
    "restaurant": find_candidates,
    "tour": tour_stops,
    "help": help_text,
    "guide": missing_guide,
    "out_of_scope": outside_campus,
}
