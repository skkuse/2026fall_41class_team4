"""Validate walking-route requests and build visitor-facing route responses."""

from dataclasses import asdict
import json
import math

from campus_weather import campus_rain
from data.floor_routes import DATASET_KEY as FLOOR_GEOMETRY
from data.restaurant_distance import distance
from routing import find_route, outdoor_edges
from visitor_repository import dataset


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


def route(db, request):
    kind, identifier = request.get("kind"), request.get("id")
    if kind not in {"building", "facility"} or type(identifier) is not int:
        raise ValueError("교내 길안내 목적지를 선택해 주세요.")
    data = dataset(db)
    positions = {node: (latitude, longitude) for node, latitude, longitude in db.execute("SELECT id,latitude,longitude FROM nodes")}
    walkable = {node for a, b, _ in outdoor_edges(db) for node in (a, b)}
    origin = {}
    if request.get("mode") == "named":
        origin_id = request.get("origin_building_id")
        item = db.execute("SELECT name,node_id FROM buildings WHERE id=?", (origin_id,)).fetchone() if type(origin_id) is int else None
        if not item or item[1] not in walkable:
            raise ValueError("보행 접근점이 등록된 교내 출발지를 선택해 주세요.")
        start = item[1]
        origin["origin"] = {"kind": "building", "id": origin_id, "name": item[0]}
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
    try:
        result = find_route(db, start, preference=preference, **{kind + "_id": identifier})
    except ValueError as error:
        raise ValueError("경로를 찾지 못했습니다. 출발 위치와 목적지 접근 정보를 확인해 주세요.") from error
    steps = [{**asdict(step), "coordinates": [positions[step.start], positions[step.end]]}
             for step in result["steps"]]
    doors = {(building, node): name for building, node, name in db.execute(
        "SELECT building_id,node_id,name FROM building_entrances WHERE access_status IN ('public','scheduled')")}
    previous_outdoor = True
    for step in steps:
        is_outdoor = step["kind"] == "outdoor"
        if previous_outdoor and not is_outdoor:
            step["enter_via"] = doors.get((step["start_building"], step["start"]))
        previous_outdoor = is_outdoor
    registered = {frozenset(segment["nodes"]): segment for segment in json.loads(data.get(FLOOR_GEOMETRY, "[]"))}
    floor_geometry = []
    for step in result["steps"]:
        segment = registered.get(frozenset((step.start, step.end)))
        if segment and step.kind != "outdoor":
            points = segment["points"] if segment["nodes"][0] == step.start else segment["points"][::-1]
            floor_geometry.append({"photo": segment["photo"], "floor": segment["floor"], "points": points})
    length = result["outdoor_m"] + result["indoor_m"]
    return {"node_ids": result["nodes"], "edges": steps, "distance": length, "minutes": math.ceil(length/75),
            "start_point": positions[start], "end_point": positions[result["nodes"][-1]],
            "outdoor_distance_m": result["outdoor_m"], "indoor_distance_m": result["indoor_m"],
            "guidance": walking_steps(steps), "floor_geometry": floor_geometry,
            "indoor_steps": [step for step in steps if step["kind"] != "outdoor"], "access_point": result["destination"],
            **origin, "preference": preference, "weather": weather}
