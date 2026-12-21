import unittest
from unittest.mock import patch

from backend.ai.intent import validate_intent
from backend.search import service
from backend.storage.repository import open_database


class CategorySearchTests(unittest.TestCase):
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(service, "ai_status", return_value={"available": True}))
        self.intent = dict(action="recommend_restaurant", building="", target="general", keyword="", max_price=None,
                           dining_minutes=None, limit_minutes=None, legs=None, route=None, catalog=None)

    def test_model_sees_current_database_and_selects_multiple_categories(self):
        choices = ["맥주,호프", "바(BAR)"]
        with (patch("backend.ai.intent.read_ai_config", return_value=object()),
              patch("backend.ai.intent.send_responses", return_value=b"{}") as send,
              patch("backend.ai.intent.response_conditions", return_value=dict(self.intent, categories=choices))):
            result = service.search(self.db, dict(q="친구들과 한잔하기 좋은 곳", kind="facility", use_ai=True))
        schema = send.call_args_list[0].args[0]["text"]["format"]["schema"]
        allowed = schema["properties"]["categories"]["items"]["enum"]
        self.assertEqual(set(allowed), {r[0] for r in self.db.execute("SELECT category FROM restaurants")})
        self.assertEqual(result["analysis"]["source"], "openai")
        self.assertEqual({p["category"] for p in result["places"]}, set(choices))
        self.assertEqual(len(result["answer"]["references"]), 2)
        self.assertNotIn("등록 가격", result["answer"]["text"])

    def test_invalid_categories(self):
        for values in [["미등록업종"], "카페", ["카페"] * 9]:
            with self.assertRaises(ValueError):
                validate_intent(dict(self.intent, categories=values), "추천", ("카페",))

    def test_offline_and_provider_failure(self):
        with patch.object(service, "interpret_question", side_effect=OSError):
            for question, ai in [("술 마실곳 추천", False), ("술 한잔하고 싶어", False),
                                 ("술 마실 곳 추천", True), ("2차 갈 만한 곳", True)]:
                with self.subTest(question=question):
                    result = service.search(self.db, dict(q=question, kind="facility", use_ai=ai))
                    self.assertEqual(result["query"]["kind"], "restaurant")
                    self.assertEqual({p["category"] for p in result["places"]},
                                     {"요리주점", "전통,민속주점", "맥주,호프", "이자카야", "포장마차", "바(BAR)"})
                    if ai:
                        self.assertEqual(result["analysis"]["fallback_reason"], "provider_unavailable")

    def test_category_filter_and_named_store(self):
        result = service.search(self.db, dict(q="술집 추천", kind="restaurant", category="이자카야"))
        self.assertEqual({p["category"] for p in result["places"]}, {"이자카야"})
        named = service.search(self.db, dict(q="아무술집 성대직영점", kind="restaurant"))
        self.assertEqual([p["name"] for p in named["places"]], ["아무술집 성대직영점"])
