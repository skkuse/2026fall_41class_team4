"""Import and read campus help entries grounded in the university's public guides."""

import json
from pathlib import Path
import re
from urllib.parse import urlsplit


SOURCE = Path(__file__).with_name("campus_guides.json")
SOURCE_PATH = "SKKU_MAP/data/campus_guides.json"
CHECKED_ON = "2026-12-04"
RENTAL_ACTION = r"대여|빌리|빌릴|빌려|빌려줄|반납|어디|위치"
AMENITY_GUIDES = (
    ("power-bank-rental", re.compile(
        rf"(?:충전기|보조배터리|충전돼지).*(?:{RENTAL_ACTION})|(?:{RENTAL_ACTION}).*(?:충전기|보조배터리|충전돼지)"
        r"|^(?:충전기|보조배터리|충전돼지)$")),
    ("student-equipment-rental", re.compile(rf"(?:우산|물품).*(?:{RENTAL_ACTION})|(?:{RENTAL_ACTION}).*(?:우산|물품)")),
    ("group-study-room", re.compile(r"스터디룸|(?:팀플|조모임|조별과제).*(?:할곳|장소|공간|가능|어디|예약)")),
    ("laptop-study", re.compile(r"노트북존|노트북.*(?:공부|열람|좌석)|(?:공부|열람|좌석).*노트북")),
)
AMENITY_GUIDE_KEYS = frozenset(key for key, _ in AMENITY_GUIDES)


def install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS campus_guides (
        guide_key TEXT PRIMARY KEY, title TEXT NOT NULL, answer TEXT NOT NULL,
        checked_on TEXT NOT NULL, source_path TEXT NOT NULL REFERENCES source_files(path))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS campus_guide_links (
        guide_key TEXT NOT NULL REFERENCES campus_guides(guide_key), title TEXT NOT NULL, url TEXT NOT NULL,
        position INTEGER NOT NULL, PRIMARY KEY (guide_key, position))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS campus_guide_places (
        guide_key TEXT NOT NULL REFERENCES campus_guides(guide_key), position INTEGER NOT NULL,
        facility_id INTEGER REFERENCES facilities(id), building_id INTEGER REFERENCES buildings(id),
        CHECK ((facility_id IS NULL) != (building_id IS NULL)), PRIMARY KEY (guide_key, position))""")
    entries = json.loads(SOURCE.read_text(encoding="utf-8"))
    for entry in entries:
        key = entry["key"]
        conn.execute("""INSERT INTO campus_guides VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guide_key) DO UPDATE SET title=excluded.title, answer=excluded.answer,
                checked_on=excluded.checked_on, source_path=excluded.source_path""",
                     (key, entry["title"], entry["answer"], entry.get("checked_on", CHECKED_ON), SOURCE_PATH))
        conn.execute("DELETE FROM campus_guide_links WHERE guide_key=?", (key,))
        conn.execute("DELETE FROM campus_guide_places WHERE guide_key=?", (key,))
        for i, (title, url) in enumerate(entry["sources"]):
            parts = urlsplit(url)
            if parts.scheme != "https" or not (parts.hostname or "").endswith(".skku.edu"):
                raise ValueError(f"Invalid official source for {key}")
            conn.execute("INSERT INTO campus_guide_links VALUES (?,?,?,?)", (key, title, url, i))
        for i, room in enumerate(entry["rooms"]):
            row = conn.execute("SELECT id FROM facilities WHERE room=? ORDER BY id LIMIT 1", (room,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown campus room: {room}")
            conn.execute("INSERT INTO campus_guide_places VALUES (?, ?, ?, NULL)", (key, i, row[0]))
        named = entry.get("facilities", [])
        for i, (number, name) in enumerate(named, start=len(entry["rooms"])):
            row = conn.execute("""SELECT f.id FROM facilities f JOIN buildings b ON b.id=f.building_id
                                  WHERE b.building_no=? AND f.name=? ORDER BY f.id LIMIT 1""", (number, name)).fetchone()
            if row is None:
                raise ValueError(f"Unknown campus facility: {name}")
            conn.execute("INSERT INTO campus_guide_places VALUES (?, ?, ?, NULL)", (key, i, row[0]))
        for i, number in enumerate(entry["buildings"], start=len(entry["rooms"]) + len(named)):
            row = conn.execute("SELECT id FROM buildings WHERE building_no=?", (number,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown campus building: {number}")
            conn.execute("INSERT INTO campus_guide_places VALUES (?, ?, NULL, ?)", (key, i, row[0]))
    return len(entries)


def guide_key(text):
    if not re.search(r"말고|제외|만드는|만들어|수리|구매|사는곳|판매", text):
        for key, pattern in AMENITY_GUIDES:
            if pattern.search(text):
                return key
    if re.fullmatch(r"(?:교내|학교|자과캠|자연과학캠퍼스)?장애(?:학생)?지원(?:센터)?"
                    r"(?:(?:은|는|이|가|을|를)?(?:어디(?:야|에?있어|서받을수있어|서받아)?|"
                    r"위치(?:알려줘)?|받는곳|문의(?:처)?|연락처|안내(?:해줘)?|신청(?:방법)?))?", text):
        return "disability-support"
    if re.search(r"증명서.*(?:무인|키오스크)|(?:무인|키오스크).*증명|무인발급기|증명발급기", text):
        return "certificate-kiosk"
    if "학생증" in text or "대학학생증카드" in text:
        if re.search(r"잃어|잃었|분실|도난|없어졌", text):
            return "student-id-lost"
        if re.search(r"재발급|재신청|훼손|재발행|일반학생증|체크카드없이|체크카드없는|사진(?:교체|변경|바꾸)", text):
            return "student-id-reissue"
        if re.search(r"모바일학생증|전자학생증|킹고m|킹고엠", text):
            return "student-id-mobile"
        if re.search(r"수령|찾으러|어디서받", text):
            return "student-id-pickup"
        if re.search(r"신입|편입|신규|처음|신청기간|우리won", text):
            return "student-id-first"
        return "student-id"
    if re.search(r"(?:재학|성적|졸업|휴학|재적|수료|학위수여)증명서|학생증명발급", text):
        return "certificate"
    if re.search(r"분실물|유실물|습득물|(?:물건|지갑|가방|휴대폰|핸드폰).*(?:잃어버|분실|두고왔)", text):
        return "lost-property"
    if re.search(r"학생지원팀.*(?:전화|번호|연락처|문의|위치|어디)", text):
        return "student-support"
    return ""


def get_guide(conn, key):
    if not conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='campus_guides'").fetchone():
        return None
    guide = conn.execute("SELECT title,answer,checked_on FROM campus_guides WHERE guide_key=?", (key,)).fetchone()
    if guide is None:
        return None
    sources = [{"title":title,"url":url} for title, url in conn.execute(
        "SELECT title,url FROM campus_guide_links WHERE guide_key=? ORDER BY position", (key,))]
    places = [("facility", facility) if facility is not None else ("building", building)
              for facility, building in conn.execute(
                  "SELECT facility_id,building_id FROM campus_guide_places WHERE guide_key=? ORDER BY position", (key,))]
    return {"key": key, "title": guide[0], "text": guide[1], "checked_on": guide[2], "sources": sources, "places": places}
