import unittest
from unittest.mock import patch

from backend.storage.repository import open_database, restaurant_places
from backend.search.service import search


class PartnerTests(unittest.TestCase):
    # 제휴 데이터 테스트 준비
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)

    # 혜택과 유의사항 누락 검사
    def test_all_offers_and_conditions(self):
        partners = [p for p in restaurant_places(self.db) if p.get("partner")]
        self.assertEqual(len(partners), 33)
        for p in partners:
            offer = p["partner"]
            with self.subTest(label=offer["label"]):
                result = search(self.db, dict(q=offer["label"]+" 제휴 혜택"))
                self.assertEqual([v["id"] for v in result["places"]], [p["id"]])
                for key in ("benefit", "conditions", "warning"):
                    self.assertIn(offer[key], result["answer"]["text"])

    # 제휴 조건별 필터 검증
    @patch("backend.search.service.ai_status", return_value={"available": True})
    @patch("backend.search.service.interpret_question", return_value={"scope":"restaurant","catalog":{"operation":"partner"}})
    def test_partner_filters(self, interpret, status):
        for ai in (False, True):
            for q, count in (("총학 제휴 업체",33), ("제휴 카페",6), ("10% 할인",10),
                             ("더리터24 제휴",0), ("행궁 제휴 업체",0), ("스꾸패스",33),
                             ("포케올데이 혜택",1), ("스타벅스 제휴",0)):
                with self.subTest(q=q, ai=ai):
                    result = search(self.db, dict(q=q, use_ai=ai, kind="restaurant" if ai else "facility"))
                    self.assertEqual(len(result["places"]), count)
                    self.assertEqual(result["query"]["kind"], "restaurant")
                    self.assertTrue(all(p.get("partner") for p in result["places"]))
        self.assertEqual(interpret.call_count, 8)

    # 신규 업체 메뉴·시간·이름 검증
    def test_new_store_menus_hours_and_names(self):
        for rid, name, count in [(419,"사루야",9),(420,"파치",24),(421,"더 브로",37),
                                 (422,"다또케이크",8),(423,"1972재개발구역",46),
                                 (424,"포케올데이",60)]:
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

    # 영업시간과 위치 검증
    def test_store_hours_and_location(self):
        from datetime import datetime
        from backend.dining.hours import active_hours, registered_hours
        stores = {p["id"]:p for p in restaurant_places(self.db)}
        hours = lambda rid: stores[rid]["operating_hours"]
        self.assertAlmostEqual(stores[419]["latitude"],37.297778554)
        self.assertAlmostEqual(stores[419]["longitude"],126.968995083)
        self.assertTrue(active_hours(hours(419), datetime(2026,12,9,0,30)))
        self.assertFalse(active_hours(hours(419), datetime(2026,12,9,19)))
        self.assertFalse(active_hours(hours(420), datetime(2026,12,12,12)))
        self.assertIsNone(registered_hours(hours(421),datetime(2026,12,11).date()))
        self.assertEqual(registered_hours(hours(422),datetime(2026,12,7).date()).spans, ())
        self.assertTrue(active_hours(hours(423), datetime(2026,12,11,2,30)))
        self.assertFalse(active_hours(hours(424), datetime(2026,12,12,20,30)))
        for day in (7,14,21,28):
            self.assertFalse(active_hours(hours(422), datetime(2026,12,day,13)))
        self.assertFalse(active_hours(hours(422), datetime(2027,1,3,13)))
        self.assertIsNone(registered_hours(hours(422),datetime(2027,1,4).date()))
        self.assertFalse(active_hours(hours(422), datetime(2026,12,15,14)))
        self.assertTrue(active_hours(hours(422), datetime(2026,12,15,17)))
        self.assertFalse(active_hours(hours(422), datetime(2026,12,20,14)))
        self.assertFalse(active_hours(hours(419), datetime(2026,12,11,12)))

    # 재조사한 제휴 정보 검증
    def test_partner_recheck(self):
        for q, expected in (("사루야 점심 운영 여부", "점심 운영 미확인"),
                            ("다또케이크 월요일에 열어?", "월(2026-12-14): 휴무"),
                            ("더브로 영업시간", "031-548-0460")):
            self.assertIn(expected, search(self.db, dict(q=q))["answer"]["text"])
        photo = search(self.db, dict(q="더브로 메뉴판 사진"))
        self.assertIn("38275150", photo["answer"]["sources"][0]["url"])
        self.assertIn("4,000원", photo["answer"]["text"])
        for name in ("츄플러스","르븨밀크","르비밀크"):
            self.assertFalse(search(self.db, dict(q=name+" 제휴 혜택"))["places"])
        for table in ("restaurant_locations","menu_items","restaurant_partners","restaurant_map_links","restaurant_sources"):
            self.assertFalse(self.db.execute(f"SELECT 1 FROM {table} WHERE restaurant_id IN (425,426)").fetchone())
