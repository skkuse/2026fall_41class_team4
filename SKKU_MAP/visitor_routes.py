"""Validate walking-route requests and build visitor-facing route responses."""

from dataclasses import asdict
import json
import math
from pathlib import Path

from campus_weather import campus_rain
from data.engineering_walk import ENGINEERING_COURTYARD_ENTRANCE, ENGINEERING_REAR_ENTRANCES
from data.floor_links import DATASET_KEY as INDOOR_SEGMENTS, segment_endpoints
from data.floor_routes import DATASET_KEY as FLOOR_GEOMETRY
from data.indoor_connections import LIBRARY_APPROACH
from data.plan_entrances import APPROXIMATE_NODES, ESTIMATED, ROADVIEWS
from data.restaurant_distance import distance
from routing import outdoor_approach, entrance_state, find_route, outdoor_edges
from visitor_repository import dataset


# 좌표와 캠퍼스 경계 사이의 이격 거리 계산
def boundary_offset(lat, lon, outline):
    """Distance to a closed boundary, or zero if the point is inside."""
    points = [((x - lon) * 111195 * math.cos(math.radians(lat)), (y - lat) * 111195) for x, y in outline]
    inside, nearest = False, math.inf
    for (x, y), (u, v) in zip(points, points[1:] + points[:1]):
        if (y > 0) != (v > 0) and x + (u-x) * (-y)/(v-y) > 0:
            inside = not inside
        length = (u-x)**2 + (v-y)**2
        if length:
            t = min(1, max(0, (-x*(u-x)-y*(v-y))/length))
            nearest = min(nearest, math.hypot(x + t*(u-x), y + t*(v-y)))
    return 0 if inside else nearest


# 경로의 방향과 구간을 보행 안내 문장으로 변환
def walking_steps(edges):
    instructions = []
    heading = None
    for edge in edges:
        if edge["kind"] != "outdoor":
            instructions.append({"kind": edge["kind"], "name": edge["name"], "distance_m": edge["distance"],
                                 "start_floor": edge["start_floor"], "end_floor": edge["end_floor"],
                                 "start_building": edge.get("start_building"), "end_building": edge.get("end_building"),
                                 "enter_via": edge.get("enter_via"),
                                 "coordinates": edge["coordinates"]})
            heading = None
            continue
        (lat, lon), (end_lat, end_lon) = edge["coordinates"]
        angle = math.degrees(math.atan2((end_lon - lon) * math.cos(math.radians(lat)), end_lat - lat))
        turn = (angle - heading + 180) % 360 - 180 if heading is not None else 0
        if heading is None or (abs(turn) >= 50 and edge["distance"] >= 5 and instructions[-1]["distance_m"] >= 8):
            direction = None if heading is None else "right" if turn > 0 else "left"
            instructions.append({"kind": "outdoor", "direction": direction, "distance_m": 0,
                                 "coordinates": [edge["coordinates"][0]]})
        instructions[-1]["distance_m"] += edge["distance"]
        instructions[-1]["coordinates"].append(edge["coordinates"][1])
        if edge["distance"] >= 5 or heading is None:
            heading = angle
    return instructions


