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

    def test_new_store_menus_hours_and_names(self):
        for rid, name, count in [(419,"사루야",9),(420,"파치",24),(421,"더 브로",1),
                                 (422,"다또케이크",8),(423,"1972재개발구역",46),
                                 (424,"포케올데이",60),(425,"츄플러스",24),(426,"르비밀크 행궁",35)]:
            for suffix in (" 메뉴 가격", " 영업시간"):
                with self.subTest(query=name+suffix):
                    result = search(self.db, dict(q=name+suffix, kind="restaurant"))
                    place, = result["places"]
                    self.assertEqual(place["id"], rid)
                    self.assertEqual(len(place["menus"]), count)
                    self.assertTrue(all(m["price"] > 0 for m in place["menus"]))
                    self.assertIn("partner", place)
                    if suffix == " 영업시간":
                        self.assertIn(place["operating_hours"], result["answer"]["text"])
        self.assertIn("25,000원부터", search(self.db, dict(q="사루야 메뉴"))["answer"]["text"])

    def test_store_hours_and_location(self):
        from datetime import datetime
        from restaurant_hours import active_hours, registered_hours
        stores = {p["id"]:p for p in restaurant_places(self.db)}
        hours = lambda rid: stores[rid]["operating_hours"]
        self.assertAlmostEqual(stores[419]["latitude"],37.297778554)
        self.assertAlmostEqual(stores[419]["longitude"],126.968995083)
        self.assertTrue(active_hours(hours(419), datetime(2026,12,9,0,30)))
        self.assertFalse(active_hours(hours(419), datetime(2026,12,9,19)))
        self.assertFalse(active_hours(hours(420), datetime(2026,12,12,12)))
        self.assertIsNone(registered_hours(hours(421),datetime(2026,12,11).date()))
        self.assertIsNone(registered_hours(hours(422),datetime(2026,12,7).date()))
        self.assertTrue(active_hours(hours(423), datetime(2026,12,11,2,30)))
        self.assertFalse(active_hours(hours(424), datetime(2026,12,12,20,30)))
        self.assertTrue(active_hours(hours(425), datetime(2026,12,12,10,30)))
        self.assertFalse(active_hours(hours(426), datetime(2026,12,11,20,15)))
