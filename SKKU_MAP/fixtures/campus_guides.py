import json
from pathlib import Path
from urllib.parse import urlsplit
from data.campus_guides import SOURCE_PATH, CHECKED_ON
SOURCE = Path(__file__).resolve().parents[1] / "data" / "campus_guides.json"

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
