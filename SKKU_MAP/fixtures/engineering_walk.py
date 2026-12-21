from data.engineering_walk import ENGINEERING_REAR_ENTRANCES, ENGINEERING_COURTYARD_ENTRANCE
"""Install the surveyed engineering entrances and 22동 indoor corridor."""

import json
from pathlib import Path

if __package__:
    from .floor_routes import DATASET_KEY
    from data.restaurant_distance import distance
else:
    from floor_routes import DATASET_KEY
    from restaurant_distance import distance


SOURCE = Path(__file__).resolve().parents[1] / "data" / "engineering_walk.json"


def connect_ground_doors(conn):
    """사용자가 확인한 두 문 사이의 지상 보행로. 지도 좌표로 길이를 추정한다."""
    a, b = 98123003, 14001993715
    points = dict((n, (lat, lon)) for n, lat, lon in conn.execute(
        "SELECT id,latitude,longitude FROM nodes WHERE id IN (?,?)", (a,b)))
    if len(points) != 2:
        return
    conn.execute("""UPDATE building_entrances SET floor='1F', evidence=?
                    WHERE id=92025001 AND node_id=?""",
                 ("2026-12-21 사용자 확인. 화장실 왼쪽 문에서 25동과 26동 1층 복도로 바로 연결", b))
    conn.execute("""INSERT INTO edges(start_node,end_node,distance,route_type)
                    SELECT ?,?,?,'샛길' WHERE NOT EXISTS (
                        SELECT 1 FROM edges WHERE (start_node=? AND end_node=?) OR (start_node=? AND end_node=?))""",
                 (a,b,round(distance(points[a],points[b]),3),a,b,b,a))


# 공학관 후문과 보행 연결 데이터 등록
def install(conn):
    # Remove the retired red-line segment when updating an existing map database.
    retired = (14001993715, 920231002, 920231003, 920231004, 920231005, 4658243999)
    conn.executemany("""DELETE FROM edges WHERE (start_node=? AND end_node=?)
        OR (start_node=? AND end_node=?)""",
                     [(a, b, b, a) for a, b in zip(retired, retired[1:])])
    conn.executemany("DELETE FROM nodes WHERE id=?", [(node,) for node in retired[1:-1]])
    conn.execute("DELETE FROM dataset WHERE key='engineering_reported_path'")

    route = json.loads(SOURCE.read_text(encoding="utf-8"))
    buildings = dict(conn.execute("SELECT building_no,id FROM buildings WHERE building_no IN ('22','25')"))
    for identifier, name, latitude, longitude in route["points"]:
        conn.execute("""INSERT INTO nodes (id,name,node_type,latitude,longitude) VALUES (?,?,'walk',?,?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name,latitude=excluded.latitude,longitude=excluded.longitude""",
                     (identifier, name, latitude, longitude))
    positions = {node: (lat, lon) for node, lat, lon in conn.execute("SELECT id,latitude,longitude FROM nodes")}
    for identifier, wing, node, floor, name in route["entrances"]:
        evidence = route["plan_source"] if wing == "22" else f"OpenStreetMap 출입점 {node}, 제2공학관 피난도와 대조"
        conn.execute("""INSERT INTO building_entrances (id,building_id,node_id,floor,name,access_status,evidence)
            VALUES (?,?,?,?,?,'public',?)
            ON CONFLICT(building_id,node_id) DO UPDATE SET floor=excluded.floor,name=excluded.name,
                access_status=excluded.access_status,evidence=excluded.evidence,schedule_key=NULL""",
                     (identifier, buildings[wing], node, floor, name, evidence))
    connect_ground_doors(conn)
    corridor = route["corridor"]
    building = buildings["22"]
    conn.executemany("INSERT OR IGNORE INTO indoor_points VALUES (?,?,'1F')", [(node, building) for node in corridor])
    corridor_edges = list(zip(corridor, corridor[1:]))
    for identifier, (start, end) in enumerate(corridor_edges, start=92022010):
        conn.execute("""INSERT INTO indoor_passages (id,name,start_node,end_node,building_id,end_building_id,
            start_floor,end_floor,passage_type,distance,access_status,evidence,verified_on)
            VALUES (?,'22동 1층 횡단 복도',?,?,?,?,'1F','1F','corridor',?,'open',?,?)
            ON CONFLICT(id) DO UPDATE SET distance=excluded.distance,evidence=excluded.evidence,
                verified_on=excluded.verified_on""",
                     (identifier, start, end, building, building, round(distance(positions[start], positions[end]), 3),
                      route["plan_source"], route["observed_on"]))

    drawing = route["floor_geometry"]
    row = conn.execute("SELECT value FROM dataset WHERE key=?", (DATASET_KEY,)).fetchone()
    geometry = [item for item in (json.loads(row[0]) if row else []) if item["photo"] != drawing["photo"]]
    points = drawing["points"]
    geometry.extend({"nodes": [a, b], "photo": drawing["photo"], "floor": "1F", "points": [p, q]}
                    for (a, b), (p, q) in zip(corridor_edges, zip(points, points[1:])))
    conn.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)", (DATASET_KEY, json.dumps(geometry)))
