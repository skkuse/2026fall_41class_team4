"""Install surveyed plan lines attached to the existing scheduled walking network."""

import json
from math import cos, radians
from pathlib import Path


SOURCE = Path(__file__).with_name("verified_floor_routes.json")
DATASET_KEY = "verified_floor_geometry"
SCHEDULE = "indoor_opening_hours"
FLOOR = "1F"


# 기존 보행망에 도면상 경로 선분 연결
def install(conn):
    geometry = []
    for plan in json.loads(SOURCE.read_text(encoding="utf-8")):
        points = {int(key): values for key, values in plan["points"].items()}
        first, second = plan["anchors"]
        anchor_xy = [complex(points[node][1], -points[node][2] * .75) for node in (first, second)]
        anchors = [conn.execute("SELECT latitude,longitude FROM nodes WHERE id=?", (node,)).fetchone()
                   for node in (first, second)]
        if not all(anchors):
            raise ValueError("Floor route missing surveyed walking-network anchors")
        lat, lon = anchors[0]
        longitude_scale = 111195 * cos(radians(lat))
        delta = complex((anchors[1][1] - lon) * longitude_scale, (anchors[1][0] - lat) * 111195)
        transform = delta / (anchor_xy[1] - anchor_xy[0])
        positions = {node: (complex(x, -y * .75) - anchor_xy[0]) * transform
                     for node, (_, x, y, *_) in points.items()}
        photo = plan["photo"]
        for node, (building, _, _, *room) in points.items():
            if node in plan["anchors"]:
                continue
            value = positions[node]
            name = f"{room[0]}호 앞" if room else "1층 복도 분기점"
            conn.execute("INSERT OR IGNORE INTO nodes VALUES (?,?,'walk',?,?)",
                         (node, name, lat + value.imag / 111195, lon + value.real / longitude_scale))
            conn.execute("INSERT OR IGNORE INTO indoor_points VALUES (?,?,?)", (node, building, FLOOR))
            if room:
                changed = conn.execute("""UPDATE facilities SET node_id=? WHERE building_id=? AND floor=?
                    AND room=? AND (node_id IS NULL OR node_id=?)""", (node, building, FLOOR, room[0], node))
                if not changed.rowcount:
                    raise ValueError(f"No matching facility for floor route {building}/{FLOOR}/{room[0]}")
        for index, (a, b) in enumerate(plan["paths"], start=1):
            length = round(abs(positions[b] - positions[a]), 2)
            key = min(a,b) * 100 - index
            conn.execute("""INSERT OR IGNORE INTO indoor_passages VALUES
                (?,?,?,?,?,?,?,?,'corridor',?,'open',?,'2026-12-04',?)""",
                (key, "1층 실내 복도", a, b, points[a][0], points[b][0], FLOOR, FLOOR,
                 length, f"피난계획도 {photo} · 학교 출입문 이용 안내 · OSM 보행망", SCHEDULE))
        pairs = plan["paths"] + [plan["anchors"]]
        geometry.extend({"nodes": [a, b], "photo": photo, "floor": FLOOR,
                         "points": [points[a][1:3], points[b][1:3]]} for a, b in pairs)
    conn.execute("INSERT OR REPLACE INTO dataset VALUES (?,?)", (DATASET_KEY, json.dumps(geometry)))
