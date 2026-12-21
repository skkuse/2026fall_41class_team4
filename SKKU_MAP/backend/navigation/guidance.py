import re
from data.engineering_walk import ENGINEERING_REAR_ENTRANCES
from data.floor_links import INDUSTRY_SECOND_FLOOR_ENTRANCE, segment_endpoints
from data.indoor_connections import (
    ACCESSIBLE_RESTROOM_BUILDINGS, ACCESSIBLE_RESTROOM_SOURCE, BRIDGE_SOURCES,
    ENGINEERING_ENTRANCE_SOURCE, ENGINEERING_FIRST, ENGINEERING_SECOND,
    LIBRARY_ENTRANCE_GUIDE, LIBRARY_ENTRANCE_SOURCES, SCIENCE_BUILDINGS, engineering_bridge,
    passage_guide,
)
from data.plan_entrances import ROADVIEWS
from dataclasses import asdict, replace
from backend.search.query import SearchQuery, normalize
from backend.search.ranking import building_label
from backend.storage.repository import building_places, dataset
from backend.navigation.routes import route
from backend.navigation.endpoints import route_text


# 공학관 후문이 속한 동 구분
def engineering_rear_wing(text):
    if re.search(r"(?:제?2공(?:학관)?|25[·∙ㆍ]26동)(?:의)?(?:1층)?(?:후문|뒷문)",text):
        return "25"
    match = re.search(r"(23|25)동(?:의)?(?:1층)?(?:동쪽)?(?:후문|뒷문)", text)
    return match[1] if match else None


# 산학협력센터 2층 출입구 요청 판별
def industry_second_floor(text):
    return re.search(r"(?:산학협력센터|산학|85동)(?:의)?2층", text)

# 지관 전면 출입구 표현 판별
def jigwan_front(text):
    """Limit front-door synonyms to Ji-gwan so campus gate names stay intact."""
    return re.sub(r"((?:지관|95동)(?:의)?(?:1층)?)(?:남서쪽|전면|앞쪽|앞문|정문|주출입구|정면)(?:출입구|입구|출입문)?",
                  r"\1전면출입구", text)


# 요청한 출입구 방향 추출
def door_direction(fragment, number):
    if number=="27":
        fragment = re.sub(r"우상단|오른쪽위|북쪽|북측", "북동쪽", fragment)
    side = re.search(r"(전면|북동쪽|남서쪽|남동쪽|북서쪽|남쪽|북쪽|중앙|서쪽|동쪽)(?:출입구|입구|문|출입문)",fragment)
    return side[1] if side else None


# 방향에 맞는 출입구 후보 선정
def directional_doors(db, building, side, first_only=False):
    return [r[0] for r in db.execute("""SELECT id,name,node_id FROM building_entrances WHERE building_id=? AND (floor='1F' OR floor IS NULL)
        AND access_status IN ('public','scheduled')""",(building,)) if side in r[1].split() and (not first_only or r[2] not in ROADVIEWS)]


def route_summary(preview):
    return "\n".join(filter(None, [preview["title"], preview.get("connection")]))


