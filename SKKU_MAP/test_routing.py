import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from routing import KST, find_route, outdoor_edges
from data.floor_routes import install
from data.engineering_walk import install as install_engineering_walk
from data.floor_links import install as install_floor_links


DATA = Path(__file__).parent / "data"
OPEN = datetime(2026, 12, 4, 12, tzinfo=KST)
AFTER_A = datetime(2026, 12, 4, 21, tzinfo=KST)
CLOSED = datetime(2026, 12, 5, 1, tzinfo=KST)


class RouteTests(unittest.TestCase):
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
                with self.assertRaises(ValueError):
                    find_route(db, start, target_node=end, indoor_only=True, when=CLOSED)
            for start, end in ((4650892219, 1076972722), (4661545532, 1076972662)):
                opened = find_route(db, start, target_node=end, preference="rain", when=OPEN)
                closed = find_route(db, start, target_node=end, preference="rain", when=CLOSED)
                self.assertGreater(opened["indoor_m"], 100)
                self.assertEqual(closed["indoor_m"], 0)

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
                        self.assertIn(4658244107, result["nodes"])
                        self.assertGreater(result["indoor_m"], 70)
                        self.assertTrue(all(step.start_floor == "1F" for step in result["steps"] if step.kind != "outdoor"))
            db.execute("UPDATE indoor_passages SET access_status='closed' WHERE id BETWEEN 92022010 AND 92022012")
            detour = find_route(db, south, target_node=rear)
            self.assertEqual(detour["indoor_m"], 0)

    def test_door_connected_floor_plans_reach_registered_rooms_during_open_hours(self):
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
                    self.assertEqual(closed["indoor_m"], 0)
                    self.assertEqual(closed["destination"]["kind"], "outdoor_approach")

    def test_both_entrances_of_natural_science_2_are_eligible(self):
        with closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            south, north = 14002081065, 837164120
            for start in (south, north):
                route = find_route(db, start, building_id=24, when=OPEN)
                self.assertEqual(route["nodes"][-1], start)
                self.assertEqual(route["destination"]["kind"], "entrance")
            daily = find_route(db, north, building_id=24, when=AFTER_A)
            self.assertEqual(daily["nodes"][-1],14002081072)
            closed = find_route(db, north, building_id=24, when=CLOSED)
            self.assertEqual(closed["destination"]["kind"], "outdoor_approach")
            self.assertEqual(closed["nodes"][-1],1076972721)
            self.assertNotIn(south, closed["nodes"])
            self.assertAlmostEqual(closed["outdoor_m"], 185.885, places=2)

    def test_cross_building_corridor_is_bidirectional_and_has_outdoor_detour(self):
        with closing(sqlite3.connect((DATA/"skku_map.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            south, north = 1076972648, 1076972670
            for start, end, buildings in ((south,north,(30,49)),(north,south,(49,30))):
                route = find_route(db, start, target_node=end, when=OPEN)
                self.assertAlmostEqual(route["indoor_m"], 19.367)
                step, = route["steps"]
                self.assertEqual((step.start_building, step.end_building), buildings)
                closed = find_route(db, start, target_node=end, when=CLOSED)
                self.assertEqual(closed["indoor_m"], 0)
                self.assertGreater(closed["outdoor_m"], 200)
            future = datetime(2028, 1, 3, 12, tzinfo=KST)
            self.assertEqual(find_route(db, south, target_node=north, when=future)["indoor_m"], 0)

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
