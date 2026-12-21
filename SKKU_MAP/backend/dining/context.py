"""Recognize complete meals separately from restaurant add-ons and drinks."""

import re
from dataclasses import dataclass


MEAL_QUESTION = re.compile(r"밥(?:을|좀)?먹|밥(?:이)?되는|밥될만|밥(?:메뉴|집|류|으로)|쌀밥|밥위주|"
                           r"한끼|끼니|식사(?:메뉴|추천|할|를하고|하고싶|까지|합쳐|할곳)|"
                           r"든든한(?:메뉴|음식|식당|곳)|(?:아침|점심|저녁)(?:을|은|뭐|으로)?(?:먹|메뉴|추천|식사|골라)|"
                           r"먹고(?:학교로)?돌아(?:올|오는)|먹는시간.{0,8}돌아|식사.{0,14}복귀")
RICE_QUESTION = re.compile(r"밥(?:이)?되는|쌀밥|밥위주|밥메뉴|밥류|밥으로|밥한끼|(?:밥|밥을|밥좀)먹")
RICE_MEAL = re.compile(r"덮밥|볶음밥|비빔밥|국밥|백반|정식|도시락|돌솥밥|솥밥|커리|카레|포케|규동|계란밥")
MAIN_MEAL = re.compile(r"찌개|김치찜|닭갈비|제육|설렁탕|곰탕|갈비탕|삼계탕|해장국|육개장|갈비찜|수제비|칼국수|국수|국밥|"
                       r"냉면|우동|짜장면|짬뽕|라멘|라면|비빔면|쫄면|돈가스|돈카츠|초밥|샤브|파스타|쌀국수|마라탕|"
                       r"순두부|된장국|추어탕|육회비빔|보쌈정식|닭곰탕|쌀비빔|장국밥|리조또")
LIGHT_MEAL = re.compile(r"김밥|샌드위치|버거|죽|샐러드|토스트|브리또|부리또|랩샌드")
EXTRAS = re.compile(r"^(?:공기밥|공깃밥|흰밥|밥추가|햇반|사리|토핑|음료|라면사리|공기추가)"
                    r"|(?:사리|공기밥|소스|토핑|국물|고기|면|샷)추가$|^(?:콜라|사이다|아메리카노|커피|쿠키|케이크|빙수)")
DIET_LABEL = re.compile(r"글루텐프리|할랄|코셔")


# 질문에서 선호하는 식사 유형 추출
def preference(text, target):
    if target != "meal" and not MEAL_QUESTION.search(text):
        return ""
    return "rice" if RICE_QUESTION.search(text) else "meal"


# 선호 조건에 따른 메뉴 우선순위 계산
def priority(name, mode):
    if EXTRAS.search(name):
        return 0
    if RICE_MEAL.search(name):
        return 4 if mode == "rice" else 3
    if mode == "rice":
        return 0
    if MAIN_MEAL.search(name):
        return 3
    if LIGHT_MEAL.search(name):
        return 2
    return 0


@dataclass(frozen=True)
class FoodProfile:
    key: str
    label: str
    requests: str
    categories: str
    menus: str
    meal_only: bool = True


PROFILES = (
    FoodProfile("cafe", "카페", r"카페|커피집|커피전문점|커피마실곳", r"카페|커피",
                r"아메리카노|라떼|카푸치노|에스프레소|커피|에이드|밀크티|차", False),
    FoodProfile("western", "양식", r"양식(?:집|당|음식)?|이탈리안|이탈리아음식|파스타집",
                r"양식|이탈리아|파스타|피자", r"파스타|리조또|리소토|스테이크|피자|쿠스쿠스|타진|오짜|알리오올리오"),
    FoodProfile("light", "샐러드·포케", r"다이어트(?:식|음식|메뉴|식당)?|가벼운한끼|샐러드집|포케집",
                r"샐러드|샌드위치|다이어트", r"샐러드|포케"),
    FoodProfile("brunch", "브런치", r"브런치(?:카페|집|메뉴)?", r"카페|양식|샌드위치",
                r"브런치|샌드위치|샐러드|토스트|베이글"),
    FoodProfile("japanese", "일식", r"일식(?:집|당|음식)?|일본음식", r"일식|일본식|초밥|돈가스",
                r"초밥|타코야끼|라멘|돈카츠|돈가스|덮밥|카레|우동|카츠"),
    FoodProfile("korean", "한식", r"한식(?:집|당|음식)?", r"한식|국밥|감자탕|백반|해장국|찌개|곰탕",
                r"정식|백반|국밥|탕|찌개|제육|비빔밥|볶음밥|덮밥|국수"),
    FoodProfile("chinese", "중식", r"중식(?:집|당|음식)?|중국음식", r"중식|마라탕",
                r"짜장|자장|짬뽕|마라탕|볶음밥|탕수육|깐풍기|마파두부"),
    FoodProfile("snack", "분식", r"분식(?:집|메뉴)?", r"분식|김밥|만두",
                r"떡볶이|김밥|라면|라볶이|수제비|쫄면|만두|순대"),
)
PREFIX = r"(?:(?:성균관대|학교|캠퍼스|자과캠)(?:근처|주변|앞|안|밖)(?:에서|의)?|교내(?:에서)?|교외(?:에서)?|근처|주변)?"
RECOMMEND = r"(?:추천|골라)(?:해줘|해주세요|해줄래|줘|주세요|줄래)?[?!.]*"
BUDGET = r"(?:\d+(?:만|천)?(?:\d+천)?원(?:이하|미만|까지))?"
EXTRA_MENU = re.compile(r"추가|토핑\s*변경|지정.+주문\s*시")
CAFE_DESSERT = re.compile(r"케이크|케익|타르트|쿠키|푸딩|빙수|아이스크림")


# 질문의 메뉴 표현을 등록된 음식 유형과 대조
def requested_profile(text):
    return next((profile for profile in PROFILES
                 if re.fullmatch(PREFIX + BUDGET + "(?:" + profile.requests + r")(?:을|를)?(?:좀)?"
                                 + BUDGET + RECOMMEND, text)), None)
