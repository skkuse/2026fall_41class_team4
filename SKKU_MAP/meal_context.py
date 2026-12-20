"""Recognize complete meals separately from restaurant add-ons and drinks."""

import re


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