# 이름으로 지정한 두 장소 사이의 도보 경로 구성
def named_walking_result(db, text, proposed=None):
    raw = jigwan_front(normalize(route_text(text)))
    campus_question = re.sub(r"^(?:성균관대학교|성균관대)?(?:자연과학캠퍼스|자과캠)", "", raw)
    match = re.match(r"^(.+?)에서(.+)", campus_question)
    if (not match and not proposed) or re.search(r"휠체어|계단|엘리베이터|셔틀|식당|먹고", raw):
        return None

    rain = re.search(r"우천|비(?:가)?오|비(?:를|가)?안맞", raw)
    explicit = rain or industry_second_floor(raw) or re.search(r"도보|경로|길안내|길찾기|빠른길|가는길|걸어서|어떻게가|통로|구름다리|실내|이어|연결|후문|뒷문|출입구|출입문|이동", raw)
    buildings = building_places(db)

    # 입력한 명칭과 출발·도착 장소 비교
    def matches(fragment, allow_suffix=False, require_in_question=False):
        scored = []
        for place in buildings:
            bare_name = re.sub(r"\d{2}동$", "", place["name"])
            names = [place["name"], bare_name, *place["aliases"]]
            if place["building_no"] == "98":
                names.extend(("신관 A동","신관 B동"))
            if re.fullmatch(r"제[12]과학관", bare_name):
                names.append(bare_name.removeprefix("제"))
            if place["building_no"]:
                names.append(place["building_no"] + "동")
            length = max((len(key) for name in names if len(key := normalize(name)) > 1
                          and (fragment.startswith(key) if allow_suffix else fragment == key)
                          and (not require_in_question or key in raw)), default=0)
            if length and place["node_id"] is not None:
                scored.append((length, place))
        longest = max((length for length, _ in scored), default=0)
        return [place for length, place in scored if length == longest]

    origins, destinations = [], []
    if proposed:
        origins = matches(normalize(proposed["origin"]), require_in_question=True)
        destinations = matches(normalize(proposed["destination"]), require_in_question=True)
    from_model = bool(origins and destinations)
    if not from_model and match:
        start, end = match.groups()
        origins, destinations = matches(start, explicit), matches(end, explicit)
        if not explicit and not destinations:
            destination = re.sub(r"(?:까지|으로|로)?안내(?:해줘|해주세요|해줄래)?$|(?:까지|으로|로)$", "", end)
            if destination != end:
                destinations = matches(destination)

    if not origins or not destinations:
        return None
    if match:
        for fragment, places in zip(match.groups(), (origins, destinations)):
            if wing := engineering_rear_wing(fragment):
                places[:] = [p for p in buildings if p["building_no"] == wing]
    preference = "rain" if rain or "실내" in raw or from_model and proposed["preference"] == "rain" else "shortest"
    answer = {"text":"등록된 교내 보행로의 도보 경로입니다.",
              "references":[{"kind":"building", "id":place["id"]} for place in destinations],
              "named_route":{"origins":[p["id"] for p in origins], "destinations":[p["id"] for p in destinations],
                             "preference":preference}}
    unavailable = None
    request_fields = {}

    for label, places, fragment in zip(("origin", "destination"), (origins, destinations), match.groups() if match else ("", "")):
        if len(places) == 1:
            if re.search(r"(?<!지하)(?<!\d)1층(?:출입구|출입문|입구|[가-힣]{2}출입구)",fragment):
                request_fields[label + "_floor"] = "1F"
            side = door_direction(fragment, places[0]["building_no"])
            dorm = re.search(r"신관([ab])동", fragment, re.I)
            if places[0]["building_no"] == "98" and dorm:
                wing = dorm[1].upper() + "동"
                selected = directional_doors(db, places[0]["id"], wing, label + "_floor" in request_fields)
                if side:
                    selected = list(set(selected) & set(directional_doors(db, places[0]["id"], side)))
                if len(selected) != 1:
                    unavailable = f"신관 {wing}에서 요청한 출입구를 확인하지 못했습니다."
                else:
                    request_fields[label + "_entrance_id"] = selected[0]
            elif side:
                selected = directional_doors(db, places[0]["id"], side, label + "_floor" in request_fields)
                if len(selected) == 1:
                    request_fields[label + "_entrance_id"] = selected[0]
                elif not industry_second_floor(fragment):
                    unavailable = f"{places[0]['name']}의 {side} 출입구 위치를 특정할 수 없습니다."
        wing = engineering_rear_wing(fragment)
        if wing and len(places) == 1 and wing == places[0]["building_no"]:
            request_fields[label + "_entrance_id"] = ENGINEERING_REAR_ENTRANCES[wing]
        elif len(places) == 1 and places[0]["building_no"] == "85" and industry_second_floor(fragment):
            request_fields[label + "_entrance_id"] = INDUSTRY_SECOND_FLOOR_ENTRANCE

    if unavailable:
        return {"query":asdict(SearchQuery("facility",text.strip(),"",None)),
                "analysis":{"source":"campus-route","fallback_reason":None},
                "match_type":"empty","places":[],"relaxed_conditions":[],"message":"",
                "answer":{"text":unavailable,"references":[]}}

    answer["named_route"].update(request_fields)
    answer["named_route"]["floor_options"] = {k:v for k,v in request_fields.items() if k.endswith("_floor")}
    if len(origins) == len(destinations) == 1:
        try:
            answer["named_route"]["preview"] = route(db, {"mode":"named", "origin_building_id":origins[0]["id"],
                "kind":"building", "id":destinations[0]["id"], "preference":preference, **request_fields})
        except ValueError:
            answer["text"] = ("지정한 출입구의 보행 경로를 찾지 못했습니다. 위치를 확인해 주세요."
                              if request_fields else "출발지와 목적지는 찾았지만 등록된 보행로에서 이어지는 구간을 확인하지 못했습니다.")
        preview = answer["named_route"].get("preview", {})
        if preview.get("approach_note"):
            answer["text"] += " " + preview["approach_note"]
    else:
        answer["text"] = ("출발 동과 도착 동을 선택하면 실내·실외 구간을 확인할 수 있습니다. "
                          "비를 전혀 맞지 않는 동선은 확인되지 않았습니다." if preference == "rain"
                          else "출발 동과 도착 동을 선택하면 교내 도보 경로를 계산합니다.")

    if bridge := engineering_bridge({p["building_no"] for p in origins}, {p["building_no"] for p in destinations}):
        toward_first = bridge.startswith("25")
        if toward_first:
            preferred = {"21": 0, "22": 1, "23": 2}
            destinations.sort(key=lambda place: preferred[place["building_no"]])
        else:
            preferred = {"21": 0, "22": 1, "23": 2}
            origins.sort(key=lambda place: preferred[place["building_no"]])
        note = "선택한 동을 기준으로 등록된 교내 보행로와 이용 가능한 22동 1층 복도를 비교해 경로를 안내합니다."
        if preference == "rain":
            note += (f" 구름다리 연결 층은 {bridge}입니다. 출입문 위치는 지도에서 근사치로 표시합니다. "
                     "구름다리 양끝 층에서 출발하는 실내 구간도 따로 볼 수 있습니다.")
            direction = ("25", "23") if toward_first else ("23", "25")
            pair = [next((p for p in candidates if p["building_no"] == wing), None)
                    for candidates, wing in zip((origins, destinations), direction)]
            if all(pair) and (option := indoor_segment_route(db, *pair)):
                answer["indoor_route"] = option
        answer.update(text=note, route_note=note,
                      sources=[{"title": title, "url": url} for title, url in BRIDGE_SOURCES])
        answer["named_route"].update(origins=[p["id"] for p in origins], destinations=[p["id"] for p in destinations])

    if preview := answer["named_route"].get("preview"):
        answer["text"] = route_summary(preview)
    return {"query":asdict(SearchQuery("facility",text.strip(),"",None)),
            "analysis":{"source":"campus-route","fallback_reason":None,
                        "route_intent_source":"openai" if from_model else "rules"},
            "match_type":"exact","places":destinations,"relaxed_conditions":[],"message":"","answer":answer}


