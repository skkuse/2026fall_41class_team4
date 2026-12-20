"""Register verified indoor segments whose outdoor approaches are tracked separately."""

import json
from pathlib import Path

if __package__:
    from .floor_routes import DATASET_KEY as FLOOR_GEOMETRY
    from .restaurant_distance import distance
else:
    from floor_routes import DATASET_KEY as FLOOR_GEOMETRY
    from restaurant_distance import distance


SOURCE = Path(__file__).with_name("floor_links.json")
DATASET_KEY = "indoor_segment_endpoints"
INDUSTRY_SECOND_FLOOR_ENTRANCE = 95085001


# 실외 출입구 등록
def install_outdoor_entrances(conn, entrances, building_ids):
    for identifier, wing, node, floor, name, evidence in entrances:
        if not conn.execute("SELECT 1 FROM edges WHERE start_node=? OR end_node=?", (node, node)).fetchone():
            raise ValueError(f"Entrance {identifier} has no outdoor approach")
        conn.execute("""INSERT INTO building_entrances (id,building_id,node_id,floor,name,access_status,evidence)
            VALUES (?,?,?,?,?,'public',?)
            ON CONFLICT(building_id,node_id) DO UPDATE SET id=excluded.id,floor=excluded.floor,name=excluded.name,
                access_status=excluded.access_status,evidence=excluded.evidence,schedule_key=NULL""",
                     (identifier, building_ids[wing], node, floor, name, evidence))


# 층별 연결 구간 등록
def install(conn):
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    building_ids = dict(conn.execute("SELECT building_no,id FROM buildings"))
    install_outdoor_entrances(conn, data.get("outdoor_entrances", []), building_ids)
    networks = []
    drawings = []
    retired_drawings = set()
    for network in data["networks"]:
        points = {node: (building_ids[wing], floor, label, lat, lon)
                  for node, wing, floor, label, lat, lon in network["points"]}
        for node, (building, floor, name, lat, lon) in points.items():
            conn.execute("""INSERT INTO nodes (id,name,node_type,latitude,longitude) VALUES (?,?,'walk',?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name,latitude=excluded.latitude,longitude=excluded.longitude""",
                         (node, name, lat, lon))
            conn.execute("INSERT OR IGNORE INTO indoor_points VALUES (?,?,?)", (node, building, floor))
        for node, wing, floor in network.get("anchors", []):
            existing = conn.execute("SELECT name,latitude,longitude FROM nodes WHERE id=?", (node,)).fetchone()
            if not existing:
                raise ValueError(f"Unknown existing indoor anchor {node}")
            building = building_ids[wing]
            conn.execute("INSERT OR IGNORE INTO indoor_points VALUES (?,?,?)", (node, building, floor))
            points[node] = (building, floor, *existing)
        for identifier, name, start, end, kind, *measured in network["links"]:
            a, b = points[start], points[end]
            length = measured[0] if measured else round(distance(a[3:], b[3:]), 3)
            conn.execute("""INSERT INTO indoor_passages (id,name,start_node,end_node,building_id,end_building_id,
                start_floor,end_floor,passage_type,distance,access_status,evidence,verified_on,schedule_key)
                VALUES (?,?,?,?,?,?,?,?,?,?,'open',?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name,start_node=excluded.start_node,end_node=excluded.end_node,
                    building_id=excluded.building_id,end_building_id=excluded.end_building_id,
                    start_floor=excluded.start_floor,end_floor=excluded.end_floor,passage_type=excluded.passage_type,
                    distance=excluded.distance,evidence=excluded.evidence,verified_on=excluded.verified_on,
                    schedule_key=excluded.schedule_key""",
                         (identifier, name, start, end, a[0], b[0], a[1], b[1], kind,
                          length, network["evidence"], network.get("verified_on", data["surveyed_on"]), network.get("schedule_key")))
        for identifier, node, outside in network.get("entrances", []):
            campus_point = conn.execute("SELECT latitude,longitude FROM nodes WHERE id=?", (outside,)).fetchone()
            if not campus_point:
                raise ValueError(f"Unknown outdoor approach {outside}")
            building, floor, name, lat, lon = points[node]
            schedule = network.get("schedule_key")
            status = "scheduled" if schedule else "public"
            conn.execute("""INSERT INTO building_entrances (id,building_id,node_id,floor,name,access_status,schedule_key,evidence)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(building_id,node_id) DO UPDATE SET floor=excluded.floor,name=excluded.name,
                    access_status=excluded.access_status,schedule_key=excluded.schedule_key,evidence=excluded.evidence""",
                         (identifier, building, node, floor, name, status, schedule, network["evidence"]))
            length = round(distance((lat, lon), campus_point), 3)
            if not conn.execute("""SELECT 1 FROM edges WHERE (start_node=? AND end_node=?)
                    OR (start_node=? AND end_node=?)""", (node, outside, outside, node)).fetchone():
                conn.execute("INSERT INTO edges (start_node,end_node,distance,route_type) VALUES (?,?,?,'일반길')",
                             (outside, node, length))
        groups = network.get("endpoint_groups", [network["endpoints"]] if network.get("endpoints") else [])
        for group in groups:
            networks.append({points[node][0]: {"node_id": node, "floor": points[node][1], "name": points[node][2]}
                             for node in group})
        drawings.extend(network.get("drawings", []))
        retired_drawings.update(map(frozenset, network.get("retired_drawings", [])))
    conn.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)", (DATASET_KEY, json.dumps(networks, ensure_ascii=False)))
    registered = conn.execute("SELECT value FROM dataset WHERE key=?", (FLOOR_GEOMETRY,)).fetchone()
    pairs = retired_drawings | {frozenset(drawing["nodes"]) for drawing in drawings}
    geometry = [entry for entry in (json.loads(registered[0]) if registered else [])
                if frozenset(entry["nodes"]) not in pairs]
    conn.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)", (FLOOR_GEOMETRY, json.dumps(geometry + drawings)))

    if __package__:
        from . import science_paths, plan_paths
    else:
        import science_paths, plan_paths
    science_paths.install(conn, building_ids)
    plan_paths.install(conn, building_ids)


# 구간 양끝에 해당하는 건물과 층 확인
def segment_endpoints(data, origin, destination):
    if origin != destination:
        start, end = str(origin), str(destination)
        for network in json.loads(data.get(DATASET_KEY, "[]")):
            if start in network and end in network:
                return network[start], network[end]
    return None
