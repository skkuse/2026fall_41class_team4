"""등록 호실, 층 단위 근사, 미확인 구간을 구분한다."""
import unittest
from unittest.mock import patch
from backend.search.service import search
from backend.search.composition import compose_answer
from backend.storage.repository import open_database
from backend.navigation.routes import route


class FloorGuidance(unittest.TestCase):
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)

    def lookup(self, a, b):
        return search(self.db, {"q": f"{a}에서 {b}까지 길안내해줘"})

    def test_floor_only_in_both_directions(self):
        for a,b,floor in [("04B06호","04201A호","2층"), ("21401호","27501호","5층"),
                          ("04B06호","04201B호","2층"), ("복지회관","27501호","5층")]:
            for start,end,side in [(a,b,"destination"),(b,a,"origin")]:
                with self.subTest(start=start,end=end):
                    answer = self.lookup(start,end)["answer"]
                    preview = answer["named_route"]["preview"]
                    self.assertEqual(preview["floor_only"][side]["room"], b[:-1])
                    self.assertEqual(preview["floor_only"][side]["floor"], floor)
                    self.assertIn(b + " 위치 미확인",answer["text"])
                    self.assertTrue(preview["edges"])
                    self.assertIn(floor,preview["floor_notice"])
                    self.assertNotIn(b+" 인근",answer["text"])

    def test_exact_unregistered_and_conflicting_rooms(self):
        exact = self.lookup("21401호","27501A호")["answer"]["named_route"]["preview"]
        self.assertNotIn("floor_only",exact)
        self.assertIn("27501A호",exact["access_point"]["name"])
        for end in ["27999호","27동 4층 27501호","26동 27501호"]:
            self.assertNotIn("named_route",self.lookup("21401호",end)["answer"])

    def test_choose_wings(self):
        for a,b in [("제1공학관 4층","제2공학관 5층"),("1공 4층","2공 5층")]:
            choice = self.lookup(a,b)["answer"]["named_route"]
            self.assertTrue(choice["choose_wing"])
            self.assertEqual(choice["origins"],[48,18,19])
            self.assertEqual(choice["destinations"],[20,21,22])
            self.assertNotIn("preview",choice)
            result = route(self.db,dict(mode="named",kind="building",origin_building_id=18,id=22,
                indoor_segment=True,preference="rain",**choice["floor_options"]))
            self.assertTrue(any(s["kind"]=="bridge" for s in result["edges"]))
        self.assertTrue(self.lookup("제1공학관 4층","5층")["answer"]["named_route"]["same_wing"])

    def test_brief_route(self):
        for a,b,key in [("25동 2층","23동 3층","구름다리"), ("25301A호","27301호","실내 연결 통로"),
                        ("37201호","37105호",""), ("화학관","복지회관","")]:
            result = self.lookup(a,b)
            result["analysis"]["action"] = "find_route"
            with patch("backend.search.composition.generate_answer") as model:
                compose_answer(result,result["query"]["text"])
                model.assert_not_called()
            lines = result["answer"]["text"].splitlines()
            self.assertIn(" → ",lines[0])
            self.assertEqual(len(lines), 2 if key else 1)
            if key:
                self.assertIn(key, lines[1])

    def test_floor_walk_and_stairs(self):
        for a,b,stairs in [("22101호","22312호",20),("22312호","22101호",20),
                           ("25301A호","27301호",0),("21401호","27501호 실내로",40)]:
            p = self.lookup(a,b)["answer"]["named_route"]["preview"]
            self.assertEqual(p["stairs_m"],stairs)
            walk = sum(leg.get("walking_m",0) for leg in p["floor_geometry"])
            self.assertAlmostEqual(p["estimated_distance_m"],walk+stairs,delta=0.06)
            self.assertIsNone(p["distance"])

    def test_engineering_shortest_and_indoor(self):
        for a,b in [("23130","25101"),("25101","23130"),("21401호","27501호")]:
            normal = self.lookup(a,b)["answer"]["named_route"]["preview"]
            inside = self.lookup(a,b+" 실내로")["answer"]["named_route"]["preview"]
            self.assertEqual(normal["preference"], "shortest")
            self.assertTrue(normal["through_plan"])
            self.assertLessEqual(normal["estimated_distance_m"], inside["estimated_distance_m"])
            self.assertEqual(inside["outdoor_distance_m"],0)
            self.assertIn("구름다리",inside["connection"])
        self.assertGreater(normal["outdoor_distance_m"],0)

    def test_connected_doors(self):
        for start,door in [("학생회관","23동"),("북문","27동")]:
            distances = []
            for a,b,direction in [(start,"22312호","들어가기"),("22312호",start,"나가기")]:
                p = self.lookup(a,b)["answer"]["named_route"]["preview"]
                distances.append(p["estimated_distance_m"])
                self.assertIn(door,p["connecting_doors"][0])
                self.assertIn(direction,p["connecting_doors"][0])
                self.assertAlmostEqual(p["estimated_indoor_m"]+p["outdoor_distance_m"],distances[-1],delta=0.11)
                self.assertTrue(all(x["end"] == y["start"] for x,y in zip(p["edges"],p["edges"][1:])))
            self.assertEqual(*distances)

    def test_no_invented_connection(self):
        result = self.lookup("CNS센터 2층","CNS센터 7층")
        result["analysis"]["action"] = "find_route"
        with patch("backend.search.composition.generate_answer") as model:
            compose_answer(result,result["query"]["text"])
            model.assert_not_called()
        self.assertNotIn("named_route",result["answer"])

    def test_ground_path_both_directions(self):
        for a,b in [("23130","25101"),("23130","26101"),("23동","26동"),
                    ("23동","26101호"),("23130호","26동"),("23동 1층","26동 1층")]:
            paths = []
            for x,y in [(a,b),(b,a)]:
                p = self.lookup(x,y)["answer"]["named_route"]["preview"]
                self.assertIn("지상 통로",p["connection"])
                self.assertEqual(p["stairs_m"],0)
                self.assertAlmostEqual(p["outdoor_distance_m"],50.845)
                self.assertNotIn("bridge",{s["kind"] for s in p["edges"]})
                paths.append(p["estimated_distance_m"])
            self.assertEqual(*paths)

    def test_shared_entrance(self):
        for a,b in [("2공 후문","26동"),("25동 후문","26101호"),("제2공학관 후문","25101호")]:
            for x,y in [(a,b),(b,a)]:
                p = self.lookup(x,y)["answer"]["named_route"]["preview"]
                self.assertEqual(p["node_ids"][0 if x==a else -1],14001993715)
                self.assertTrue(all(e["kind"]=="corridor" for e in p["edges"]))
        r = route(self.db,dict(mode="gps",kind="building",id=21,consent=True,accuracy=10,
                              latitude=37.2941199,longitude=126.977147))
        self.assertIn("제2공학관 후문",r["connecting_doors"][0])
        self.assertEqual(r["edges"][-1]["end_building"],21)
