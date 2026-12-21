import unittest
from unittest.mock import patch
from backend.storage.repository import open_database
from backend.search.service import search


class FacilityIntentTests(unittest.TestCase):
    # 테스트용 조회 환경 준비
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)

    # 시설 검색 질문 실행
    def ask(self, q, origin, dest, kind="facility"):
        intent = dict(scope="route", target="building", keyword=origin, catalog=None,
                      route=dict(origin=origin, destination=dest, preference="shortest"),
                      limit_minutes=None, dining_minutes=None, legs=None, max_price=None)
        with (patch("backend.search.service.ai_status", return_value={"available":True}),
              patch("backend.search.service.interpret_question", return_value=intent),
              patch("backend.search.service.compose_answer", side_effect=lambda result,enabled:result)):
            return search(self.db, dict(q=q,kind=kind,use_ai=True))

    # 모델이 길안내로 잘못 판단한 건물 내 시설 검색 검증
    def test_in_building_even_when_model_proposes_route(self):
        cases = [
            ("기계공학부 학생회실이 지하인지 지상인지 모르겠어요. 제1공학관 22동에서 찾아주세요.", "22동", "기계공학부 학생회실", "22010A"),
            ("22동에서 기계공학부 학생회실 찾아줘", "22동", "기계공학부 학생회실", "22010A"),
            ("신소재공학부 학생회실은 26동에서 몇 층이야?", "26동", "신소재공학부 학생회실", "26101"),
            ("수성관에서 스포츠과학대학 학생회실 찾아줘", "수성관", "학생회실", "05112"),
            ("26동에서 여학생 휴게실 찾아줘", "26동", "여학생 휴게실", "26B04"),
            ("소프트로보틱스연구실은 22동에서 방 번호가 뭐야?", "22동", "소프트로보틱스연구실", "22104B"),
        ]
        for q,origin,target,room in cases:
            with self.subTest(q=q):
                result = self.ask(q,origin,target,"restaurant")
                self.assertEqual(result["query"]["kind"],"facility")
                self.assertEqual(result["places"][0]["room"],room)
                self.assertIn(room,result["answer"]["text"])
                self.assertNotIn("named_route",result["answer"])

    # 일반 호실의 노출 범위 검증
    def test_generic_room_is_only_listed_for_broad_queries(self):
        q = "제1공학관 22동에서 기계공학부 학생회실 찾아줘"
        for result in (self.ask(q, "22동", "학생회실"), search(self.db, {"q": q})):
            self.assertEqual([p["room"] for p in result["places"]], ["22010A"])
            self.assertNotIn("22222",result["answer"]["text"])
        rooms = {p["room"] for p in search(self.db, {"q":"22동에서 학생회실 찾아줘"})["places"]}
        self.assertTrue({"22010A","22222"} <= rooms)

    # 시설명 일부만 입력한 검색 검증
    def test_partial_name(self):
        result = self.ask("디도에서 열람실 찾아줘","디도","열람실")
        self.assertTrue(result["places"])
        self.assertEqual(result["places"][0]["building_no"],"48")
        self.assertIn("열람실",result["places"][0]["name"])

    # 실제 길안내 표현 분류 검증
    def test_actual_routes(self):
        for q,start,end in [("학관에서 CNS센터 안내","학관","CNS센터"),
                            ("디도에서 25동까지","디도","25동"),
                            ("디도에서 수성관까지 길안내","디도","수성관")]:
            with self.subTest(q=q):
                self.assertIn("named_route",self.ask(q,start,end)["answer"])
