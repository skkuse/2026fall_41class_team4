from unittest.mock import ANY
import sqlite3
from fixtures.campus_guides import install as install_campus_guides
import unittest
from datetime import datetime
from unittest.mock import patch
from contextlib import closing
from backend.storage.repository import open_database
from backend.navigation.routes import route, walking_steps
from backend.search.service import search
from backend.search.campus import tour
from backend.navigation.routing import KST


class VisitorTests(unittest.TestCase):
    # 경로 테스트 환경 준비
    def setUp(self):
        self.enterContext(patch("backend.search.answers.match_registered_purpose", return_value=""))
        self.enterContext(patch("backend.search.composition.generate_answer", return_value=[]))

    # 양방향 호실 경로의 실내외 좌표 연속성 검증
    @patch("backend.navigation.routing.datetime", wraps=datetime)
    def test_route_between_floor_plans_and_walkways(self, clock):
        clock.now.return_value = datetime(2026,12,4,12,tzinfo=KST)
        with closing(open_database()) as db, patch("backend.search.service.ai_status",return_value={"available":True}), patch(
                "backend.search.service.interpret_question",side_effect=OSError):
            for ai in (False, True):
                for a,b,u,v in (("03101호","480102호",15,27),("31214호","480102호",23,27),
                                ("학관 3층","디도 2층",15,27),("CNS센터 2층","21동 2층",87,48)):
                    paths = []
                    for x,y,start,end in [(a,b,u,v),(b,a,v,u)]:
                        answer = search(db,{"q":x+"에서 "+y+"까지","use_ai":ai})["answer"]
                        r = answer["named_route"]["preview"]
                        self.assertTrue(r["through_plan"])
                        self.assertGreater(r["outdoor_distance_m"],0)
                        self.assertIsNone(r["distance"])
                        self.assertIsNone(r["minutes"])
                        self.assertEqual(r["floor_geometry"][0]["grid"],start)
                        self.assertEqual(r["floor_geometry"][-1]["grid"],end)
                        self.assertTrue(all(len(edge["coordinates"])==2 for edge in r["edges"]))
                        self.assertEqual(r["edges"][0]["coordinates"][0],r["start_point"])
                        self.assertEqual(r["edges"][-1]["coordinates"][-1],r["end_point"])
                        self.assertTrue(all(a["coordinates"][-1]==b["coordinates"][0] for a,b in zip(r["edges"],r["edges"][1:])))
                        self.assertIn("나가기",r["transitions"][0])
                        self.assertIn("들어가기",r["transitions"][-1])
                        paths.append(r["outdoor_distance_m"])
                    self.assertAlmostEqual(*paths)
            self.assertNotIn("named_route",search(db,{"q":"북문에서 CNS센터 7층까지"})["answer"])
            self.assertNotIn("named_route",search(db,{"q":"북문에서 22999호까지"})["answer"])
            clock.now.return_value=datetime(2026,12,6,12,tzinfo=KST)
            r=search(db,{"q":"북문에서 22312호까지"})["answer"]["named_route"]["preview"]
            self.assertNotIn("reference_only",r)
            self.assertEqual(r["floor_geometry"][-1]["floor"],"3F")

    # 현재 위치에서 호실까지 경로 검증
    def test_route_gps_to_floor_room(self):
        with closing(open_database()) as db:
            target = db.execute("SELECT id FROM facilities WHERE room='22312'").fetchone()[0]
            request = dict(mode="gps", consent=True, accuracy=15, latitude=37.2935, longitude=126.9745,
                           kind="facility",id=target,preference="shortest")
            r = route(db,request,when=datetime(2026,12,4,12,tzinfo=KST))
            self.assertIn("22312",r["access_point"]["name"])
            self.assertEqual(r["floor_geometry"][-1]["floor"],"3F")
            self.assertEqual(route(db,request,when=datetime(2026,12,6,12,tzinfo=KST))["node_ids"],r["node_ids"])
            with self.assertRaises(ValueError):
                route(db,dict(request,consent=False))

    # 도면 연결이 없는 건물의 처리 검증
    @patch("backend.navigation.routing.datetime", wraps=datetime)
    def test_plan_route_buildings_and_missing_links(self, clock):
        clock.now.return_value = datetime(2026,12,4,12,tzinfo=KST)
        with closing(open_database()) as db, patch("backend.search.service.ai_status",return_value={"available":True}), patch(
                "backend.search.service.interpret_question",side_effect=OSError):
            cases = [("학생회관 1층에서 3층까지","1F","3F"),("복지회관 지하1층에서 2층","B1","2F"),
                     ("디도 1층에서 5층","1F","5F"),("산학 2층에서 7층","2F","7F"),
                     ("화학관 3층에서 반도체관 4층","3F","4F"),("21동 4층에서 27동 5층 실내로","4F","5F"),
                     ("25동 3층에서 27동 3층 실내로","3F","3F"),("37201호에서 37105호까지","2F","1F"),
                     ("E센터 2층에서 CNS센터 2층까지","2F","2F"),
                     ("36201호에서 37105호까지","2F","1F"),("CNS센터 7층에서 E센터 8층까지","7F","8F"),
                     ("CNS 7층에서 8층","7F","8F"),("31동 지하1층에서 51동 3층","B1","3F")]
            for text,first,last in cases:
                for ai in (False,True):
                    preview=search(db,{"q":text,"use_ai":ai})["answer"]["named_route"]["preview"]
                    self.assertFalse(preview["diagram_only"])
                    self.assertTrue(preview["map_estimated"])
                    self.assertTrue(all(len(edge["coordinates"])==2 for edge in preview["edges"]))
                    self.assertIsNone(preview["distance"])
                    self.assertEqual(preview["outdoor_distance_m"],0)
                    self.assertEqual(preview["floor_geometry"][0]["floor"],first)
                    self.assertEqual(preview["floor_geometry"][-1]["floor"],last)
                    if first==last:
                        self.assertTrue(all(e["kind"]=="corridor" for e in preview["edges"]))
                    if text.startswith("21동"):
                        self.assertEqual([(e["start_floor"],e["end_floor"]) for e in preview["edges"]
                                          if e["kind"]=="bridge"],[("3F","2F")])
            for text in ("E센터 2층에서 CNS센터 7층","E센터 지하1층에서 CNS센터 지하1층","CNS센터 2층에서 7층","CNS 3층에서 5층","의학관 1층에서 2층","400221호에서 400202호"):
                self.assertNotIn("named_route", search(db,{"q":text})["answer"])
            clock.now.return_value=datetime(2026,12,6,12,tzinfo=KST)
            self.assertNotIn("reference_only",search(db,{"q":cases[0][0]})["answer"]["named_route"]["preview"])
            self.assertTrue(route(db,dict(kind="building",mode="named",origin_building_id=15,id=15,
                                          origin_floor="1F",destination_floor="3F",indoor_segment=True))["floor_geometry"])

    # 과학관 실내 연결층 선택 검증
    @patch("backend.navigation.routing.datetime", wraps=datetime)
    def test_science_indoor_route_levels(self, clock):
        clock.now.return_value = datetime(2026, 12, 4, 12, tzinfo=KST)
        with closing(open_database()) as db:
            lengths = {}
            for a in (23,24,28,49,30):
                for b in (23,24,28,49,30):
                    for f in (1,2,3):
                        for g in (1,2,3):
                            if (a,f)==(b,g):
                                continue
                            req = dict(kind="building",mode="named",id=b,origin_building_id=a,
                                       indoor_segment=True,origin_floor=f,destination_floor=g)
                            result = route(db,req)
                            self.assertEqual(result["outdoor_distance_m"],0)
                            self.assertEqual(result["edges"][0]["start_floor"],f"{f}F")
                            self.assertEqual(result["edges"][-1]["end_floor"],f"{g}F")
                            self.assertTrue(result["floor_geometry"])
                            changes = sum(s["kind"]=="stairs" for s in result["edges"])
                            expected = 2 if f==g==1 and {a,b}!={49,30} else abs(f-g)
                            self.assertEqual(changes,expected,req)
                            lengths[a,f,b,g] = result["distance"]
            for (a,f,b,g), length in lengths.items():
                self.assertAlmostEqual(length,lengths[b,g,a,f])
            with patch("backend.search.service.ai_status",return_value={"available":True}), patch(
                    "backend.search.service.interpret_question",side_effect=OSError):
                for q in ("31동 2층에서 62동 2층까지","제1과학관 2층에서 생명공학관 3층까지",
                          "31214호에서 62305호까지","51252B1호에서 61357호까지","61동 2층에서 3층"):
                    for ai in (False,True):
                        answer = search(db,{"q":q,"use_ai":ai})["answer"]
                        path = answer["named_route"]["preview"]
                        self.assertEqual(path["origin"]["floor"],"2F")
                        self.assertEqual(path["access_point"]["floor"],"2F" if "62동 2층" in q else "3F")
                        self.assertFalse(path.get("reference_only"))
            # 51202는 시설 자료에서 2층까지 확인된다. 층이 모순되는 질문은 계속 거부한다.
            partial = search(db, {"q":"51202호에서 61357호까지"})["answer"]["named_route"]["preview"]
            self.assertEqual(partial["floor_only"]["origin"]["floor"], "2층")
            self.assertNotIn("named_route", search(db, {"q":"31동 3층 31214호에서 62동까지"})["answer"])
            clock.now.return_value = datetime(2026,12,6,12,tzinfo=KST)
            self.assertEqual(route(db,req)["outdoor_distance_m"],0)
            answer = search(db,{"q":"31동 2층에서 62동 2층까지"})["answer"]
            self.assertNotIn("reference_only",answer["named_route"]["preview"])
            self.assertNotIn("개방 시간 외",answer["text"])

    # GPS 없이 등록된 접근로 선택 검증
    def test_named_walking_route_uses_a_registered_approach_without_gps(self):
        with closing(open_database()) as db:
            start = db.execute("SELECT id,node_id FROM buildings WHERE building_no='48'").fetchone()
            end = db.execute("SELECT id FROM buildings WHERE building_no='61'").fetchone()[0]
            request = {"kind": "building", "id": end, "mode": "named", "origin_building_id": start["id"]}
            result = route(db, request)
            self.assertIn(result["node_ids"][0], (14002081074,14002081075))
            self.assertIn("출입구", result["origin"]["access_point"])
            self.assertEqual(result["origin"]["id"], start["id"])
            self.assertGreater(result["minutes"], 0)
            self.assertNotIn("gps", result)
            with self.assertRaisesRegex(ValueError, "교내 출발지"):
                route(db, {**request, "origin_building_id": True})

    # 짧은 건물명 질문의 길안내 분류 검증
    def test_ai_walking_recognizes_short_building_questions(self):
        cases = [
            ("디도에서 수성관까지 길안내", "48", "05", "shortest"),
            ("디도에서 25동까지", "48", "25", "shortest"),
            ("학관에서 cns센터 안내", "03", "37", "shortest"),
            ("학관에서 CNS센터까지 안내해 주세요", "03", "37", "shortest"),
            ("디도에서 1과학관까지 길안내", "48", "31", "shortest"),
            ("디도에서 cns 센터", "48", "37", "shortest"),
            ("학생회관에서 디도까지", "03", "48", "shortest"),
            ("성균관대 자연과학캠퍼스 북문에서 삼성학술정보관까지 가장 빠른 도보 경로는 몇 분이고 몇 미터야?",
             "북문", "48", "shortest"),
            ("디도에서 CNS센터까지 우천 경로 알려줘", "48", "37", "rain"),
        ]
        with closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}), \
                patch("backend.search.service.interpret_question", side_effect=OSError) as interpret:
            for question, origin, destination, preference in cases:
                with self.subTest(question=question):
                    result = search(db, {"q": question, "kind": "facility", "use_ai": True})
                    preview = result["answer"]["named_route"]["preview"]
                    start = db.execute("SELECT id FROM buildings WHERE building_no=? OR name=?", (origin, origin)).fetchone()
                    self.assertEqual(preview["origin"]["id"], start["id"])
                    self.assertEqual([p["building_no"] for p in result["places"]], [destination])
                    self.assertEqual(preview["preference"], preference)
                    self.assertGreater(preview["distance"], 0)
                    self.assertEqual(result["analysis"]["fallback_reason"], "provider_unavailable")
            self.assertEqual([call.args[0] for call in interpret.call_args_list], [case[0] for case in cases])

    # 경로 표현 보정과 일반 시설 검색 구분 검증
    def test_route_wording_recovers_facility_classification_but_keeps_facility_queries(self):
        intent = {"scope": "facility", "target": "facility", "keyword": "CNS센터"}
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", return_value=intent)):
            travel = search(db, {"q": "학관에서 CNS센터 안내", "use_ai": True})
            self.assertEqual(travel["analysis"]["route_intent_source"], "rules")
            self.assertGreater(travel["answer"]["named_route"]["preview"]["distance"], 0)
            for question in ("학관에서 CNS센터 화장실 안내", "디도에서 팀플할 수 있는 곳 있어?"):
                result = search(db, {"q": question, "use_ai": True})
                self.assertNotIn("named_route", result["answer"])
            ordinary = search(db, {"q": "학관에서 CNS센터 안내", "use_ai": False})
            self.assertEqual(ordinary["answer"]["named_route"], travel["answer"]["named_route"])

    # 장애 지원 표현의 센터 연결 검증
    def test_disability_support_routes_to_the_sourced_office(self):
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question") as analyze):
            cases = (("장애 지원", "out_of_scope"), ("장애 학생 지원 어디서 받을 수 있어?", "facility"),
                     ("장애 지원 센터", "guide"))
            for question, scope in cases:
                analyze.return_value = {"scope": scope, "target": "general", "keyword": "장애 지원"}
                result = search(db, {"q": question, "use_ai": True})
                self.assertEqual(result["analysis"]["guide"], "disability-support")
                self.assertEqual([place["room"] for place in result["places"]], ["480309"])
                self.assertTrue(result["answer"]["sources"])
            analyze.return_value = {"scope": "facility", "target": "facility", "keyword": "장애인 화장실"}
            result = search(db, {"q": "장애인 화장실", "use_ai": True})
            self.assertNotEqual(result["analysis"].get("guide"), "disability-support")

    # 로컬 규칙에 앞선 AI 경로 해석 검증
    def test_ai_interprets_route_before_local_rules(self):
        question = "CNS센터까지 걸어가고 싶어. 출발은 디도야."
        intent = {"scope": "route", "route": {"origin": "디도", "destination": "CNS센터", "preference": "shortest"}}
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", return_value=intent) as interpret):
            result = search(db, {"q": question, "use_ai": True})
            interpret.assert_called_once_with(question, "facility", ANY)
            self.assertEqual(result["analysis"]["route_intent_source"], "openai")
            self.assertEqual(result["places"][0]["building_no"], "37")
            intent["route"]["destination"] = "학생회관"
            result = search(db, {"q": question, "use_ai": True})
            self.assertEqual(result["places"], [])

    # 실내 안내의 연결층 순서와 근거 검증
    @patch("backend.navigation.routing.datetime", wraps=datetime)
    def test_indoor_guides_show_ordered_floor_connections_and_evidence(self, clock):
        clock.now.return_value = datetime(2026, 12, 4, 12, tzinfo=KST)
        cases = (
            ("23동에서 26동까지 실내로", ["23", "25", "26"], "23동 3층 → 25동 2층 → 26동 2층"),
            ("26동에서 23동으로 연결 통로", ["26", "25", "23"], "26동 2층 → 25동 2층 → 23동 3층"),
            ("21동 23동 실내 통로", ["21", "22", "23"], "21동 3층 → 22동 3층 → 23동 3층"),
            ("25동에서 27동까지 실내로", ["25", "26", "27"], "25동 2층 → 26동 2층 → 27동 2층"),
            ("기초학문관에서 62동까지 실내 통로", ["51", "62"], "51동 3층 → 61동 3층 → 62동 3층"),
            ("61동에서 62동까지 실내로", ["61", "62"], "61동 1층 → 62동 1층"),
            ("31동에서 62동까지 비 안 맞고", ["31", "62"], "31동 3층 → 32동 3층 → 51동 3층 → 61동 3층 → 62동 3층"),
            ("기초학문관에서 제1과학관까지 실내로", ["51","31"], "51동 3층 → 32동 3층 → 31동 3층"),
            ("제1과학관에서 제2과학관까지 실내로", ["31", "32"], "31동 3층 → 32동 3층"),
        )
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", side_effect=OSError) as interpret):
            for question, numbers, description in cases:
                with self.subTest(question=question):
                    result = search(db, {"q": question, "use_ai": True})
                    self.assertEqual(result["analysis"]["source"], "campus-indoor-guide")
                    self.assertEqual([place["building_no"] for place in result["places"]], numbers)
                    self.assertIn(description, result["answer"]["text"])
                    route_preview = result["answer"]["named_route"]["preview"]
                    self.assertEqual(route_preview["route_scope"], "indoor_segment")
                    self.assertEqual(route_preview["outdoor_distance_m"], 0)
            self.assertEqual(interpret.call_count, len(cases))
            bridge = search(db, {"q": "23동 26동 통로"})["answer"]
            self.assertIn("현장 표지에서 확인", bridge["text"])
            self.assertNotIn("개방", bridge["text"])
            self.assertTrue(bridge["sources"])

    # 공학관 후문 검색과 경로 검증
    def test_engineering_rear_entrance_search_and_route(self):
        with closing(open_database()) as db:
            place = search(db, {"q": "23동 후문"})["answer"]
            self.assertIn("23130호", place["text"])
            self.assertIn("pin_point", place)
            east = search(db, {"q": "북문에서 23동 동쪽 후문까지"})["answer"]["named_route"]
            self.assertEqual(east["preview"]["node_ids"][-1],98123003)
            requested = search(db, {"q": "22동에서 25동 뒷문까지"})["answer"]["named_route"]
            self.assertEqual(requested["destination_entrance_id"], 92025001)
            self.assertEqual(requested["preview"]["node_ids"][0], 4658243999)
            requested = search(db, {"q": "22동 남쪽 출입구에서 25동 뒷문까지"})["answer"]["named_route"]
            self.assertEqual(requested["preview"]["node_ids"][0], 4658244003)
            self.assertGreater(requested["preview"]["indoor_distance_m"], 70)
            self.assertTrue(requested["preview"]["floor_geometry"])
            reverse = search(db, {"q": "25동 뒷문에서 21동까지"})["answer"]["named_route"]
            self.assertEqual(reverse["origin_entrance_id"], 92025001)
            self.assertNotIn("destination_entrance_id", reverse)
            self.assertIn(98123003, reverse["preview"]["node_ids"])
            self.assertNotIn(920231004, reverse["preview"]["node_ids"])

    # 산학협력센터 2층 출입구 양방향 경로 검증
    def test_industry_second_floor_entrance_search_and_both_route_directions(self):
        with closing(open_database()) as db:
            point = [37.2960107, 126.9758451]
            place = search(db, {"q": "산학 2층 출입구 어디야?"})["answer"]
            self.assertEqual(place["pin_point"], point)
            arrival = search(db, {"q": "북문에서 산학 2층 출입구까지"})["answer"]["named_route"]["preview"]
            self.assertEqual(arrival["node_ids"][-2:], [14002081081, 14002081080])
            self.assertEqual(arrival["access_point"]["floor"], "2F")
            reverse = search(db, {"q": "85동 2층 출입구에서 북문까지"})["answer"]["named_route"]["preview"]
            self.assertEqual(reverse["node_ids"], arrival["node_ids"][::-1])

    # 공학관 동별 양방향 연결층 검증
    def test_engineering_wings_route_both_directions_on_the_mapped_floor(self):
        with closing(open_database()) as db:
            for wings, floor, middle in ((('21','22','23'), '3F', 92325014), (('25','26','27'), '2F', 92325017)):
                left, center, right = wings
                for start, end in ((left, center), (center, right), (left, right)):
                    with self.subTest(start=start, end=end):
                        forward = search(db, {"q": f"{start}동에서 {end}동까지"})["answer"]["named_route"]["preview"]
                        backward = search(db, {"q": f"{end}동에서 {start}동까지 실내 통로"})["answer"]["named_route"]["preview"]
                        self.assertEqual(forward["route_scope"], "indoor_segment")
                        self.assertEqual(forward["outdoor_distance_m"], 0)
                        self.assertEqual(forward["access_point"]["floor"], floor)
                        self.assertTrue(forward["floor_geometry"])
                        self.assertEqual(forward["node_ids"][::-1], backward["node_ids"])
                        self.assertIn(middle, forward["node_ids"])
                        self.assertTrue(all(edge["kind"] == "corridor" for edge in forward["edges"]))

    # 공학관 우천 시 구름다리와 실내 복도만 사용하는지 검증
    def test_rain_route_between_engineering_complexes_uses_bridge_and_only_indoor_corridors(self):
        question = "21동에서 26동까지 비 안맞고 가는법"
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", return_value={"scope": "route", "route": {
                  "origin": "21동", "destination": "26동", "preference": "rain"}})):
            for use_ai in (False, True):
                with self.subTest(use_ai=use_ai):
                    answer = search(db, {"q": question, "use_ai": use_ai})["answer"]
                    preview = answer["named_route"]["preview"]
                    self.assertEqual(preview["outdoor_distance_m"], 0)
                    self.assertEqual(preview["route_scope"], "indoor_segment")
                    self.assertEqual(preview["access_point"]["floor"], "2F")
                    self.assertEqual(preview["origin"]["access_point"], "21동 3층 중앙 복도")
                    self.assertIn("bridge", {edge["kind"] for edge in preview["edges"]})
                    self.assertEqual([place["id"] for place in answer["references"]], [48, 18, 19, 20, 21])

    # 재확인한 1층 출입구 검증
    def test_rechecked_first_floor_entrances(self):
        with closing(open_database()) as db, patch("backend.navigation.routing.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026,12,4,12,tzinfo=KST)
            for question,node in (("북문에서 27동 우상단 출입구까지",4655225089),
                                  ("디도에서 산학 남서쪽 출입구까지",4650892249),
                                  ("디도에서 32동 동쪽 출입구까지",98132003),
                                  ("디도에서 복지회관 남쪽 출입구까지",98104003)):
                answer = search(db,{"q":question})["answer"]
                self.assertEqual(answer["named_route"]["preview"]["node_ids"][-1],node)
            self.assertIn("27동 북동쪽 출입구",search(db,{"q":"27동 1층 출입구"})["answer"]["text"])
            clock.now.return_value = datetime(2026,12,6,12,tzinfo=KST)
            closed = search(db,{"q":"디도에서 32동 동쪽 출입구까지"})["answer"]
            self.assertEqual(closed["named_route"]["preview"]["node_ids"][-1],98132003)

    # 1층 출입구 양방향 이동 검증
    def test_first_floor_entrance_both_directions(self):
        with closing(open_database()) as db:
            doors = db.execute("SELECT building_id,id,node_id FROM building_entrances WHERE floor='1F' AND access_status IN ('public','scheduled')").fetchall()
            self.assertGreaterEqual(len(set(r[0] for r in doors)), 19)
            when = datetime(2026,12,4,12,tzinfo=KST)
            for owner, entrance, node in doors:
                with self.subTest(entrance=entrance):
                    fields = dict(mode="named", kind="building")
                    a = route(db, dict(fields,origin_building_id=81,id=owner,destination_entrance_id=entrance),when=when)
                    b = route(db, dict(fields,origin_building_id=owner,id=81,origin_entrance_id=entrance),when=when)
                    self.assertEqual((a["node_ids"][-1], b["node_ids"][0]),(node,node))
                    self.assertAlmostEqual(a["distance"], b["distance"])
            req = dict(mode="named",kind="building",origin_building_id=81,id=24)
            sunday = datetime(2026,12,6,12,tzinfo=KST)
            self.assertEqual(route(db,req,when=sunday)["node_ids"],route(db,req,when=when)["node_ids"])
            specified = dict(req,destination_entrance_id=96132002)
            self.assertEqual(route(db,specified,when=sunday)["node_ids"],route(db,specified,when=when)["node_ids"])
            for q, expected in [("E센터 1층 출입구에서 CNS센터 1층 출입구까지",14001993709),
                                ("디도에서 26동 1층 출입구까지",4658244020)]:
                self.assertEqual(search(db,{"q":q})["answer"]["named_route"]["preview"]["node_ids"][-1],expected)

    # 산학협력센터 시설별 접근로 검증
    def test_industry_facilities_keep_the_appropriate_approach(self):
        with closing(open_database()) as db:
            for room, node in (("85261", 14002081080), ("85222", 14002081080)):
                facility = db.execute("SELECT id FROM facilities WHERE room=?", (room,)).fetchone()[0]
                result = route(db, {"mode": "named", "origin_building_id": 81, "kind": "facility", "id": facility})
                self.assertEqual(result["node_ids"][-1], node)
            cafe = db.execute("SELECT id FROM facilities WHERE name='팬도로시' AND building_id=32").fetchone()[0]
            result = route(db, {"mode": "named", "origin_building_id": 81, "kind": "facility", "id": cafe})
            self.assertEqual(result["access_point"]["floor"], "1F")
            self.assertEqual(result["node_ids"][-1], 14002081077)

    # 출입구와 장애인 화장실 유형 검증
    def test_entrance_and_accessible_restroom_use_verified_facility_type(self):
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", return_value={"scope":"route", "route":{
                  "origin":"26동", "destination":"26동", "preference":"shortest"}})):
            entrance = search(db, {"q": "2공 26동에서 수업인데 어디로 들어가?", "use_ai": True})
            self.assertIn("1층", entrance["answer"]["text"])
            self.assertNotIn("named_route", entrance["answer"])
            restroom = search(db, {"q": "장애인 화장실", "use_ai": True})
            self.assertIn("화학관", restroom["answer"]["text"])
            self.assertTrue(restroom["places"])
            self.assertTrue(all(place["kind"] == "building" for place in restroom["places"]))
            rain = search(db, {"q": "현재 우천시 경로 안내 가능해?", "use_ai": True})
            self.assertIn("실외", rain["answer"]["text"])
            self.assertIn("출발", rain["answer"]["text"])

    # 학술정보관 도착 지점과 출입구 안내 검증
    def test_library_arrival_labels_the_approach_and_search_lists_public_gate_information(self):
        with closing(open_database()) as db:
            result = search(db, {"q": "디도 출입구"})
            self.assertEqual(result["analysis"]["source"], "campus-indoor-guide")
            self.assertIn("1층 정문·후문", result["answer"]["text"])
            self.assertIn("지하 1층 열람실 A/B 게이트", result["answer"]["text"])
            self.assertEqual(len(result["answer"]["sources"]), 2)
            start = db.execute("SELECT id FROM buildings WHERE building_no='03'").fetchone()[0]
            end = result["places"][0]["id"]
            preview = route(db, {"mode":"named", "origin_building_id":start, "kind":"building", "id":end})
            self.assertEqual(preview["access_point"]["kind"], "entrance")
            self.assertIn(preview["node_ids"][-1], (14002081074,14002081075))
            self.assertIn("추정",preview["approach_note"])
            for a in (96003001,96003002,96003003):
                for b in (96048001,96048002):
                    for x,y,m,n in [(start,end,a,b),(end,start,b,a)]:
                        path = route(db, {"mode":"named","origin_building_id":x,"kind":"building","id":y,
                                          "origin_entrance_id":m,"destination_entrance_id":n})
                        self.assertEqual(path["access_point"]["id"],n)
                        self.assertGreater(path["distance"],0)
                        self.assertEqual(path["indoor_distance_m"],0)

    # 학습 공간 질문의 학술정보관 안내 검증
    def test_study_questions_use_verified_library_guides(self):
        cases = (
            ("팀플 할만한 곳", "group-study-room", ("솦:공방",), {"480201"}),
            ("같이 과제할 만한 곳 찾아줘", "group-study-room", ("솦:공방",), {"480201"}),
            ("디도에서 컴퓨터 사용가능한 곳", "library-public-pc", ("컴넷", "멀티미디어"), {"480102", "480203"}),
            ("삼성학술정보관에 공용 피씨 있나요?", "library-public-pc", ("컴넷", "멀티미디어"), {"480102", "480203"}),
            ("줌 수업 들을 수 있는 곳", "online-study", ("듣기만", "발언", "확인"), {"48B103"}),
            ("이어폰으로 온라인 강의만 들을 곳", "online-listen", ("개인 노트북", "이어폰"), {"48B103"}),
            ("Zoom 수업에서 마이크 켜고 발표할 곳", "online-speak", ("발언", "확인"), set()),
            ("줌 수업 발언 없이 듣기만 할 곳", "online-listen", ("이어폰",), {"48B103"}),
        )
        with (closing(open_database()) as original, closing(sqlite3.connect(":memory:")) as db,
              patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", side_effect=OSError)):
            original.backup(db)
            db.row_factory = sqlite3.Row
            install_campus_guides(db)
            for use_ai in (False, True):
                for question, guide, words, rooms in cases:
                    with self.subTest(question=question, use_ai=use_ai):
                        result = search(db, {"q": question, "kind": "facility", "use_ai": use_ai})
                        self.assertEqual(result["analysis"].get("guide"), guide)
                        for word in words:
                            self.assertIn(word, result["answer"]["text"])
                        self.assertEqual({p["room"] for p in result["places"]}, rooms)
                        self.assertTrue(result["answer"]["sources"])
                for question in ("학관에서 줌 수업 들을 곳", "중앙학술정보관 컴퓨터 쓸 곳",
                                 "줌 앱 설치하는 방법", "디도 말고 컴퓨터 쓸 곳"):
                    result = search(db, {"q": question, "kind": "facility", "use_ai": use_ai})
                    self.assertNotIn(result["analysis"].get("guide"),
                                     {"online-study", "online-listen", "online-speak", "library-public-pc"})

    # 도서관 투어와 검색 정보 일치 검증
    def test_library_tour_and_search_share_sourced_information(self):
        with (closing(open_database()) as original, closing(sqlite3.connect(":memory:")) as db,
              patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question",
                    return_value={"scope": "facility", "target": "building", "keyword": "삼성학술정보관"})):
            original.backup(db)
            db.row_factory = sqlite3.Row
            install_campus_guides(db)
            for use_ai in (False, True):
                for question, terms in (
                        ("디도 층별 시설 알려줘", ("컴넷", "북라운지", "시네마룸", "대출")),
                        ("컴넷 위치", ("삼성학술정보관 1층", "좌석배정")),
                        ("북라운지 책 어디서 반납해?", ("1층", "북라운지")),
                        ("디도 영화 어디서 봐?", ("2층", "시네마룸")),
                        ("디도 셀프 스튜디오 예약", ("공간예약", "셀프 스튜디오")),
                        ("디도에서 책 대출 어디서 해?", ("3층", "자동")),
                        ("디도 열람실 좌석 어떻게 잡아?", ("열람실", "좌석배정"))):
                    with self.subTest(question=question, use_ai=use_ai):
                        result = search(db, {"q": question, "kind": "facility", "use_ai": use_ai})
                        self.assertTrue(result["places"], result["answer"]["text"])
                        self.assertTrue(all(term in result["answer"]["text"] for term in terms), result["answer"]["text"])
                        self.assertTrue(any("articleNo=117619" in source["url"] for source in result["answer"]["sources"]))
                for question in ("삼성학술정보관 스터디룸 4-3 예약했어요. 호실 알려주세요.", "디도 스터디 룸 4–3 위치"):
                    result = search(db, {"q": question, "kind": "facility", "use_ai": use_ai})
                    self.assertEqual([place["room"] for place in result["places"]], ["480407"])
                missing = search(db, {"q": "디도 스터디룸 4-9 어디야?", "kind": "facility", "use_ai": use_ai})
                self.assertFalse(missing["places"])
                self.assertIn("등록된 호실을 찾지 못했습니다", missing["answer"]["text"])
                elsewhere = search(db, {"q": "CNS센터 스터디룸 4-3 위치", "kind": "facility", "use_ai": use_ai})
                self.assertNotIn("480407", elsewhere["answer"]["text"])
            library = next(stop for stop in tour(db)["places"] if stop["building_no"] == "48")
            self.assertIn("articleNo=117619", library["tour_source"]["url"])
            self.assertTrue(any("시네마룸" in entry["text"] for entry in library["tour_highlights"]))
            self.assertTrue(any("자동" in entry["text"] for entry in library["tour_highlights"]))

    # 위치 검증 후 강수 자동 반영 검증
    def test_route_automatically_uses_rainfall_after_gps_validation(self):
        params = {"kind": "building", "id": 48, "mode": "gps", "consent": True, "preference": "auto",
                  "latitude": 37.293872, "longitude": 126.97355, "accuracy": 15}
        with closing(open_database()) as db, patch("backend.navigation.routes.campus_rain") as weather:
            with self.assertRaises(ValueError):
                route(db, {**params, "consent": False})
            weather.assert_not_called()
            for sample, expected in (("rain", "rain"), ("dry", "shortest"), ("unavailable", "shortest")):
                weather.return_value = sample
                result = route(db, params)
                self.assertEqual((result["weather"], result["preference"]), (sample, expected))
                self.assertTrue(result["edges"])

    # OSM 실외 접근 경로의 도달 가능성 검사
    def test_osm_outdoor_approaches_are_reachable(self):
        origin = {"kind": "building", "mode": "gps", "consent": True,
                  "latitude": 37.294928, "longitude": 126.974766, "accuracy": 12}
        with closing(open_database()) as db:
            for name, node in (("대운동장", 4658644962), ("전자현미경동", 14006222056)):
                identifier, = db.execute("SELECT id FROM buildings WHERE name=?", (name,)).fetchone()
                for preference in ("shortest", "rain"):
                    with self.subTest(name=name, preference=preference):
                        result = route(db, {**origin, "id": identifier, "preference": preference})
                        self.assertEqual(result["node_ids"][-1], node)
                        self.assertEqual(result["access_point"]["kind"], "entrance" if name == "전자현미경동" else "outdoor_approach")
                        self.assertGreater(result["outdoor_distance_m"], 0)

    # 재검토한 보행로 경로 검증
    def test_walkway_review_routes(self):
        with closing(open_database()) as db:
            edges = {frozenset(row) for row in db.execute("SELECT start_node,end_node FROM edges")}
            self.assertNotIn(frozenset((4650892249,14002081077)),edges)
            for a,b in ((4650892254,4650892249),(14002081077,1076972658),(4658243999,4658244000)):
                self.assertIn(frozenset((a,b)),edges)
            for query in ("북문에서 지관 북동쪽 출입구까지","지관 북동쪽 출입구에서 북문까지"):
                r = search(db,{"q":query})["answer"]["named_route"]["preview"]
                self.assertTrue({98295001,98295002,98295003} <= set(r["node_ids"]))
                self.assertIn("화산로163번길",r["approach_note"])
                self.assertLess(r["distance"],220)
            for name in ("21동 동쪽","51동 남쪽","61동 남쪽"):
                r = route(db,{"mode":"named","origin_building_id":81,"kind":"building",
                              "id":{"21":48,"51":28,"61":49}[name[:2]],
                              "destination_entrance_id":{"21":96121003,"51":96151001,"61":96161001}[name[:2]]},
                          when=datetime(2026,12,4,12,tzinfo=KST))
                self.assertIn("건물 아래",r["approach_note"])

    # 동쪽 보행로 GPS 경로 검증
    def test_east_lane_gps_route(self):
        with closing(open_database()) as db:
            for node in (4658644945,4658644946):
                lat,lon = db.execute("SELECT latitude,longitude FROM nodes WHERE id=?",(node,)).fetchone()
                result = route(db,dict(mode="gps",consent=True,kind="building",id=37,
                                       latitude=lat,longitude=lon,accuracy=12))
                self.assertEqual(result["node_ids"][0],node)
                self.assertIn(3954415735,result["node_ids"])
                self.assertIn("울타리",result["approach_note"])

    # 지관 전면 출입구 검증
    def test_jigwan_front_entrance(self):
        with closing(open_database()) as db:
            for query,idx in (("북문에서 지관까지 길안내",-1),("북문에서 지관 정문까지",-1),
                              ("지관 남서쪽 출입구에서 북문까지",0),("지관 전면 출입구에서 북문까지",0)):
                with self.subTest(question=query):
                    r = search(db,{"q":query})["answer"]["named_route"]["preview"]
                    self.assertEqual(r["node_ids"][idx],14008519099)
                    self.assertIn(4658644920,r["node_ids"])
                    self.assertNotIn(4658644921,r["node_ids"])
                    self.assertNotIn(98295003,r["node_ids"])
                    self.assertIn("서부로2126번길",r["approach_note"])
                    self.assertLess(r["distance"],196)
            for q in ("지관 전면 출입구","지관 정문","95동 앞문"):
                text = search(db,{"q":q})["answer"]["text"]
                self.assertIn("지관 전면 출입구",text)
                self.assertNotIn("북동쪽",text)

    # 거리뷰로 확인한 문 검증
    def test_roadview_entrances(self):
        from data.plan_entrances import ROADVIEWS, USER_CONFIRMED
        self.assertTrue({98104003,98132003} <= USER_CONFIRMED)
        with closing(open_database()) as db:
            rows = db.execute("SELECT node_id,name FROM building_entrances WHERE floor IS NULL AND access_status='public'").fetchall()
            self.assertTrue(ROADVIEWS.keys() <= {r[0] for r in rows})
            for node,name in rows:
                if node not in ROADVIEWS:
                    continue
                with self.subTest(name=name):
                    self.assertIn(name,search(db,{"q":name})["answer"]["text"])
                    for q,index in (("북문에서 "+name+"까지",-1),(name+"에서 북문까지",0)):
                        preview = search(db,{"q":q})["answer"]["named_route"]["preview"]
                        self.assertEqual(preview["node_ids"][index],node)
                        self.assertIn("연결 층",preview["approach_note"])
            for wing,node in (("A",14002090608),("B",14002090609)):
                q = f"북문에서 신관 {wing}동까지 길안내"
                self.assertEqual(search(db,{"q":q})["answer"]["named_route"]["preview"]["node_ids"][-1],node)
                info = search(db,{"q":f"신관 {wing}동 출입구"})["answer"]["text"]
                self.assertIn(wing+"동",info)
                self.assertNotIn(("B" if wing=="A" else "A")+"동",info)
            for q in ("북문에서 신관 A동 남쪽 출입구까지",):
                self.assertNotIn("preview",search(db,{"q":q})["answer"].get("named_route",{}))

    # 캠퍼스 경계와 보행 노드 연결 한도 검증
    def test_route_boundary_and_walkway_snap_limits(self):
        params = {"kind":"building", "id":48, "mode":"gps", "consent":True,
                  "latitude":37.293872, "longitude":126.97355, "accuracy":80}
        with closing(open_database()) as db:
            start = route(db, params)["start_point"]
            snap_distance = 90
            with (patch("backend.navigation.routes.boundary_offset", return_value=45) as boundary,
                  patch("backend.navigation.routes.distance", side_effect=lambda _origin, point: snap_distance if point == start else 150)):
                self.assertEqual(route(db, params)["gps"]["snap_distance_m"], 90)
                snap_distance = 91
                with self.assertRaisesRegex(ValueError, "가까운 교내 보행로"):
                    route(db, params)
                snap_distance = 90
                boundary.return_value = 46
                with self.assertRaisesRegex(ValueError, "캠퍼스 안이나 가까운 곳"):
                    route(db, params)
                boundary.return_value = 15
                self.assertTrue(route(db, {**params, "accuracy":1})["node_ids"])
                boundary.return_value = 16
                with self.assertRaisesRegex(ValueError, "캠퍼스 안이나 가까운 곳"):
                    route(db, {**params, "accuracy":1})

    # 위치 동의와 캠퍼스 범위 검사
    def test_route_requires_consent_and_locates_campus(self):
        params = {"kind":"building","id":48,"mode":"gps","consent":True,
                  "latitude":37.293872,"longitude":126.97355,"accuracy":15}
        with closing(open_database()) as db:
            result = route(db, params)
            self.assertGreater(result["distance"],0)
            self.assertEqual(result["distance"],result["indoor_distance_m"] + result["outdoor_distance_m"])
            self.assertEqual(result["start_point"], result["edges"][0]["coordinates"][0])
            self.assertEqual(result["end_point"], result["edges"][-1]["coordinates"][-1])
            self.assertEqual(result["start_point"], result["guidance"][0]["coordinates"][0])
            self.assertEqual(result["end_point"], result["guidance"][-1]["coordinates"][-1])
            with self.assertRaises(ValueError):
                route(db, {**params,"consent":False})
            with self.assertRaises(ValueError):
                route(db, {**params,"latitude":37.5})
            with self.assertRaises(ValueError):
                route(db, {**params,"accuracy":81})
