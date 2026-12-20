"""Match supplied road addresses against the local OSM extract and report distance."""

from collections import defaultdict
import csv
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote
import xml.etree.ElementTree as ET


# 두 위경도 사이의 구면 거리 계산
def distance(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2)**2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2)**2
    return 6371000 * 2 * asin(sqrt(min(1, h)))


# 도로명 주소 비교 키 생성
def road_key(address):
    if not re.match(r"^경기(?:도)?\s+수원시\s+장안구\s+", address):
        return None
    m = re.search(r"(\S+(?:로|길))\s+(\d+(?:-\d+)?)(?=\s|$|[,.(])", address)
    return m.groups() if m else None


# OSM 데이터에서 주소 정보 수집
def osm_addresses(path):
    root = ET.parse(path).getroot()
    points = {n.get("id"): (float(n.get("lat")), float(n.get("lon"))) for n in root.findall("node")}
    indexed = defaultdict(list)
    for item in root:
        if item.tag not in {"node", "way"}:
            continue
        tags = {t.get("k"): t.get("v") for t in item.findall("tag")}
        street, number = tags.get("addr:street"), tags.get("addr:housenumber")
        if not street or not number or tags.get("addr:city") not in {"수원시", "수원"} or tags.get("addr:district") not in {"장안구", "장안"}:
            continue
        if item.tag == "node":
            point = points[item.get("id")]
        else:
            refs = [r.get("ref") for r in item.findall("nd")]
            if len(refs) < 4 or refs[0] != refs[-1] or any(r not in points for r in refs):
                continue
            vertices = [points[r] for r in refs[:-1]]
            point = tuple(sum(axis) / len(vertices) for axis in zip(*vertices))
        indexed[street.strip(), number.strip()].append(
            (point, f"https://www.openstreetmap.org/{item.tag}/{item.get('id')}"))
    return indexed


# 주소가 일치하는 식당의 위치 반영
def apply_address_matches(conn, path):
    indexed = osm_addresses(path)
    for key, address in conn.execute("""SELECT id,address FROM restaurants
            WHERE NOT EXISTS (SELECT 1 FROM restaurant_locations l WHERE l.restaurant_id=restaurants.id)"""):
        normalized = road_key(address)
        if normalized is None or normalized == ("서부로", "2066"):
            continue
        matches = indexed.get(normalized, [])
        if not matches or any(distance(matches[0][0], point) > 25 for point, _ in matches[1:]):
            continue
        point, source = matches[0]
        conn.execute("INSERT INTO restaurant_locations VALUES (?,?,?,?,?,?)",
                     (key, *point, "osm_road_address", source, "2026-11-19"))
    apply_verified_addresses(conn, Path(__file__).with_name("restaurant_address_matches.csv"))
    apply_verified_addresses(conn, Path(__file__).with_name("restaurant_address_followups.csv"))


# 검증한 주소 정보로 위치 갱신
def apply_verified_addresses(conn, evidence):
    if not evidence.is_file():
        return
    with evidence.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            conn.execute("""INSERT OR IGNORE INTO restaurant_locations
                SELECT id, ?, ?, ?, ?, ? FROM restaurants WHERE source_id=? AND address=?""",
                (float(row["latitude"]), float(row["longitude"]), row["method"], row["source_url"],
                 row["observed_at"], row["source_id"], row["address"]))


# 주소 비교 결과 파일 작성
def write_report(db, output):
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True) as conn, output.open(
            "w", encoding="utf-8-sig", newline="") as file:
        center = conn.execute("SELECT latitude,longitude FROM buildings WHERE building_no='48'").fetchone()
        records = conn.execute("""SELECT r.source_id,r.name,r.address,l.latitude,l.longitude,l.match_method,
                                  l.source_url FROM restaurants r LEFT JOIN restaurant_locations l
                                  ON l.restaurant_id=r.id ORDER BY r.id""")
        writer = csv.writer(file)
        writer.writerow(["식당 ID", "식당", "원본 주소", "정규화한 도로명주소", "위도", "경도",
                         "건물 표식에서 직선거리(m)", "1km 판정", "좌표 연결 방식", "출처", "주소 검색"])
        for code, name, address, lat, lon, method, source in records:
            key = road_key(address)
            road = "경기도 수원시 장안구 " + " ".join(key) if key else address
            meters = distance(center, (lat, lon)) if lat is not None else None
            verdict = "미확인" if meters is None else "이내" if meters <= 1000 else "초과"
            writer.writerow((code, name, address, road, lat, lon, round(meters, 1) if meters is not None else None,
                             verdict, method, source, "https://map.naver.com/p/search/" + quote(road, safe="")))


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    write_report(root/"skku_map.sqlite3", root/"restaurant_distances.csv")
