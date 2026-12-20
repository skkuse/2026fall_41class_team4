"""Restaurant and menu criteria for requests that name a cuisine or meal type."""

from dataclasses import dataclass
import re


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
