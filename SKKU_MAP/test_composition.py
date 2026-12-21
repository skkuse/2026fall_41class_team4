"""AI가 문장을 생성해도 검색 근거와 지도 연결은 유지한다."""
import unittest
from unittest.mock import patch

from backend.ai.client import AIUnavailable
from backend.search import composition
from backend.storage.repository import open_database, get_place


class CompositionTests(unittest.TestCase):
    def setUp(self):
        db = open_database()
        self.addCleanup(db.close)
        self.place = get_place(db, "restaurant", 285)
        self.result = dict(match_type="exact", analysis={"action": "search_restaurant"},
                           places=[self.place], answer=dict(text="바게트 2,000원", references=[
                               dict(kind="restaurant", id=self.place["id"])]))
        self.write = self.enterContext(patch.object(composition, "generate_answer"))

    def test_date(self):
        self.write.return_value = "함께 식사하신다면 몽키키친의 2인세트가 좋아요."
        result = composition.compose_answer(self.result, "몽키키친 데이트 어때?")
        facts = self.write.call_args.args[1]
        self.assertEqual(facts["stores"][0]["name"], "몽키키친")
        self.assertNotIn("바게트", str(facts))
        self.assertNotIn("latitude", str(facts))
        self.assertIn("2인세트", str(facts))
        self.assertEqual(result["answer"]["text"], self.write.return_value)
        self.assertEqual(result["answer"]["references"], [{"kind":"restaurant", "id":285}])

    def test_free_form_and_price_validation(self):
        stores = [dict(name="한식당", menus=["비빔밥 7,000원"]),
                  dict(name="양식당", menus=["파스타 9,000원"])]
        self.assertTrue(composition.valid_stores("한식은 한식당, 파스타는 양식당이 좋아요.", stores, []))
        self.assertFalse(composition.valid_stores("한식당은 9,000원입니다. 양식당은 7,000원입니다.", stores, []))
        self.assertFalse(composition.valid_stores("다른 곳과 양식당을 추천해요.", stores, []))

    def test_lowest_and_budget(self):
        for q, expected, excluded in [("가장 저렴한 메뉴", "2,000원", "25,800원"),
                                      ("둘이 3만원", "25,800원", "2,000원")]:
            facts = composition.restaurant_facts(self.place, q, True)
            self.assertIn(expected, str(facts))
            self.assertNotIn(excluded, str(facts))

    def test_failed_generation(self):
        self.write.side_effect = AIUnavailable("timeout")
        answer = composition.compose_answer(self.result, "몽키키친 데이트 어때?")["answer"]
        self.assertIn("몽키키친", answer["text"])
        self.assertNotIn("바게트", answer["text"])

    def test_reject_unknown_prices_and_missing_store(self):
        self.result["analysis"]["action"] = "get_menu"
        for invalid in ["몽키키친은 500원이에요.", "다른 식당을 추천해요.", None]:
            self.write.return_value = invalid
            result = composition.compose_answer(self.result, "바게트 가격")
            self.assertEqual(result["analysis"]["answer_review"], "fallback")
            self.assertEqual(result["answer"]["text"], "바게트 2,000원")

    def test_exact_menu_without_label(self):
        self.result["analysis"]["action"] = "get_menu"
        self.write.return_value = "바게트 (3개) 2,000원"
        result = composition.compose_answer(self.result, "가장 저렴한 메뉴")
        self.assertEqual(result["answer"]["text"], "바게트 (3개) 2,000원")

    def test_skip_private_and_empty(self):
        composition.compose_answer(self.result, "test@example.com")
        self.result["match_type"] = "empty"
        composition.compose_answer(self.result, "데이트")
        self.write.assert_not_called()