# 호실을 가까운 복도에 연결할 임시 지점 구성
def floor_endpoints(network, request, positions, splits, sides=None):
    endpoints = []
    for side, owner in sides or (("origin", request["origin_building_id"]), ("destination", request["id"])):
        floor = request.get(side+"_floor")
        room = request.get(side+"_room")
        if floor is not None:
            floor = str(floor).upper().replace("층", "F")
            if floor.isdigit():
                floor += "F"
            if f"{owner}/{floor}" not in network["centers"]:
                raise ValueError("이 층은 실내 경로를 확인할 수 있는 도면이 없습니다.")
        if room is not None:
            room = str(room).upper()
            entry = network["rooms"].get(room)
            if not entry:
                raise ValueError(f"{room}호의 위치를 도면에서 확인하지 못했습니다.")
            a, b, t, xy, label = entry
            building, level = network["points"][str(a)][:2]
            if building != owner or floor and floor != level:
                raise ValueError("입력한 건물·층과 호실이 일치하지 않습니다.")
            n = a if t == 0 else b if t == 1 else -99000001-len(splits)
            if 0 < t < 1:
                splits[n] = (a,b,t)
                positions[n] = tuple(x+t*(y-x) for x,y in zip(positions[a],positions[b]))
                network["points"][str(n)] = [owner,level,*xy,label]
            name = f"{room}호 인근 복도" if label == room else f"{room}호 ({label} 공통 구역) 인근 복도"
            endpoints.append(dict(node_id=n, floor=level, name=name))
        else:
            endpoints.append(dict(owner=owner, floor=floor))
    for i, endpoint in enumerate(endpoints):
        if "owner" in endpoint:
            if sides and not endpoint["floor"]:
                raise ValueError("실내 경로의 층 또는 호실을 지정해 주세요.")
            floor = endpoint["floor"] or endpoints[1-i]["floor"] or "2F"
            if not endpoint["floor"] and not network.get("edges") and floor=="1F" and request["id"]!=request["origin_building_id"] and {
                    request["id"],request["origin_building_id"]}!={49,30}:
                floor = "2F"
            if not endpoint["floor"] and network.get("edges"):
                other=request["id"] if not i else request["origin_building_id"]
                if endpoint["owner"] in (48,18,19) and other in (20,21,22):
                    floor="3F"
                elif endpoint["owner"] in (20,21,22) and other in (48,18,19):
                    floor="2F"
                elif floor.startswith("B") and f"{endpoint['owner']}/{floor}" not in network["centers"]:
                    floor="1F"
            n = network["centers"].get(f"{endpoint['owner']}/{floor}")
            if n is None:
                raise ValueError("해당 건물의 층별 실내 경로가 없습니다.")
            endpoint.update(node_id=n, floor=floor, name=network["points"][str(n)][4])
    return endpoints


# 도면 경로를 층별 선분으로 분리
def grid_segments(a, b):
    # 한 구간의 도면 좌표열 구성
    def line(point, *coords, **props):
        return dict(grid=point[0], floor=point[1], points=coords, **props)
    if a[1] != b[1]:
        return [line(a,a[2:4],transfer=b[1]), line(b,b[2:4],transfer=a[1])]
    if a[0] == b[0]:
        return [line(a,a[2:4],b[2:4])]
    if {a[0],b[0]} == {49,30}:
        mid = [657.5,397.5]
        return [line(a,a[2:4],mid),line(b,mid,b[2:4])]
    return [line(a,a[2:4]),line(b,b[2:4])]


# OSM footway tunnels 471663301/303, 471994363/366 and door branches.
# A covered approach does not guarantee an indoor or rain-free route.
UNDERPASS_EDGES = (
    (4658243999,4658244000),
    (4658244002,98096121003), (98096121003,4658244003), (98096121003,98121003),
    (4650892239,98096151001), (98096151001,4650892213), (98096151001,14002081069),
    (4661545535,98096161001), (98096161001,4630933561), (98096161001,14002081068),
)


# Sign-space door coordinates and audited corridor projections, not GPS fixes.
# Values: owner, x, y, corridor start/end, interpolation, projected point.
DOOR_LINKS = json.loads(Path(__file__).with_name("data").joinpath("door_links.json").read_text("utf8"))


# Only presentation geometry. The routing graph keeps its original costs.
INDOOR_DISPLAY = {int(n):tuple(point) for n,point in json.loads(
    Path(__file__).with_name("data").joinpath("indoor_display.json").read_text("utf8")).items()}


# 층과 건물에 맞는 출입구를 복도에 연결
def attach_doors(network, available, positions, splits, owners):
    points = network["points"]
    for key, (owner, x, y, a, b, t, xy) in DOOR_LINKS.items():
        door = int(key)
        if owner not in owners or door not in available[owner]:
            continue
        if available[owner][door]["floor"] != "1F" or key in points:
            continue
        if any(points.get(str(n), [])[:2] != [owner,"1F"] for n in (a,b)):
            continue
        label = available[owner][door]["name"]
        points[key] = [owner,"1F",x,y,label]
        landing = a if t == 0 else b
        if 0 < t < 1:
            landing = -99000001-len(splits)
            splits[landing] = (a,b,t)
            points[str(landing)] = [owner,"1F",*xy,label+" 인근 복도"]
            positions[landing] = tuple(u+t*(v-u) for u,v in zip(positions[a],positions[b]))
        cost = max(0.01, math.dist((x,y),xy)*0.08)
        network["edges"].append([door,landing,cost,"corridor",label+" ↔ 복도",
                                 owner,"1F",owner,"1F","open","indoor_opening_hours"])
    network["door_links"] = owners


