import unittest
from unittest.mock import patch

from visitor_repository import open_database, restaurant_places
from visitor_service import search


class PartnerTests(unittest.TestCase):
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)

    def test_all_offers_and_conditions(self):
        partners = [p for p in restaurant_places(self.db) if p.get("partner")]
        self.assertEqual(len(partners), 35)
        for p in partners:
            offer = p["partner"]
            with self.subTest(label=offer["label"]):
                result = search(self.db, dict(q=offer["label"]+" 제휴 혜택"))
                self.assertEqual([v["id"] for v in result["places"]], [p["id"]])
                for key in ("benefit", "conditions", "warning"):
                    self.assertIn(offer[key], result["answer"]["text"])

    @patch("visitor_service.ai_status", return_value={"available": True})
    @patch("visitor_service.interpret_question", return_value={"scope":"restaurant","catalog":{"operation":"partner"}})
    def test_partner_filters(self, interpret, status):
        for ai in (False, True):
            for q, count in (("총학 제휴 업체",35), ("제휴 카페",7), ("10% 할인",11),
                             ("더리터24 제휴",0), ("행궁 제휴 업체",2), ("스꾸패스",35),
                             ("포케올데이 혜택",1), ("스타벅스 제휴",0)):
                with self.subTest(q=q, ai=ai):
                    result = search(self.db, dict(q=q, use_ai=ai, kind="restaurant" if ai else "facility"))
                    self.assertEqual(len(result["places"]), count)
                    self.assertEqual(result["query"]["kind"], "restaurant")
                    self.assertTrue(all(p.get("partner") for p in result["places"]))
        self.assertEqual(interpret.call_count, 8)
