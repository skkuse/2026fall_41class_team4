"""Regression checks requiring only the public DB and no provider credentials."""
from contextlib import closing
import unittest
from unittest.mock import patch

from backend.search.service import search
from backend.storage.repository import open_database


class SearchConstraintTests(unittest.TestCase):
    # 잘못된 모델 해석에도 매장과 교내 범위 유지 검증
    def test_store_and_campus_scope_with_misleading_intent(self):
        intent = dict(scope="restaurant", keyword="냉소바", target="menu", max_price=None,
                      limit_minutes=None, dining_minutes=None, legs=None,
                      catalog=dict(operation="menu", scope="all", category="", dish="냉소바",
                                   limit=None, minute=None, weekdays=[], landmark=""))
        with (closing(open_database()) as db,
              patch("backend.search.service.ai_status", return_value={"available":True}),
              patch("backend.search.service.interpret_question", return_value=intent),
              patch("backend.search.service.compose_answer", side_effect=lambda result, enabled: result)):
            # 범위 조건 검색 실행
            def ask(q):
                return search(db, {"kind":"restaurant", "q":q, "use_ai":True})
            result = ask("백소정 수원천천점에서 냉소바 파는지 메뉴와 주소 같이 확인해 줄래?")
            self.assertEqual([p["name"] for p in result["places"]], ["백소정 수원천천점"])
            self.assertIn(result["places"][0]["address"], result["answer"]["text"])
            intent.update(keyword="뉴욕버거세트", max_price=10000)
            q = "뉴욕버거 세트가 만 원 이하인 가까운 매장 어디야?"
            self.assertIn("교내", ask(q)["answer"]["text"])
            self.assertFalse(ask("교외 "+q)["places"])

    # 명시한 식사 조건과 비교 표현 검증
    def test_explicit_meal_constraints_and_comparison(self):
        with closing(open_database()) as db:
            # 식사 질문 실행
            def meal(q):
                return search(db, {"kind":"restaurant", "q":q})
            impossible = meal("왕복 1분 안에 식사 20분까지 마칠 수 있는 만 원 이하 국수집 있어?")
            self.assertFalse(impossible["places"])
            self.assertIn("20분", impossible["answer"]["text"])
            self.assertEqual(meal("왕복 한 시간 반 안에 국수 먹고 올 수 있어? 식사에는 25분 쓸 거야.")["analysis"]["meal"],
                             {"limit_minutes":90, "legs":2, "dining_minutes":25})
            self.assertEqual(meal("만 원 미만 치킨 대신 순살닭강정 1만 5천 원까지 올리면 어디 가능해?")["query"]["max_price"], 15000)
            self.assertFalse(meal("톳덮밥 파는 곳 있나요? 메뉴 이름이 그렇게 등록된 곳")["places"])
            place = search(db, {"q":"26동 여학생 휴게실이 남학생 휴게실과 같은 층인가요? 정확한 층 알려주세요."})["places"][0]
            self.assertEqual((place["name"], place["floor"]), ("여학생휴게실","B1"))

    # 잘못된 개수 입력 시 예산 보존 검증
    def test_invalid_optional_count_preserves_budget(self):
        from backend.ai.intent import interpret_question
        response = dict(action="get_statistics", building="", route=None, target="menu", keyword="김밥", max_price=5000,
                        dining_minutes=None, legs=None, limit_minutes=None,
                        catalog=dict(operation="budget", scope="all", category="", dish="김밥",
                                     limit=5000, minute=None, weekdays=[], landmark=""))
        with (patch("backend.ai.intent.read_ai_config", return_value=object()),
              patch("backend.ai.intent.send_responses", return_value=b"{}"),
              patch("backend.ai.intent.response_conditions", return_value=response)):
            intent = interpret_question("5천원 이하 김밥", "restaurant")
            self.assertIsNone(intent["catalog"])
            self.assertEqual(intent["max_price"], 5000)

    # 재시도 시 전체 제한 시간 공유 검증
    def test_retry_uses_one_deadline(self):
        from backend.ai.intent import interpret_question
        response = dict(action="recommend_restaurant", building="", target="meal", keyword="", max_price=8000,
                        dining_minutes=20, limit_minutes=55, legs=2, catalog=None, route=None)
        with (patch("backend.ai.intent.read_ai_config", return_value=object()),
              patch("backend.ai.intent.send_responses", return_value=b"{}") as send,
              patch("backend.ai.intent.response_conditions", side_effect=[{}, response])):
            self.assertEqual(interpret_question("왕복 55분 안에 먹을 곳", "facility"), {**response, "scope":"restaurant"})
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[0].args[-1], send.call_args_list[1].args[-1])

    # 복합 원화 표현 해석 검증
    def test_compound_won(self):
        from backend.search.terms import normalize_menu_prices
        self.assertEqual(normalize_menu_prices("팔천오백 원 이하"), "8500원 이하")
        self.assertEqual(normalize_menu_prices("1만 2천 5백 원 미만"), "12500원 미만")
        with closing(open_database()) as db:
            r = search(db, {"kind":"restaurant","q":"초코라떼 3천5백 원 이하인 카페"})
            self.assertEqual(r["query"]["max_price"], 3500)
            self.assertTrue(r["places"])
            self.assertTrue(all(m["price"] <= 3500 for p in r["places"] for m in p["matching_menu"]))

    # 호실·투어·식사 문장 구별 검증
    def test_room_tour_and_meal_language(self):
        with closing(open_database()) as db:
            # 유형별 질문 실행
            def ask(text, kind="facility"):
                return search(db, {"kind":kind, "q":text})
            self.assertEqual(ask("32112B라고 들었는데 32112 뒤에 B 붙는 곳")["places"][0]["room"], "32112B")
            self.assertIn("캠퍼스 투어 순서", ask("캠퍼스 투어 순서")["answer"]["text"])
            self.assertIn("킹고-M", ask("도서관에서 모바일 학생증은 어느 앱으로 써요?")["answer"]["text"])
            self.assertEqual(ask("셔틀 말고 도보로 서문으로 갈 때 출입구는?")["places"][0]["building_no"], "19")
            result = ask("12분밖에 없는데 밥 먹고 올 수 있어? 먹는 데만 15분 필요해.", "restaurant")
            self.assertEqual(result["analysis"]["meal"]["dining_minutes"], 15)
            self.assertFalse(result["places"])

    # 한글 금액 경계값 검증
    def test_korean_won_boundaries(self):
        from backend.search.terms import normalize_menu_prices
        from backend.search.query import parse_menu_budget
        for phrase, amount in [("만이천", 12000), ("만 이천", 12000), ("일만 이천", 12000),
                               ("1만이천", 12000), ("만2천", 12000), ("1만2,000", 12000),
                               ("십이만 삼천사백오십육", 123456), ("이만 오천", 25000),
                               ("오천오백", 5500), ("삼천오백", 3500), ("1.2만", 12000)]:
            for suffix in ("이내", "까지", "이하", "미만", "아래"):
                with self.subTest(phrase=phrase, suffix=suffix):
                    _, limit = parse_menu_budget(normalize_menu_prices(f"{phrase} 원 {suffix}"))
                    self.assertEqual(limit, amount - int(suffix in ("미만","아래")))
        self.assertEqual(normalize_menu_prices("21동에서 26동까지 15분"), "21동에서 26동까지 15분")

    # 모델 반올림보다 사용자가 말한 금액 우선 검증
    def test_spoken_budget_overrides_model_rounding(self):
        intent = dict(scope="restaurant", target="menu", keyword="토마토파스타",
                      max_price=11999, dining_minutes=15, legs=2, limit_minutes=45)
        with (closing(open_database()) as db,
              patch("backend.search.service.ai_status", return_value={"available":True}),
              patch("backend.search.service.interpret_question",return_value=intent),
              patch("backend.search.service.compose_answer",side_effect=lambda result, enabled:result)):
            for ai in (False, True):
                for suffix, expected in [("까지",12000), ("이내",12000), ("미만",11999)]:
                    q = f"왕복 45분 안에 토마토파스타 먹을 곳, 식사 15분, 만이천 원{suffix}"
                    r = search(db, dict(q=q,kind="restaurant",use_ai=ai))
                    self.assertEqual(r["query"]["max_price"],expected)
                    self.assertEqual(r["analysis"]["meal"],dict(limit_minutes=45,legs=2,dining_minutes=15))
                    self.assertTrue(r["places"])
                    self.assertTrue(all(m["price"] <= expected for p in r["places"] for m in p["matching_menu"]))