# GPS에서 도면 연결에 실패하면 호실 조건을 빼고 건물 경로 재시도
def route(db, request, *, when=None):
    # A GPS fix cannot identify an indoor floor. Only resolve the destination.
    if request.get("mode") == "gps" and request.get("through_plan") is True and request.get("kind")=="building":
        try:
            return _route(db, request, when=when)
        except ValueError:
            fallback = {k:v for k,v in request.items() if k not in {"destination_room","destination_floor","through_plan"}}
            result = _route(db, fallback, when=when)
            result["approach_note"] += " 현재 연결 가능한 실내 경로를 확인하지 못해 건물 접근 지점까지만 안내합니다."
            return result
    if request.get("kind") == "facility" and request.get("mode") == "gps" and type(request.get("id")) is int:
        facility = db.execute("SELECT building_id,room,floor FROM facilities WHERE id=? AND node_id IS NULL",
                              (request["id"],)).fetchone()
        if facility and facility[1] and not request.get("destination_entrance_id"):
            try:
                return _route(db, dict(request, kind="building", id=facility[0], destination_room=facility[1],
                                       destination_floor=facility[2], through_plan=True), when=when)
            except ValueError:
                result = _route(db, request, when=when)
                result["approach_note"] += " 현재 연결 가능한 실내 경로를 확인하지 못해 건물 접근 지점까지만 안내합니다."
                return result
    return _route(db, request, when=when)


