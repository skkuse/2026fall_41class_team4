"""Read-only SQLite access and public map/place records."""

from collections import defaultdict
import json
from backend.paths import DATA
import sqlite3

from data.partner_search import offers
from data.building_introductions import building_introductions


DATABASE = DATA / "skku_map.sqlite3"


# SQLite를 읽기 전용으로 열기
def open_database(path=DATABASE):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


# 조회 행을 딕셔너리 목록으로 변환
def records(db, sql, params=()):
    return [dict(row) for row in db.execute(sql, params)]


# 지정한 데이터 묶음 조회
def dataset(db):
    return dict(db.execute("SELECT key,value FROM dataset"))


# 지도에 표시할 캠퍼스 데이터 구성
def campus_map(db):
    data = dataset(db)
    return {
        "nodes": records(db, "SELECT * FROM nodes ORDER BY id"),
        "edges": records(db, "SELECT * FROM edges ORDER BY id"),
        "buildings": records(db, "SELECT * FROM buildings ORDER BY id"),
        "dataset": {key: json.loads(data[key]) for key in ("boundary_lonlat", "footprints", "origins")},
    }


# 식당과 메뉴 및 제휴 정보 결합
def restaurant_places(db, identifier=None):
    filter_sql, args = (" WHERE r.id=?", (identifier,)) if identifier is not None else ("", ())
    places = records(db, """SELECT r.*, l.latitude,l.longitude,l.match_method,l.source_url AS location_source,
        m.naver_url, CASE WHEN m.naver_url IS NOT NULL THEN '원본 식당 자료' END AS naver_link_source,
        s.source_url, s.verified_at
        FROM restaurants r LEFT JOIN restaurant_locations l ON l.restaurant_id=r.id
        LEFT JOIN restaurant_map_links m ON m.restaurant_id=r.id
        LEFT JOIN restaurant_sources s ON s.restaurant_id=r.id""" + filter_sql + " ORDER BY r.id", args)
    partners = offers(db)
    menus = defaultdict(list)
    where = " WHERE restaurant_id=?" if identifier is not None else ""
    for row in records(db, "SELECT restaurant_id,name,price,price_status FROM menu_items" + where + " ORDER BY id", args):
        menus[row.pop("restaurant_id")].append(row)
    for place in places:
        if place["id"] in partners:
            place["partner"] = partners[place["id"]]
        place.update(kind="restaurant", menus=menus[place["id"]])
    return places


# 건물과 소개 정보 구성
def building_places(db):
    aliases = defaultdict(list)
    for key, alias in db.execute("SELECT building_id,alias FROM aliases"):
        aliases[key].append(alias)
    buildings = records(db, "SELECT * FROM buildings ORDER BY id")
    introductions = building_introductions()
    for building in buildings:
        building.update(kind="building", category=building.get("category") or "교내 건물", aliases=aliases[building["id"]])
        if building["building_no"] in {"91","93","95","98"}:
            short = building["name"].removeprefix("기숙사").strip()
            if short not in building["aliases"]:
                building["aliases"].append(short)
        if introduction := introductions.get(building["name"]):
            building["introduction"] = introduction
    return buildings


# 교내 시설과 위치 정보 구성
def facility_places(db):
    words = defaultdict(list)
    for key, keyword in db.execute("SELECT facility_id,keyword FROM facility_services"):
        words[key].append(keyword)
    facilities = records(db, """SELECT f.*,b.name AS building_name,b.building_no,b.latitude,b.longitude
        FROM facilities f JOIN buildings b ON b.id=f.building_id ORDER BY f.id""")
    for facility in facilities:
        facility.update(kind="facility", keywords=words[facility["id"]])
    return building_places(db) + facilities


# 식별자로 개별 장소 상세 조회
def get_place(db, kind, identifier):
    if kind == "restaurant":
        return next(iter(restaurant_places(db, identifier)), None)
    if kind in {"building", "facility"}:
        return next((p for p in facility_places(db) if p["kind"] == kind and p["id"] == identifier), None)
    return None


def registered_categories(db):
    rows = db.execute("SELECT DISTINCT category FROM restaurants WHERE category <> '' ORDER BY category")
    return tuple(row[0] for row in rows)


def search_options(db):
    """AI에는 공개된 분류명과 안내 제목만 제공한다."""
    facilities = db.execute("""SELECT DISTINCT category FROM facilities
                               WHERE category NOT IN ('기타','예비','') ORDER BY category""")
    guides = {}
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='campus_guides'").fetchone():
        guides = dict(db.execute("SELECT guide_key, title FROM campus_guides ORDER BY guide_key"))
    return {"restaurants": registered_categories(db),
            "facilities": [row[0] for row in facilities], "guides": guides}
