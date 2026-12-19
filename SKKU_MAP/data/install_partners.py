"""Apply the student council list to an existing visitor database."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

SOURCE = Path(__file__).with_name("partners.json")
CHECKED = "2026-12-11"


def install(db):
    raw = SOURCE.read_bytes()
    db.execute("""CREATE TABLE IF NOT EXISTS restaurant_partners(
        restaurant_id INTEGER PRIMARY KEY REFERENCES restaurants(id) ON DELETE CASCADE,
        label TEXT NOT NULL UNIQUE, benefit TEXT NOT NULL, conditions TEXT NOT NULL,
        warning TEXT NOT NULL, source TEXT NOT NULL, valid_until TEXT)""")
    for item in json.loads(raw):
        ref, name = item["source_id"], item["name"]
        row = db.execute("SELECT id,name FROM restaurants WHERE source_id=?", (ref,)).fetchone()
        if not row and (store := item.get("store")):
            if db.execute("SELECT id FROM restaurants WHERE name=?", (name,)).fetchone():
                raise ValueError(name)
            addr = store["address"]
            cur = db.execute("""INSERT INTO restaurants(source_id,name,category,address,is_on_campus,
                description,last_verified_at,source_row) SELECT ?,?,?,?,0,?,?,max(source_row)+1 FROM restaurants""",
                (ref, name, store["category"], addr, store["description"], CHECKED))
            rid = cur.lastrowid
            db.execute("""INSERT INTO restaurant_sources SELECT ?,?,'공개 업체 정보',?,NULL,'PARTIAL',
                '주소 기준. 영업시간과 제휴 기간 별도 확인',0,max(source_row)+1 FROM restaurant_sources""",
                (rid, store["url"], CHECKED))
            db.execute("INSERT INTO restaurant_map_links(restaurant_id,naver_url) VALUES (?,?)",
                       (rid, "https://map.naver.com/p/search/" + quote(name + " " + addr)))
            if store["point"]:
                db.execute("INSERT INTO restaurant_locations VALUES (?,?,?,?,?,?)",
                           (rid, *store["point"], "corroborated_road_address" if store["geo_url"] else "business_register_address",
                            store["geo_url"], CHECKED))
        elif row and row[1] == name:
            rid = row[0]
        else:
            raise ValueError((ref, name))
        db.execute("""INSERT INTO restaurant_partners VALUES (?,?,?,?,?,'제58대 총학생회 SPEAK 제휴 안내',NULL)
            ON CONFLICT(restaurant_id) DO UPDATE SET label=excluded.label, benefit=excluded.benefit,
            conditions=excluded.conditions, warning=excluded.warning, source=excluded.source""",
            (rid, item["label"], item["benefit"], item["conditions"], item["warning"]))
    digest = sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    if not db.execute("SELECT 1 FROM dataset WHERE key='partners' AND value=?", (digest,)).fetchone():
        rev = db.execute("SELECT value FROM dataset WHERE key='source_manifest_sha256'").fetchone()[0]
        db.execute("UPDATE dataset SET value=? WHERE key='source_manifest_sha256'", (sha256((rev+digest).encode()).hexdigest(),))
        db.execute("INSERT OR REPLACE INTO dataset VALUES ('partners',?)", (digest,))


if __name__ == "__main__":
    with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=rw", uri=True) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        install(db)
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Invalid database")
        print(db.execute("SELECT count(*),count(p.label) FROM restaurants r LEFT JOIN restaurant_partners p ON r.id=p.restaurant_id").fetchone())