# 출발·도착 지점 검증 후 탐색 결과를 지도와 도면용으로 조립
def _route(db, request, *, when=None):
    kind, identifier = request.get("kind"), request.get("id")
    if kind not in {"building", "facility"} or type(identifier) is not int:
        raise ValueError("교내 길안내 목적지를 선택해 주세요.")
    data = dataset(db)
    positions = {node: (latitude, longitude) for node, latitude, longitude in db.execute("SELECT id,latitude,longitude FROM nodes")}
    walkable = {node for a, b, _ in outdoor_edges(db) for node in (a, b)}
    origin = {}
    splits = {}
    network = json.loads(data.get("science_floors","{}")) if request.get("indoor_segment") else {}
    plan = None
    departures = []
    indoor = request.get("indoor_segment", False)
    if type(indoor) is not bool or indoor and (request.get("mode") != "named" or kind != "building"
                                              or request.get("origin_entrance_id") is not None
                                              or request.get("destination_entrance_id") is not None):
        raise ValueError("실내 연결 구간은 출발 건물과 도착 건물로 선택해 주세요.")
    mixed = request.get("through_plan", False)
    if type(mixed) is not bool or mixed and (indoor or kind != "building"):
        raise ValueError("도면 연결 요청을 확인해 주세요.")
    target = {kind + "_id": identifier}
    entrance_point = None

    available, closed, _ = entrance_state(db, when)
    # 선택한 출입구가 해당 건물에 속하고 보행망에서 사용 가능한지 확인
    def public_entrance(building, entrance):
        row = db.execute("""SELECT node_id,name,floor FROM building_entrances
            WHERE building_id=? AND id=? AND access_status IN ('public','scheduled')""",
                         (building, entrance)).fetchone() if type(entrance) is int else None
        if not row or row[0] not in walkable or row[0] not in available[building]:
            raise ValueError("이 건물에서 이용할 수 있는 출입구를 선택해 주세요.")
        return row

    if request.get("mode") == "named":
        origin_id = request.get("origin_building_id")
        item = db.execute("SELECT name,node_id,building_no FROM buildings WHERE id=?", (origin_id,)).fetchone() if type(origin_id) is int else None
        if not item or item[1] not in walkable:
            raise ValueError("보행 접근점이 등록된 교내 출발지를 선택해 주세요.")
        start = item[1]
        origin["origin"] = {"kind": "building", "id": origin_id, "name": item[0]}
        entrance = request.get("origin_entrance_id")
        if entrance is None and not indoor and not mixed and not request.get("origin_floor") and item[2] == "25" and kind == "building":
            wing = db.execute("SELECT building_no FROM buildings WHERE id=?", (identifier,)).fetchone()
            if wing and wing[0] in {"21", "22", "23"}:
                selected = (ENGINEERING_COURTYARD_ENTRANCE
                            if request.get("preference") == "rain" and data.get(INDOOR_SEGMENTS)
                            else ENGINEERING_REAR_ENTRANCES["25"])
                if db.execute("SELECT 1 FROM building_entrances WHERE id=? AND access_status='public'", (selected,)).fetchone():
                    entrance = selected
        if entrance is not None:
            start, origin["origin"]["access_point"], _ = public_entrance(origin_id, entrance)
        elif not indoor and not (mixed and (request.get("origin_room") or request.get("origin_floor"))):
            floor = request.get("origin_floor")
            departures = [(n,d["name"]) for n,d in available[origin_id].items()
                          if n in walkable and (not floor or d["floor"] == floor)]
            if floor and not departures:
                raise ValueError("지정한 층에서 이용 가능한 출입구가 없습니다.")
            if not departures:
                start = outdoor_approach(db, origin_id, start, closed)
                origin["origin"]["access_point"] = "건물 주변 보행 접근점"
        if item[2] == "48" and not departures and entrance is None:
            origin["origin"]["access_point"] = LIBRARY_APPROACH
        if indoor:
            explicit = any(k in request for k in ("origin_floor","destination_floor","origin_room","destination_room"))
            if explicit and data.get("indoor_plan_graph"):
                keys = ("origin","destination")
                if any(f"{owner}/1F" not in network["centers"] or
                       str(request.get(side+"_floor","")).startswith("B") or
                       "B" in str(request.get(side+"_room",""))[2:3].upper()
                       for side,owner in zip(keys,(origin_id,identifier))):
                    plan = json.loads(data["indoor_plan_graph"])
                    for field in ("centers","rooms","points"):
                        network[field].update(plan[field])
                    network["edges"]=plan["edges"]
                    positions.update(INDOOR_DISPLAY)
            endpoints = (floor_endpoints(network,request,positions,splits) if explicit and network
                         else segment_endpoints(data, origin_id, identifier))
            if not endpoints:
                raise ValueError("등록된 실내 연결 구간을 확인하지 못했습니다.")
            departure, arrival = endpoints
            start = departure["node_id"]
            origin["origin"]["floor"] = departure["floor"]
            origin["origin"]["access_point"] = departure["name"]
            target = {"target_node": arrival["node_id"]}
            entrance_point = {"kind": "indoor_segment", "name": arrival["name"], "floor": arrival["floor"]}
    else:
        if request.get("mode") != "gps" or request.get("consent") is not True:
            raise ValueError("현재 위치 사용에 동의해야 길안내를 시작할 수 있습니다.")
        lat, lon, accuracy = (request.get(key) for key in ("latitude", "longitude", "accuracy"))
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in (lat, lon, accuracy)) or not (
                -90 <= lat <= 90 and -180 <= lon <= 180 and 0 < accuracy <= 80):
            raise ValueError("위치 정확도가 80m 이내일 때 다시 시도해 주세요.")
        if boundary_offset(lat, lon, json.loads(data["boundary_lonlat"])) > max(15, min(45, accuracy)):
            raise ValueError("교내 길안내는 캠퍼스 안이나 가까운 곳에서 시작할 수 있습니다.")
        offset, start = min(((distance((lat, lon), positions[node]), node) for node in walkable),
                            default=(math.inf, None))
        if start is None or offset > 90:
            raise ValueError("현재 위치에서 가까운 교내 보행로를 찾지 못했습니다.")
        origin["gps"] = {"accuracy": accuracy, "snap_distance_m": round(offset, 1)}
    preference = request.get("preference", "shortest")
    weather = campus_rain() if preference == "auto" else None
    if preference == "auto":
        preference = "rain" if weather == "rain" else "shortest"
    if (entrance := request.get("destination_entrance_id")) is not None:
        if kind != "building":
            raise ValueError("출입구 길안내는 건물을 선택해 주세요.")
        node, name, floor = public_entrance(identifier, entrance)
        target = {"target_node": node}
        entrance_point = {"kind": "entrance", "id": entrance, "name": name, "floor": floor}
    elif not indoor and kind == "building" and request.get("destination_floor"):
        target["entrance_floor"] = request["destination_floor"]
    if mixed:
        sides = [(side, owner) for side, owner in (("origin",request.get("origin_building_id")),("destination",identifier))
                 if request.get(side+"_room") or request.get(side+"_floor")]
        if not sides or any(request.get(side+"_entrance_id") is not None or
                            side=="origin" and request.get("mode")!="named" for side,_ in sides):
            raise ValueError("출입구와 호실 조건을 확인해 주세요.")
        network = json.loads(data["indoor_plan_graph"])
        science = json.loads(data["science_floors"])
        for field in ("points","centers","rooms"):
            network[field].update(science[field])
        positions.update(INDOOR_DISPLAY)
        endpoints = floor_endpoints(network,request,positions,splits,sides)
        for (side,owner),point in zip(sides,endpoints):
            if side=="origin":
                start, departures = point["node_id"], []
                origin["origin"].update(floor=point["floor"],access_point=point["name"])
            else:
                target = {"target_node":point["node_id"]}
                entrance_point = dict(kind="indoor_segment",name=point["name"],floor=point["floor"])
        attach_doors(network,available,positions,splits,{owner for _,owner in sides})
        plan = network
    options = []
    for node, label in departures or [(start, None)]:
        try:
            path = find_route(db, node, preference=preference, indoor_only=indoor, when=when, splits=splits, plan=plan, **target)
        except ValueError:
            continue
        total = path["outdoor_m"] + path["indoor_m"]
        options.append(((path["outdoor_m"] if preference == "rain" else total, total), node, label, path))
    if not options:
        if plan:
            raise ValueError("현재 확인된 복도와 계단만으로는 두 지점을 연결할 수 없습니다. 층별 도면과 현장 안내를 확인해 주세요.")
        raise ValueError("경로를 찾지 못했습니다. 출발 위치와 목적지 접근 정보를 확인해 주세요.")
    _, start, departure, result = min(options, key=lambda option: option[0])
    if departure:
        origin["origin"]["access_point"] = departure
    steps = [{**asdict(step), "coordinates": [positions[step.start], positions[step.end]]}
             for step in result["steps"]]
    doors = {(building, node): name for building, node, name in db.execute(
        "SELECT building_id,node_id,name FROM building_entrances WHERE access_status IN ('public','scheduled')")}
    previous_outdoor = True
    for step in steps:
        if plan and step["kind"]=="stairs" and str(step["start"]) in network["points"]:
            start_label=network["points"][str(step["start"])][4]
            if "계단" in start_label:
                step["name"]=start_label.removesuffix(" 앞")
        if not plan and step["kind"]=="stairs" and str(step["start"]) in network.get("points",{}):
            step["name"]=network["points"][str(step["start"])][4]
        is_outdoor = step["kind"] == "outdoor"
        if previous_outdoor and not is_outdoor:
            step["enter_via"] = doors.get((step["start_building"], step["start"]))
        previous_outdoor = is_outdoor
    registered = {frozenset(segment["nodes"]): segment for segment in json.loads(data.get(FLOOR_GEOMETRY, "[]"))}
    floor_geometry = []
    grid = network.get("points",{})
    for step in result["steps"]:
        if step.kind!="outdoor" and str(step.start) in grid and str(step.end) in grid:
            a,b = grid[str(step.start)],grid[str(step.end)]
            legs = grid_segments(a,b)
            if plan and a[0]!=b[0]:
                for leg in legs:
                    leg["junction"]=f"{step.start}/{step.end}"
                    leg.pop("transfer",None)
            floor_geometry.extend(legs)
            continue
        segment = registered.get(frozenset((step.start, step.end)))
        if segment and step.kind != "outdoor":
            points = segment["points"] if segment["nodes"][0] == step.start else segment["points"][::-1]
            floor_geometry.append({"photo": segment["photo"], "floor": segment["floor"], "points": points})
    if not floor_geometry and grid and str(start) in grid:
        point = grid[str(start)]
        floor_geometry.append(dict(grid=point[0],floor=point[1],points=[point[2:4]]))
    if floor_geometry and grid:
        if floor_geometry[0].get("grid"):
            floor_geometry[0]["departure"] = True
        if floor_geometry[-1].get("grid"):
            floor_geometry[-1]["arrival"] = True
    if plan:
        for leg in floor_geometry:
            leg["diagram"]=True
    access_point = entrance_point or result["destination"]
    if access_point["kind"] == "outdoor_approach" and access_point["name"] == "삼성학술정보관":
        access_point = {**access_point, "name": LIBRARY_APPROACH}
    length = result["outdoor_m"] + result["indoor_m"]
    approach = ""
    if APPROXIMATE_NODES.intersection(result["nodes"]):
        approach = "보행로와 출입구 사이 구간은 추정입니다. 실제 통행과 개방 여부는 현장 안내를 확인하세요."
    if ESTIMATED & set(result["nodes"]):
        approach = "피난도를 기준으로 추정한 출입구 위치와 연결 구간입니다. 현장 표지를 확인하세요."
    if {result["nodes"][0], result["nodes"][-1]}.intersection(ROADVIEWS):
        approach += " 거리뷰에서 확인한 외부 문 앞까지 안내합니다. 연결 층과 출입 가능 여부는 현장 표지를 확인하세요."
    if {14002090608,14008519097}.intersection((result["nodes"][0], result["nodes"][-1])):
        approach += " 과거 촬영 자료 기준이며 기숙사 출입이 제한될 수 있습니다."
    if (access_point["kind"] == "outdoor_approach" or
            (origin.get("origin",{}).get("access_point") == "건물 주변 보행 접근점"
             and origin.get("origin",{}).get("name") not in {"북문","정문","북서문"})):
        approach += " 이용 가능한 출입구가 확인되지 않은 건물은 주변 보행 접근점까지 안내합니다."
    pairs = {frozenset(pair) for pair in zip(result["nodes"],result["nodes"][1:])}
    if any(frozenset(pair) in pairs for pair in UNDERPASS_EDGES):
        approach += " 건물 윤곽과 겹치는 구간에서는 건물 아래 보행 통로를 이용하세요. 실외 거리로 계산합니다."
    if 14008519099 in (result["nodes"][0],result["nodes"][-1]):
        approach += " 지관 전면은 서부로2126번길 쪽 화단 사이 포장로와 연결됩니다. 기숙사 출입은 제한될 수 있습니다."
    if frozenset((98295002,4658644920)) in pairs:
        approach += " 북문 앞 횡단보도와 서부로2126번길 지관 쪽 보도를 이용하세요. 보도 위치는 근사값입니다."
    if frozenset((98295002,98295003)) in pairs:
        approach += " 북문 앞 횡단보도와 화산로163번길 보도를 이용하세요. 지관 진입로에서는 차량에 유의하세요. 보도 위치는 근사값입니다."
    if 3954415735 in result["nodes"]:
        approach += " 지관 동쪽 골목은 울타리 바깥입니다. 서부로2126번길 교차로를 경유하며, 보도가 분리되지 않은 구간은 차량에 유의하세요."
    approach = approach.strip()
    response = {"diagram_only":False, "map_estimated":bool(plan), "approach_note": approach, "node_ids": result["nodes"], "edges": steps, "distance": length, "minutes": math.ceil(length/75),
            "start_point": positions[start], "end_point": positions[result["nodes"][-1]],
            "outdoor_distance_m": result["outdoor_m"], "indoor_distance_m": result["indoor_m"],
            "guidance": walking_steps(steps), "floor_geometry": floor_geometry,
            "indoor_steps": [step for step in steps if step["kind"] != "outdoor"], "access_point": access_point,
            **origin, **({"route_scope": "indoor_segment"} if indoor else {}),
            "preference": preference, "weather": weather}
    if plan:
        # Show the schematic on the map without presenting its weights as metres.
        response.update(distance=None,indoor_distance_m=None,minutes=None)
        for leg in steps:
            if leg["kind"]!="outdoor":
                leg["distance"]=None
        for item in response["guidance"]:
            if item["kind"]!="outdoor":
                item["distance_m"]=None
        response["approach_note"] = ("지도 점선은 도면을 맞춘 실내 예상 경로입니다. 층별 이동은 실내 경로 도면에서 확인하세요. "+approach).strip()
    if mixed:
        response.update(through_plan=True,route_scope="through_plan")
        response["transitions"] = []
        for leg in floor_geometry:
            if not leg.get("grid"):
                continue
            if leg.get("departure") and origin.get("origin",{}).get("floor"):
                leg["start_label"] = origin["origin"].get("access_point")
            if leg.get("arrival") and access_point["kind"]=="indoor_segment":
                leg["end_label"] = access_point.get("name")
            leg["through_plan"] = True
        for left,right in zip(steps,steps[1:]):
            leaving = right["kind"]=="outdoor"
            if leaving == (left["kind"]=="outdoor"):
                continue
            owner = left["end_building"] if leaving else right["start_building"]
            name = doors.get((owner,left["end"]))
            if name:
                response["transitions"].append(name+(" 나가기" if leaving else " 들어가기"))
                for leg in floor_geometry:
                    if leg.get("grid")==owner and leg["floor"]=="1F":
                        leg["door_label"] = response["transitions"][-1]
        response["approach_note"] += " 호실은 인근 복도까지 안내하며 거리에는 실외 구간만 포함합니다."
    return response
