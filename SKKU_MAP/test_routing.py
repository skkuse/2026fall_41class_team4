import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from backend.navigation.routing import KST, find_route, outdoor_edges
from fixtures.floor_routes import install
from fixtures.engineering_walk import install as install_engineering_walk
from fixtures.floor_links import install as install_floor_links


from backend.paths import DATA
OPEN = datetime(2026, 12, 4, 12, tzinfo=KST)
AFTER_A = datetime(2026, 12, 4, 21, tzinfo=KST)
CLOSED = datetime(2026, 12, 5, 1, tzinfo=KST)


class RouteTests(unittest.TestCase):
    # 구름다리와 과학관 경로의 층과 접근로 검증
    def test_skybridge_and_science_routes_keep_their_floors_and_ground_approaches(self):
        with (closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as source,
              closing(sqlite3.connect(":memory:")) as db):
            source.backup(db)
            db.execute("PRAGMA foreign_keys=ON")
            install_floor_links(db)
            install_floor_links(db)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            for start, end, floors in ((92325001, 92325002, ("3F", "2F")),
                                       (92325002, 92325001, ("2F", "3F"))):
                bridge = find_route(db, start, target_node=end, indoor_only=True, when=OPEN)
                step, = bridge["steps"]
                self.assertEqual((step.kind, step.start_floor, step.end_floor), ("bridge", *floors))
                self.assertEqual(bridge["outdoor_m"], 0)
            approach = find_route(db, 4655224900, target_node=4658244003, preference="rain", when=OPEN)
            self.assertEqual(approach["outdoor_m"], 0)
            self.assertTrue(any(step.kind == "stairs" for step in approach["steps"]))
            self.assertTrue(any(step.kind == "bridge" for step in approach["steps"]))
            science = find_route(db, 93231001, target_node=93231006, indoor_only=True, when=OPEN)
            self.assertTrue(all(step.start_floor == step.end_floor == "3F" for step in science["steps"]))
            biology = find_route(db, 95162001, target_node=95162010, indoor_only=True, when=OPEN)
            self.assertIn(95162005, biology["nodes"])
            self.assertEqual(biology["outdoor_m"], 0)
            for start, end in ((93231006, 95162010), (95162010, 93231006)):
                connected = find_route(db, start, target_node=end, indoor_only=True, when=OPEN)
                self.assertEqual(connected["outdoor_m"], 0)
                self.assertTrue({93231001, 93251002, 93251003, 95162001, 95162005}
                                <= set(connected["nodes"]))
                self.assertTrue(all(s.start_floor == s.end_floor == "3F" for s in connected["steps"]))
                self.assertEqual(find_route(db, start, target_node=end, indoor_only=True, when=CLOSED), connected)
            for start, end in ((4650892219, 1076972722), (4661545532, 1076972662)):
                opened = find_route(db, start, target_node=end, preference="rain", when=OPEN)
                closed = find_route(db, start, target_node=end, preference="rain", when=CLOSED)
                self.assertGreater(opened["indoor_m"], 100)
                self.assertEqual(closed, opened)

    # 공학관 양방향 보행로 사용 검증
    def test_engineering_route_uses_registered_walkway_in_both_directions(self):
        with (closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as source,
              closing(sqlite3.connect(":memory:")) as db):
            source.backup(db)
            db.execute("PRAGMA foreign_keys=ON")
            install_engineering_walk(db)
            install_engineering_walk(db)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            south, rear = 4658244003, 14001993715
            for start, target in ((south, rear), (rear, south)):
                for preference in ("shortest", "rain"):
                    with self.subTest(start=start, preference=preference):
                        result = find_route(db, start, target_node=target, preference=preference)
                        self.assertFalse(set(result["nodes"]).intersection(range(920231002, 920231006)))
                        self.assertIn(98123003, result["nodes"])
                        self.assertGreater(result["indoor_m"], 70)
                        self.assertTrue(all(step.start_floor == "1F" for step in result["steps"] if step.kind != "outdoor"))
            db.execute("UPDATE indoor_passages SET access_status='closed' WHERE id BETWEEN 92022010 AND 92022012")
            detour = find_route(db, south, target_node=rear)
            self.assertEqual(detour["indoor_m"], 0)

    # 시간대별 도면 출입구와 호실 연결 검증
    def test_door_connected_floor_plans_reach_registered_rooms_at_all_hours(self):
        with (closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as source,
              closing(sqlite3.connect(":memory:")) as db):
            source.backup(db)
            db.execute("PRAGMA foreign_keys=ON")
            install(db)
            install(db)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            for room, start in (("32101", 837164120), ("32102", 14002081065),
                                ("61151", 1076972670), ("62101", 1076972670)):
                with self.subTest(room=room):
                    facility, node = db.execute("SELECT id,node_id FROM facilities WHERE room=? AND floor='1F'",
                                                (room,)).fetchone()
                    open_route = find_route(db, start, facility_id=facility, when=OPEN)
                    self.assertEqual(open_route["nodes"][-1], node)
                    self.assertEqual(open_route["destination"]["kind"], "facility")
                    self.assertGreater(open_route["indoor_m"], 0)
                    if room == "62101":
                        self.assertTrue(any(step.start_building == 49 and step.end_building == 30
                                            for step in open_route["steps"]))
                    closed = find_route(db, start, facility_id=facility, when=CLOSED)
                    self.assertEqual(closed, open_route)

    # 제2과학관 양쪽 출입구 선택 가능 여부 검증
    def test_both_entrances_of_natural_science_2_are_eligible(self):
        with closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            south, north = 14002081065, 837164120
            for start in (south, north):
                route = find_route(db, start, building_id=24, when=OPEN)
                self.assertEqual(route["nodes"][-1], start)
                self.assertEqual(route["destination"]["kind"], "entrance")
            for when in (AFTER_A,CLOSED):
                self.assertEqual(find_route(db,north,building_id=24,when=when)["nodes"],[north])

    # 건물 간 복도의 상시 양방향 이동 검증
    def test_cross_building_corridor_is_bidirectional_at_all_hours(self):
        with closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            south, north = 1076972648, 1076972670
            for start, end, buildings in ((south,north,(30,49)),(north,south,(49,30))):
                route = find_route(db, start, target_node=end, when=OPEN)
                self.assertAlmostEqual(route["indoor_m"], 19.367)
                step, = route["steps"]
                self.assertEqual((step.start_building, step.end_building), buildings)
                closed = find_route(db, start, target_node=end, when=CLOSED)
                self.assertEqual(closed, route)
            future = datetime(2028, 1, 3, 12, tzinfo=KST)
            self.assertEqual(find_route(db,south,target_node=north,when=future)["nodes"],[south,north])

    # 다른 층을 잇는 구름다리 경로와 우천 비용 검증
    def test_bridge_can_connect_different_buildings_and_floors(self):
        with closing(sqlite3.connect(":memory:")) as db:
            with closing(sqlite3.connect((DATA / "skku_map.sqlite3").as_uri() + "?mode=ro", uri=True)) as source:
                for sql, in source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    db.execute(sql)
            db.executemany("INSERT INTO nodes VALUES (?,'test','walk',0,0)", [(1,), (2,), (3,)])
            db.executemany("INSERT INTO buildings(id,name,node_id) VALUES (?,'test',?)", [(11,1),(12,2)])
            db.executemany("INSERT INTO edges VALUES (?,?,?,10,'일반길')", [(1,1,3),(2,3,2),(3,1,2)])
            db.executemany("INSERT INTO indoor_points VALUES (?,?,?)", [(1,11,"3F"),(2,12,"2F")])
            db.execute("""INSERT INTO indoor_passages VALUES
                       (1,'test bridge',1,2,11,12,'3F','2F','bridge',25,'open','test','2026-12-04',NULL)""")
            shortest = find_route(db, 1, target_node=2, when=OPEN)
            reverse = find_route(db, 2, target_node=1, when=OPEN)
            rainy = find_route(db, 1, target_node=2, preference="rain", when=OPEN)
            self.assertEqual(shortest["outdoor_m"], 20)
            self.assertEqual(reverse["outdoor_m"], shortest["outdoor_m"])
            self.assertEqual(rainy["indoor_m"], 25)
            step, = rainy["steps"]
            self.assertEqual((step.start_floor,step.end_floor), ("3F","2F"))
            db.execute("UPDATE indoor_passages SET access_status='closed'")
            self.assertEqual([(a,b) for a,b,_ in outdoor_edges(db)], [(1,3),(3,2)])
            self.assertEqual(find_route(db, 1, target_node=2, preference="rain", when=OPEN)["outdoor_m"], 20)
            db.execute("DELETE FROM edges WHERE id=1")
            with self.assertRaises(ValueError):
                find_route(db, 1, target_node=2, when=OPEN)


if __name__ == "__main__":
    unittest.main()
