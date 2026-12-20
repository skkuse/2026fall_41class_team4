"""Student council offers, kept separate from registered menu prices."""
import re


# 등록된 제휴 내용 조회
def offers(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='restaurant_partners'").fetchone():
        return {}
    return {row["restaurant_id"]: dict(row) for row in db.execute("SELECT * FROM restaurant_partners")}


# 검색 비교용 표기 통일
def compact(text):
    return re.sub(r"[^가-힣a-z0-9]", "", text.lower()).replace("성균관대", "성대")


# 제휴 질문 여부 판별
def partner_question(text):
    return re.search(r"제휴|스꾸패스|skkupass|할인|혜택|총학(?:생회)?(?:업체|식당|카페)|음료(?:수)?.{0,5}(?:무료|서비스|제공)", compact(text))


# 선택 조건에 맞는 제휴점 추출
def matching_partners(places, text, category):
    raw = compact(text)

    if re.search("츄플러스|르[븨비]밀크", raw):
        return []

    # 업체의 검색 대상 명칭 구성
    def names(p):
        return {compact(p["name"]), compact(p["partner"]["label"]),
                compact(p["name"].split()[0]) if len(p["name"].split()[0]) >= 3 else ""}

    # 질문에 언급된 업체 판별
    def mentioned(name):
        if name == "합":
            return re.search(r"(?<![가-힣])합(?=\s|에서|은|도|의|제휴|할인|혜택|$)", text)
        return name and name in raw

    found = [p for p in places if p.get("partner") and (not category or p["category"] == category)]
    named = [p for p in found if any(mentioned(n) for n in names(p))]
    if not named and re.search(r"^[가-힣a-zA-Z0-9]+(?:에서|의)\s*(?:받을.*)?(?:제휴|혜택|할인)", text.strip()) and not re.search("총학|성대|학교|근처|주변|율전|행궁|팔달|카페|식당|주점|술집|매장|가게|학생|업체", raw):
        return []
    if "더리터24" in raw:
        return []
    if not named and any(len(compact(p["name"].split()[0])) >= 3 and compact(p["name"].split()[0]) in raw
                         for p in places if not p.get("partner")):
        return []
    if named:
        found = named
    elif "카페" in raw or "커피숍" in raw:
        found = [p for p in found if "카페" in p["category"] or "커피" in p["category"]]
    elif re.search("술집|주점|포차", raw):
        found = [p for p in found if re.search("주점|이자카야", p["category"]) or p["partner"]["label"] in ("합","정든닭발")]
    elif re.search("디저트|케이크", raw):
        found = [p for p in found if re.search("디저트|케이크|베이커리", p["category"])]
    if re.search("행궁|팔달구",raw):
        found = [p for p in found if "팔달구" in p["address"]]
    elif re.search("근처|주변|율전동",raw):
        found = [p for p in found if "장안구" in p["address"]]
    rate = re.search(r"(\d+)\s*(?:%|퍼센트|프로)", text)
    if rate:
        found = [p for p in found if re.search(r"(?<!\d)"+rate[1]+"%", p["partner"]["benefit"])]
    elif not named and "할인" in raw:
        found = [p for p in found if re.search("할인|→",p["partner"]["benefit"])]
    if not named and "음료" in raw and re.search("제공|서비스|무료|주는",raw):
        found = [p for p in found if re.search("음료[^\n]*(제공|서비스)|이벤트.*음료수",p["partner"]["benefit"])]
    return sorted(found, key=lambda p:p["name"])


# 제휴 혜택과 유의사항을 문장으로 구성
def offer_lines(place):
    offer = place["partner"]
    return " · ".join(filter(None, (offer["benefit"], offer["conditions"], offer["warning"])))

# 개별 업체의 상세 정보 요청 판별
def detail_request(db, text):
    """Resolve a single named partner before treating its name as a dish."""
    question = compact(text)
    match = re.fullmatch(
        r"(.+?)(?:에서|의|은|는)?((?:점심|런치|월요일)(?:에도|에|도|은)?"
        r"(?:영업|운영|문열|열|하|먹을수있|가능)?(?:시간|여부|하나요|하니|하나|하|니|나|지|어|해|해요)?"
        r"|영업시간|운영시간|몇시까지|몇시에열|몇시에닫|메뉴(?:판사진|판|와가격|가격)?|가격표?)"
        r"(?:이|은|는|을|를)?(?:알려줘|알려주세요|보여줘|뭐야|어떻게돼|해|어요|어|요)?", question)
    if not match:
        return None
    target, topic = match.groups()
    candidates = set()
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='restaurant_partners'").fetchone():
        return None
    for rid, name, label in db.execute("""SELECT r.id, r.name, p.label FROM restaurants r
                                          JOIN restaurant_partners p ON p.restaurant_id=r.id"""):
        aliases = {compact(name), compact(label)}
        for alias in list(aliases):
            aliases.add(re.sub(r"(?:수원행궁점|수원성대점|성대점|행궁|수원본점)$", "", alias))
        if target in aliases:
            candidates.add(rid)
    if len(candidates) == 1:
        return candidates.pop(), "menu" if re.search("메뉴|가격", topic) else "hours"
    return None
