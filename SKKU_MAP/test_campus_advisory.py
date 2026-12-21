from contextlib import closing
from datetime import date
import unittest
from unittest.mock import patch

from backend.navigation.advisory import campus_advisory_result
from backend.storage.repository import open_database


class CampusAdvisoryTests(unittest.TestCase):
    # 안내 질문 실행
    def answer(self, text, today=date(2026, 12, 11)):
        from backend.search.query import SearchQuery, normalize

        with closing(open_database()) as db:
            return campus_advisory_result(db, SearchQuery("facility", text, "", None), {}, normalize, today=today)

    # 정규 셔틀 승차 위치와 금요일 시간 검증
    def test_regular_shuttle_uses_distinct_boarding_points_and_friday_times(self):
        outbound = self.answer("자과캠에서 인사캠 가는 오늘 셔틀 시간과 타는 곳")
        rows = outbound["answer"]["table"]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn("N센터 건너편", rows[0][1])
        self.assertTrue(rows[0][2].startswith("08:00"))
        self.assertEqual([p["building_no"] for p in outbound["places"]], ["86"])
        inbound = self.answer("인사캠에서 자과캠 가는 월요일 셔틀")
        rows = inbound["answer"]["table"]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn("600주년기념관", rows[0][1])
        self.assertTrue(rows[0][2].startswith("07:00"))

    # 시범 노선 방향별 환승 안내 구분 검증
    def test_pilot_inbound_stop_and_outbound_transfer_chain_are_distinct(self):
        inbound = self.answer("미금역에서 자과캠으로 오는 셔틀")
        self.assertEqual(len(inbound["answer"]["table"]["rows"]), 1)
        self.assertIn("8번 출구", inbound["answer"]["table"]["rows"][0][1])
        self.assertIn("07:48", inbound["answer"]["table"]["rows"][0][2])
        outbound = self.answer("자과캠에서 잠실 가는 셔틀")
        self.assertEqual(len(outbound["answer"]["table"]["rows"]), 1)
        self.assertIn("복정역 → 가락시장역 → 송파역 → 잠실역", outbound["answer"]["table"]["rows"][0][0])
        self.assertIn("21:00", outbound["answer"]["table"]["rows"][0][2])
        base = self.answer("셔틀버스")
        self.assertEqual(len(base["answer"]["table"]["rows"]), 14)
        self.assertIn("CNS센터", base["answer"]["text"])

    # 시범 운행 요일과 종료 시점 검증
    def test_pilot_schedule_excludes_weekends_and_ends_in_december(self):
        weekend = self.answer("광교중앙역 셔틀 내일", today=date(2026, 12, 11))
        self.assertNotIn("table", weekend["answer"])
        self.assertIn("주말", weekend["answer"]["text"])
        past = self.answer("잠실역 셔틀", today=date(2026, 12, 21))
        self.assertIn("12월 18일", past["answer"]["text"])
        self.assertNotIn("table", past["answer"])
        unknown = self.answer("사당역 셔틀")
        self.assertIn("사당역", unknown["answer"]["text"])
        self.assertNotIn("table", unknown["answer"])

    # 금요일 교차수강 노선 구분 검증
    def test_friday_cross_enrolment_is_a_separate_shuttle(self):
        result = self.answer("학부대학 교차수강 셔틀 시간")
        self.assertIn("금요일", result["answer"]["text"])
        rows = result["answer"]["table"]["rows"]
        self.assertEqual(len(rows), 2)
        self.assertIn("14:20", rows[1][2])
        self.assertEqual(rows[1][1], "자과캠 N센터 앞")

    # 폐쇄 흡연구역의 대체 위치 안내 검증
    def test_closed_smoking_area_returns_its_official_alternatives(self):
        all_areas = self.answer("교내 흡연구역")
        self.assertEqual(len(all_areas["answer"]["table"]["rows"]), 16)
        self.assertNotIn("86", [place["building_no"] for place in all_areas["places"]])
        near = self.answer("N센터 근처 흡연구역")
        self.assertIn("폐쇄", near["answer"]["text"])
        self.assertEqual({p["building_no"] for p in near["places"]}, {"33", "81"})
        self.assertIn("기준점", near["answer"]["text"])

    # 건물 별칭과 인접 흡연구역 검증
    def test_building_aliases_and_nearby_smoking_area(self):
        library = self.answer("디도 옆 흡연구역")
        self.assertIn(("삼성학술정보관", "킹고광장 사이 벤치"), library["answer"]["table"]["rows"])
        gate = self.answer("정문에서 가장 가까운 흡연구역")
        self.assertEqual(len(gate["answer"]["table"]["rows"]), 3)
        engineering = self.answer("2공 27동 흡연구역")
        self.assertEqual([p["building_no"] for p in engineering["places"]], ["27"])

    # 일반 검색과 AI 실패 시 안내 일치 검증
    def test_standard_search_and_ai_fallback_share_the_advice(self):
        from backend.search.service import search

        request = {"kind": "facility", "q": "N센터 흡연구역"}
        with (closing(open_database()) as db, patch("backend.search.service.ai_status", return_value={"available": True}),
              patch("backend.search.service.interpret_question", side_effect=OSError)):
            normal = search(db, request)
            ai = search(db, {**request, "use_ai": True})
        self.assertEqual(normal["analysis"]["source"], "campus-advisory")
        self.assertEqual(ai["analysis"]["fallback_reason"], "provider_unavailable")
        self.assertEqual(normal["answer"], ai["answer"])
