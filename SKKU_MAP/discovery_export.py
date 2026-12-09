"""Export searchable place data and local neighborhood geometry for the offline map."""

from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import csv
import json
from pathlib import Path
import sqlite3
import xml.etree.ElementTree as ET

from data.building_introductions import building_introductions
from campus_dining import cafeteria_choices
from visitor_catalog import known_unconfirmed_price, sale_menu


HERE = Path(__file__).resolve().parent
MAP_SOURCE = HERE / "data" / "sources" / "campus-bbox.osm"
ROAD_CLASS = {
    **dict.fromkeys(("primary", "secondary", "trunk", "primary_link", "secondary_link"), "main"),
    **dict.fromkeys(("tertiary", "tertiary_link", "residential", "unclassified", "living_street", "service"), "street"),
    **dict.fromkeys(("pedestrian", "footway", "path", "cycleway", "steps"), "walk"),
}


@lru_cache(maxsize=1)
def map_geometry():
    root = ET.parse(MAP_SOURCE).getroot()
    nodes = {node.get("id"): [round(float(node.get("lon")), 6), round(float(node.get("lat")), 6)]
             for node in root.findall("node")}
    features, labels = [], []
    named_streets = {}
    for way in root.findall("way"):
        tags = {tag.get("k"): tag.get("v") for tag in way.findall("tag")}
        ids = [nd.get("ref") for nd in way.findall("nd")]
        if len(ids) < 2 or any(ref not in nodes for ref in ids):
            continue
        line = [nodes[ref] for ref in ids]
        closed = len(ids) >= 4 and ids[0] == ids[-1]
        kind = ROAD_CLASS.get(tags.get("highway"))
        if tags.get("railway") == "rail":
            kind = "rail"
        elif closed and tags.get("natural") == "water":
            kind = "water"
        elif closed and (tags.get("leisure") in {"park", "garden", "pitch"} or
                         tags.get("landuse") in {"grass", "forest"} or tags.get("natural") == "wood"):
            kind = "green"
        elif not kind and closed and tags.get("building"):
            kind = "building"
        if kind:
            area = kind in {"building", "green", "water"}
            features.append({"type": "Feature", "properties": {"kind": kind},
                             "geometry": {"type": "Polygon" if area else "LineString",
                                          "coordinates": [line] if area else line}})
        name = tags.get("name:ko") or tags.get("name")
        if name and kind in {"main", "street"} and name in {"덕영대로", "서부로", "율전로", "천천로", "화산로"}:
            length = sum((a[0] - b[0])**2 + (a[1] - b[1])**2 for a, b in zip(line, line[1:]))
            if name not in named_streets or length > named_streets[name][0]:
                lon, lat = line[len(line) // 2]
                named_streets[name] = (length, [lat, lon])
    for node in root.findall("node"):
        tags = {tag.get("k"): tag.get("v") for tag in node.findall("tag")}
        name = tags.get("name:ko") or tags.get("name")
        if name and tags.get("railway") in {"station", "halt"}:
            lon, lat = nodes[node.get("id")]
            labels.append({"name": name, "point": [lat, lon], "kind": "station"})
    labels.extend({"name": name, "point": value[1], "kind": "street"} for name, value in named_streets.items())
    return {"type": "FeatureCollection", "features": features}, labels


def checked_address_labels(folder):
    labels = {}
    for source in sorted(folder.glob("restaurant_address_*.csv")):
        with source.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                if row.get("matched_address"):
                    labels[row["source_id"], row["address"]] = row["matched_address"]
    return labels


def discovery_data(db, data_folder):
    address_labels = checked_address_labels(data_folder)
    center = list(db.execute("SELECT latitude, longitude FROM buildings WHERE building_no='48'").fetchone())
    aliases, service, menus = defaultdict(list), defaultdict(list), defaultdict(list)
    for building, alias in db.execute("SELECT building_id,alias FROM aliases ORDER BY id"):
        aliases[building].append(alias)
    building_categories = {row["id"]: row["category"] for row in db.execute("SELECT * FROM buildings")
                           if "category" in row.keys() and row["category"] != "교내 건물"}
    for facility, keyword in db.execute("SELECT facility_id,keyword FROM facility_services ORDER BY id"):
        service[facility].append(keyword)
    for restaurant, name, price, status in db.execute("""
            SELECT restaurant_id,name,price,price_status FROM menu_items ORDER BY restaurant_id,id"""):
        menus[restaurant].append([name, price, status])
    facilities = []
    for row in db.execute("""
        SELECT id,building_id AS building,floor,room,name,category,description,node_id
        FROM facilities ORDER BY name,room,id"""):
        item = dict(row)
        item["has_route_node"] = item.pop("node_id") is not None
        if service[item["id"]]:
            item["keywords"] = service[item["id"]]
        facilities.append(item)
    places = []
    for row in db.execute("""
        SELECT r.id,r.source_id,r.name,r.category,r.address,r.description,r.operating_hours,r.phone,
               r.last_verified_at AS verified,
               l.latitude,l.longitude,l.match_method,m.naver_url AS link
        FROM restaurants r
        LEFT JOIN restaurant_locations l ON l.restaurant_id=r.id
        LEFT JOIN restaurant_map_links m ON m.restaurant_id=r.id
        ORDER BY r.name,r.id"""):
        item = dict(row)
        address_identity = item.pop("source_id"), item["address"]
        item["address"] = address_labels.get(address_identity, item["address"])
        lat, lon = item.pop("latitude"), item.pop("longitude")
        method = item.pop("match_method")
        item["point"] = [lat, lon] if lat is not None else None
        item["location"] = method
        item["menu"] = []
        for name, price, status in menus[item["id"]]:
            original = {"name":name, "price":price, "price_status":status}
            comparable = sale_menu(original, item)
            if known_unconfirmed_price(original, item):
                item["menu"].append([name, None, "unverified"])
            else:
                shown = [name, price, status]
                if status == "fixed" and (not comparable or comparable["price"] != price or comparable.get("price_label")):
                    shown.extend([comparable.get("price_label") if comparable else None,
                                  comparable["price"] if comparable else None])
                item["menu"].append(shown)
        places.append(item)
    geometry, labels = map_geometry()
    route_buildings = [row[0] for row in db.execute("""
        SELECT id FROM buildings WHERE node_id IS NOT NULL
        UNION SELECT building_id FROM building_entrances WHERE access_status IN ('open','public','scheduled')
    """)]
    result = {"center": center, "aliases": aliases, "building_categories": building_categories, "facilities": facilities,
              "building_introductions": building_introductions(),
              "restaurants": places, "cafeterias": cafeteria_choices(),
              "neighborhood": geometry, "labels": labels, "route_buildings": route_buildings}
    return result


def discovery_script(data):
    return ("window.campusDiscovery = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n").encode("utf-8")


def prepare():
    database = HERE / "data/skku_map.sqlite3"
    target = HERE / "campus_map/discovery-data.js"
    temporary = target.with_suffix(".next")
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        result = discovery_data(db, database.parent)
        temporary.write_bytes(discovery_script(result))
        temporary.replace(target)
    print(f"{len(result['facilities'])} facilities, {len(result['restaurants'])} restaurants, "
          f"{len(result['neighborhood']['features'])} map features")


if __name__ == "__main__":
    prepare()