# 출입구와 이동 편의시설 안내 구성
def campus_access_result(db, query, analysis):
    raw = jigwan_front(normalize(query.text))
    sources = ()
    places = []
    entrance_point = None
    if "에서" not in raw and industry_second_floor(raw) and re.search(r"출입구|입구|어디로들어|어느문", raw):
        entrance = db.execute("""SELECT n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.id=?""", (INDUSTRY_SECOND_FLOOR_ENTRANCE,)).fetchone()
        if not entrance:
            return None
        places = [place for place in building_places(db) if place["building_no"] == "85"]
        entrance_point = list(entrance)
        message = "산학협력센터 85동 2층 북동쪽 출입구입니다. 건물 북쪽 보행로에서 연결됩니다. 개방 시간은 현장에서 확인해 주세요."
        sources = (("출입구와 연결 보행로 지도", "https://www.openstreetmap.org/node/14002081080"),)
    elif "에서" not in raw and (wing := engineering_rear_wing(raw)):
        entrance = db.execute("""SELECT e.name,n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.id=?""", (ENGINEERING_REAR_ENTRANCES[wing],)).fetchone()
        if not entrance:
            return None
        places = [place for place in building_places(db) if place["building_no"] == wing]
        entrance_point = [entrance[1], entrance[2]]
        if wing == "23":
            message = "23동 동쪽 출입구는 1층 23130호 옆 계단에서 도면 오른쪽 아래에 있는 문입니다."
        else:
            message = "제2공학관 후문은 1층 도면 하단 화장실 왼쪽에 있습니다. 계단 없이 25동과 26동으로 이어집니다."
    elif re.search(r"(?:장애인|휠체어|접근가능한)화장실|화장실.{0,8}휠체어", raw):
        buildings = building_places(db)
        names = [(place, re.sub(r"\d{2}동$", "", normalize(place["name"]))) for place in buildings]
        specified = [place for place, name in names if len(name) >= 2 and name in raw
                     or place["building_no"] and place["building_no"] + "동" in raw]
        allowed = set(ACCESSIBLE_RESTROOM_BUILDINGS)
        places = sorted((place for place in (specified or buildings) if place["building_no"] in allowed),
                        key=lambda place: ACCESSIBLE_RESTROOM_BUILDINGS.index(place["building_no"]))
        if places:
            example = ", ".join(building_label(place) for place in places[:5])
            message = f"학교 안내에 장애인 화장실이 등록된 건물은 {example}" + (" 등입니다." if len(places) > 5 else "입니다.")
            message += " 학교 목록은 건물 단위이며 층과 호실은 현장 표지에서 확인해 주세요."
        else:
            message = "지정한 건물의 장애인 화장실은 학교 편의시설 목록에서 확인되지 않습니다. 공식 안내에서 인근 등록 건물을 확인하세요."
        sources = (ACCESSIBLE_RESTROOM_SOURCE,)
    elif "에서" not in raw and (door_query := re.match(
            r"^(.+?)(?:의)?(1층)?(전면|북동쪽|남서쪽|남동쪽|북서쪽|남쪽|북쪽|중앙|서쪽|동쪽|우상단|오른쪽위)?(?:출입구|입구|출입문)",raw)):
        key = door_query[1]
        if not any(door_query.groups()[1:]) and not re.fullmatch(
                r"(?:대강당|수성관|약학관|의학관|전자현미경동|(?:제1공학관)?23동|제2종합연구동|(?:기숙사)?(?:인관|예관|지관|신관(?:[ab]동)?))", key, re.I):
            return None
        dorm = re.fullmatch(r"(?:기숙사)?신관([ab])동", key, re.I)
        if dorm:
            key = "기숙사신관"
        places = [p for p in building_places(db) if key in
                  {normalize(n) for n in [p["name"],*p["aliases"],(p["building_no"] or "")+"동"]}]
        if len(places) != 1:
            return None
        owner = places[0]["id"]
        doors = db.execute("""SELECT e.node_id,e.name,n.latitude,n.longitude FROM building_entrances e
            JOIN nodes n ON n.id=e.node_id WHERE e.building_id=? AND (floor='1F' OR floor IS NULL)
            AND access_status IN ('public','scheduled')""",(owner,)).fetchall()
        if dorm:
            doors = [d for d in doors if dorm[1].upper()+"동" in d[1].split()]
        if door_query[2]:
            doors = [d for d in doors if d[0] not in ROADVIEWS]
        elif not door_query[3] and not any(d[0] in ROADVIEWS for d in doors):
            return None
        if door_query[3]:
            side = door_direction(raw, places[0]["building_no"])
            doors = [d for d in doors if side in d[1].split()]
        if not doors:
            return None
        exterior = any(d[0] in ROADVIEWS for d in doors)
        message = ("출입구는 " if exterior else "1층 출입구는 ") + ", ".join(d[1] for d in doors)
        message += "입니다. 길안내는 개방 시간과 관계없이 계산합니다. 실제 개방 여부는 현장에서 확인하세요."
        if exterior:
            message += " 거리뷰에서 외부 문만 확인한 곳은 연결 층이 미확인입니다."
        if len(doors)==1:
            entrance_point = list(doors[0][2:])
    elif ("에서" not in raw or "어디로들어" in raw or "어디서들어" in raw) and "26동" in raw and re.search(r"출입구|입구|어디로들어|어디서들어|어느문", raw):
        places = [place for place in building_places(db) if place["building_no"] == "26"]
        message = ("학교 자료와 피난도에서 제2공학관 26동 1층 현관과 서쪽 출구를 확인할 수 있습니다. "
                   "길안내는 중정 쪽 출입구로 연결됩니다. "
                   "정확한 문 위치와 현재 개방 여부는 현장 표지에서 확인해 주세요.")
        sources = (ENGINEERING_ENTRANCE_SOURCE,)
    elif re.fullmatch(r"(?:현재|지금)?(?:우천시?|비오면|비올때)(?:도보)?(?:경로|길)(?:안내|찾기)?(?:가)?(?:가능해|가능한가요|돼|되나요|할수있어|지원해)?", raw):
        message = ("우천 경로 안내를 이용할 수 있습니다. 출발 건물과 도착 건물을 알려주면 등록 보행망에서 실외 거리가 짧은 경로를 계산합니다. "
                   "실내 통로는 개방 시간에 관계없이 계산합니다.")
    else:
        return None

    return {"query": asdict(replace(query, kind="facility")), "analysis": {**analysis, "source": "campus-access-guide"},
            "places": places, "match_type": "exact", "relaxed_conditions": [], "message": "",
            "answer": {"text": message, "show_pins": bool(places), **({"pin_point": entrance_point} if entrance_point else {}),
                       "sources": [{"title": title, "url": url} for title, url in sources],
                       "references": [{"kind": "building", "id": place["id"]} for place in places]}}


# 호실과 연결층을 분석해 실내 전용 또는 혼합 경로 요청
def indoor_level_result(db, query, analysis, proposed=None):
    raw = re.sub(r"\s+", "", query.text.upper())
    if re.search(r"출입구|출입문|1층입구|실외|야외|밖으로|휠체어|계단없이|무단차|승강기|엘리베이터",raw):
        return
    path = route_text(query.text, proposed)
    sides = re.sub(r"\s+", "", path.upper()).split("에서", 1)
    if len(sides)!=2 or not re.search(r"\d층|\dF|\d{4}|B\d",raw):
        return

    names = {"1과학관":"31","2과학관":"32","기초학문관":"51","생명공학관":"61",
             "학생회관":"03","학관":"03","복지회관":"04","복지관":"04","학술정보관":"48",
             "디도":"48","화학관":"33","반도체관":"40","산학":"85","CNS":"37","씨엔에스":"37","E센터":"36","이센터":"36",
             "1공학관":"21","2공학관":"25"}
    supported=set(names.values()) | {"22","23","26","27","62"}
    places_by_no = {p["building_no"] or p["name"]:p for p in building_places(db)}

    for gate in ("북서문","북문","정문","후문"):
        if gate in places_by_no:
            names[gate]=gate
    for code,building in places_by_no.items():
        if code and code not in supported and len(building["name"])>1:
            names.setdefault(building["name"].upper().replace(" ",""),code)

    wings, options, choices = [], {}, {}
    same_wing = False
    for side, part in zip(("origin","destination"),sides):
        room = re.search(r"(?<!\d)(\d{2}(?:B\d{2,3}|\d{3,4})(?:[A-Z]\d?)?)(?!\d)",part)
        level = re.search(r"(?<![0-9])(?:(지하|B)(\d)(?:층|F)?|(\d{1,2})(?:층|F))",part)
        number = re.search(r"(?<!\d)(\d{1,2})동",part)
        rear = engineering_rear_wing(normalize(part))
        if rear:
            wings.append(rear)
            options[side+"_entrance_id"] = ENGINEERING_REAR_ENTRANCES[rear]
            continue
        wing = number[1].zfill(2) if number else room[1][:2] if room else next(
            (w for name,w in names.items() if name in part and (name!="학관" or part.startswith("학관"))), None)
        if wing is None and wings and re.fullmatch(r"(?:지하|B)?\d(?:층|F)?(?:까지|으로|로|가는법|길안내|이동|실내|경로|해줘|해주세요)*",part):
            wing = wings[0]
            same_wing = True
        if not wing and not room and not number and re.search(r"(?<!\d)[12]공(?!학)", part):
            wing = "21" if "1공" in part else "25"
        if not wing or wing not in places_by_no:
            return
        # 호실이나 동 번호를 명시하지 않았으면 기존 선택 상자를 사용한다.
        if not number and not room and re.search("[12]공", part) and wing in ("21", "25"):
            group = ENGINEERING_FIRST if wing == "21" else ENGINEERING_SECOND
            choices[side] = sorted(group)
        wings.append(wing)
        if level:
            options[side+"_floor"] = "B"+level[2] if level[1] else level[3]+"F"
        if room:
            options[side+"_room"] = room[1]

    mixed = wings[0]!=wings[1] and not any(set(wings)<=group for group in (
            SCIENCE_BUILDINGS,{"36","37"},{"21","22","23","25","26","27"},{"33","40"}))
    # 공학관 사이의 일반 검색은 구름다리와 지상 출입구를 함께 비교한다.
    if (set(wings) <= ENGINEERING_FIRST | ENGINEERING_SECOND and wings[0] != wings[1]
            and not choices and any(key.endswith(("_room", "_floor")) for key in options)
            and not re.search(r"실내|구름다리|우천|비(?:가|를)?(?:오|안맞)", raw)):
        mixed = True
    if any(k.endswith("_entrance_id") for k in options):
        if not any(k.endswith(("_room","_floor")) for k in options):
            return
        mixed = True
    if not options:
        return
    origins = choices.get("origin", wings[:1])
    destinations = choices.get("destination", wings[1:])
    places = [places_by_no[n] for n in dict.fromkeys(origins + destinations)]
    start, end = places[0]["id"], places[-1]["id"]
    request = dict(mode="named",origin_building_id=start,kind="building",id=end,
                   preference="rain",indoor_segment=True,**options)
    answer = {"references":[{"kind":"building","id":p["id"]} for p in places],"show_pins":True}
    result = dict(query=asdict(replace(query,kind="facility")),match_type="exact",places=places,
                  analysis={**analysis,"source":"campus-indoor-guide"},relaxed_conditions=[],message="",answer=answer)
    if mixed:
        if any(w in {"36","37"} and (options.get(side+"_floor") in {"B2","B1","7F","8F"} or
                re.match(r"3[67](?:B|0?[78])",options.get(side+"_room","")))
               for side,w in zip(("origin","destination"),wings)):
            answer["text"]="E센터·CNS센터는 지하층 및 7·8층에서 1층까지 이어지는 계단 동선을 확인하지 못했습니다. 건물 출입구를 목적지로 선택하고 층간 이동은 현장 안내를 확인해 주세요."
            return result
        if any(w not in supported and any(key.startswith(side+"_") for key in options)
               for side,w in zip(("origin","destination"),wings)):
            answer["text"]="지정한 층이나 호실의 실내 이동 경로를 확인할 수 없습니다."
            return result
        request.update(indoor_segment=False, through_plan=True,
                       preference="rain" if re.search("우천|비안|비를|실내|비맞",raw) else (proposed or {}).get("preference", "shortest"))
    elif wings[0] not in supported:
        answer["text"]=places[0]["name"]+"은 실내 복도와 계단 위치가 확인되지 않아 층별 경로를 안내할 수 없습니다. 건물 위치와 현장 안내판을 확인해 주세요."
        return result

    if choices:
        answer.update(text="공학관의 동을 선택하면 지정한 층을 기준으로 경로를 계산합니다.",
                      show_pins=False, named_route={
                          "origins": [places_by_no[n]["id"] for n in origins],
                          "destinations": [places_by_no[n]["id"] for n in destinations],
                          "same_wing": same_wing, "choose_wing": True,
                          "preference": request["preference"], "indoor_segment": not mixed,
                          "floor_options": dict(options, through_plan=True) if mixed else options})
        return result

    try:
        preview = route(db,request)
    except ValueError as exc:
        answer["text"] = str(exc)
        if set(wings) <= {"36", "37"} and "연결할 수 없" in str(exc):
            answer["text"] = "해당 층 사이의 연결 경로는 확인되지 않았습니다."
        return result

    answer.update(text=route_summary(preview), show_pins=False, named_route={
        "origins": [start], "destinations": [end], "preference": request["preference"],
        "floor_options": dict(options, through_plan=True) if mixed else options, "preview": preview})
    if not mixed:
        answer["named_route"]["indoor_segment"] = True
    return result


# 실내 통로 구간을 따라 경로 구성
def indoor_segment_route(db, origin, destination):
    start, end = origin["id"], destination["id"]
    if not segment_endpoints(dataset(db), start, end):
        return None
    request = {"mode": "named", "origin_building_id": start, "kind": "building",
               "id": end, "preference": "rain", "indoor_segment": True}

    try:
        preview = route(db, request)
    except ValueError:
        return None
    return {"origins": [start], "destinations": [end], "preference": "rain",
            "indoor_segment": True, "preview": preview}


# 실내 연결 통로와 이용 층 안내
def indoor_guide_result(db, query, analysis, proposed):
    raw = normalize(query.text)
    sources = ()
    level = None
    if re.search(r"휠체어|계단없이|무단차|승강기|엘리베이터", raw):
        return None

    if "에서" in raw and (engineering_rear_wing(raw) or re.search(r"출입구|출입문|1층입구",raw)):
        return None
    if re.search(r"(?:디도|삼성학술정보관|48동)(?:의|에있는|의어느층에)?(?:지하1층|1층)?(?:출입구|입구|게이트|정문|후문)", raw):
        numbers, message, sources = ("48",), LIBRARY_ENTRANCE_GUIDE, LIBRARY_ENTRANCE_SOURCES
    else:
        indoor_request = re.search(r"실내|통로|이어|연결|구름다리|우천|비(?:가)?오|비(?:를|가)?안맞|비(?:를)?피해|비(?:를)?맞지않", raw)
        explicit_wings = set(re.findall(r"(?<!\d)(\d{2})동", raw))
        same_engineering = (len(explicit_wings) == 2 and
                            (explicit_wings <= ENGINEERING_FIRST or explicit_wings <= ENGINEERING_SECOND) and
                            re.search(r"에서|↔|사이", raw) and not re.search(r"실외|야외|밖으로|지상도로", raw))
        if not indoor_request and not same_engineering and not ("23" in explicit_wings and explicit_wings & {"25", "26", "27"}):
            return None
        endpoints = []
        model_origin = normalize(proposed["origin"]) if proposed else ""
        for place in building_places(db):
            number = place["building_no"]
            if not number:
                continue
            bare_name = re.sub(r"\d{2}동$", "", place["name"])
            names = [number + "동"]
            if re.fullmatch(r"제[12]과학관", bare_name):
                names.extend((bare_name, bare_name.removeprefix("제")))
            elif number == "51" or number == "61" and not explicit_wings & {"61", "62"}:
                names.append(bare_name)
            starts = [raw.index(key) for name in names if (key := normalize(name)) and key in raw]
            if starts:
                endpoints.append((model_origin not in map(normalize, names), min(starts), number))
        ordered = [number for _, _, number in sorted(endpoints)]
        if not ordered and "구름다리" in raw:
            toward_second = re.search(r"(?:제)?1공(?:학관)?에서.*(?:제)?2공(?:학관)?", raw)
            ordered = ["23", "25"] if toward_second else ["25", "23"]
        bridge_request = len(ordered) == 2 and "23" in ordered and bool(set(ordered) & {"25", "26", "27"})
        if not indoor_request and not bridge_request and not same_engineering:
            return None
        if not indoor_request and "에서" in raw and bridge_request:
            return None
        # A building name shared by multiple wings needs a concrete wing number.
        if len(ordered)==2 and set(ordered)<=SCIENCE_BUILDINGS:
            requested = set(re.findall(r"(?:지하)?[0-9]+층", raw))
            if len(requested)>1:
                return None
            if requested:
                token = requested.pop()
                level = -1 if token.startswith("지하") else int(token[:-1])
        if len(ordered) != 2 or not (guide := passage_guide(*ordered, level=level)):
            return None
        numbers, message, sources = guide

    places_by_number = {place["building_no"]: place for place in building_places(db)}
    places = [places_by_number[number] for number in numbers if number in places_by_number]
    answer = {"text": message, "show_pins": True,
              "sources": [{"title": title, "url": url} for title, url in sources],
              "references": [{"kind": "building", "id": place["id"]} for place in places]}
    if level in (1,2,3) and len(numbers)>=2 and set(numbers)<=SCIENCE_BUILDINGS:
        pair = f"{numbers[0]}동 {level}층에서 {numbers[-1]}동 {level}층"
        guided = indoor_level_result(db,replace(query,text=pair),analysis)
        if guided:
            guided["query"] = asdict(replace(query,kind="facility"))
            return guided

    if level is not None and level != (1 if set(numbers)=={"61","62"} else 3):
        # Do not pair floor-specific text with a preview of a different floor.
        answer["route_note"] = "건물 상세에서 해당 층의 연결도를 확인하세요."
    elif len(places) >= 2 and (segment := indoor_segment_route(db, places[0], places[-1])):
        answer.update(named_route=segment, show_pins=False,
                      route_note="표시된 층의 실내 구간입니다. 해당 층까지 이동하는 경로는 건물 출입구 안내를 확인하세요.")
    elif len(places) == 2 and set(numbers) <= SCIENCE_BUILDINGS:
        answer["text"] += " 현재 실내 경로를 계산할 수 없습니다. 연결된 층과 현장 표지를 확인하세요."
        answer["route_note"] = "건물 상세에서 해당 층의 연결도를 확인하세요."

    return {"query": asdict(replace(query, kind="facility")), "match_type": "exact", "places": places,
            "analysis": {**analysis, "source": "campus-indoor-guide"}, "relaxed_conditions": [], "message": "",
            "answer": answer}
