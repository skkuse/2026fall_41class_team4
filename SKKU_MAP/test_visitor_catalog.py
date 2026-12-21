from backend.storage.repository import open_database, get_place, DATABASE
from backend.search.terms import canonical_dish
from contextlib import closing
from datetime import datetime
import unittest
from unittest.mock import patch

from backend.dining.hours import active_hours, parse_schedule, registered_hours
from backend.navigation.routing import KST
from backend.dining.catalog import CAFES, sale_menu


class RestaurantHoursTests(unittest.TestCase):
    # 휴게시간·마감·자정 이후 구분 검증
    def test_hours_separate_break_last_order_and_overnight(self):
        hour = parse_schedule("11:00 - 15:00 / 17:00 - 익일 01:00 (LO 14:30, 00:30) / BT 12:00 - 12:30")
        self.assertEqual(hour.spans, ((660, 900), (1020, 1500)))
        self.assertEqual(hour.last_orders, (870, 1470))
        self.assertFalse(hour.covers(730))
        self.assertFalse(hour.order_status(899))
        self.assertTrue(hour.order_status(1455))
        self.assertFalse(hour.order_status(1480))
        split = parse_schedule("11:00 - 21:00 (LO 14:30, 20:30) / BT 15:00 - 17:00")
        self.assertFalse(split.order_status(890))
        self.assertTrue(split.order_status(1030))
        weekday = "수: 17:00 - 다음 날 01:00\n목: 정기휴무"
        when = datetime(2026, 12, 10, 0, 30, tzinfo=KST)
        self.assertIsNotNone(active_hours(weekday, when))
        exception = weekday + "\n수(2026-12-09): 휴무"
        self.assertFalse(registered_hours(exception, when.date()).spans)
        self.assertIsNone(active_hours(exception, when))

    # 마감 미상과 주문 가능 구분 검증
    def test_hours_does_not_turn_missing_last_order_into_approval(self):
        self.assertIsNone(parse_schedule("정보 없음"))
        hour = parse_schedule("11:00 - 14:00")
        self.assertTrue(hour.covers(720))
        self.assertIsNone(hour.order_status(720))


class VisitorCatalogTests(unittest.TestCase):
    # 식당 검색 테스트 준비
    def setUp(self):
        import backend.search.service as visitor

        self.visitor = visitor
        dependency = patch("backend.search.service.ai_status", return_value={"available": True})
        dependency.start()
        self.addCleanup(dependency.stop)

    # 검색 질문 실행
    def ask(self, text, previous=None, ai=True, **options):
        with closing(open_database()) as db:
            return self.visitor.search(db, {"q": text, "kind": "restaurant", "use_ai": ai,
                                            "previous_question": previous, **options})

    # 최저가와 미확인 가격 구분 검증
    def test_minimum_price_and_known_unconfirmed_price(self):
        restaurant = {"name": "수해복마라탕 성대점"}
        menu = {"name": "마라탕 (100g, 최소 7000원)", "price": 2000, "price_status": "fixed"}
        comparable = sale_menu(menu, restaurant, canonical_dish)
        self.assertEqual((comparable["unit_price"], comparable["price"]), (2000, 7000))
        self.assertEqual(menu["price"], 2000)
        unconfirmed = {"name": "보쌈1인 정식", "price": 800, "price_status": "fixed"}
        self.assertIsNone(sale_menu(unconfirmed, {"name": "짱식당"}, canonical_dish))
        self.assertIsNone(sale_menu({**menu, "name": "마라탕(100g)"}, restaurant, canonical_dish))

    # 검색 범위와 집계 검증
    def test_catalog_scope_and_aggregates(self):
        count = self.ask("행단골에 6,000원 이하 메뉴가 몇 개 있어?")
        self.assertIn("7개", count["answer"]["text"])
        self.assertIn("6곳 중 메뉴 기록이 있는 2곳", count["answer"]["text"])
        average = self.ask("행단골의 평균 메뉴 가격은 얼마야?")
        self.assertIn("5,456.25원", average["answer"]["text"])
        menu = self.ask("행단골 메뉴와 가격을 표로 정리해 줘.")
        self.assertEqual(len(menu["answer"]["table"]["rows"]), 16)
        rows = self.ask("학생회관에 있는 식당 세 곳만 알려줘.")
        self.assertEqual(len(rows["places"]), 3)
        self.assertEqual(len(rows["answer"]["table"]["rows"]), 3)
        self.assertTrue(all(not CAFES.search(place["category"]) for place in rows["places"]))
        self.assertEqual([place["name"] for place in rows["places"]],
                         [row[1] for row in rows["answer"]["table"]["rows"]])
        budget = self.ask("학생회관에서 6,000원 이하로 먹을 수 있는 메뉴 알려줘.")
        self.assertTrue(budget["places"])
        self.assertTrue(all("학생회관" in p["address"] for p in budget["places"]))

    # 기본 추천에서 학식 분리 검증
    def test_generic_meal_recommendations_keep_school_out_of_primary_results(self):
        wrong = {"scope": "restaurant", "target": "restaurant", "keyword": "행단골", "max_price": None,
                 "catalog": {"operation": "vendors", "scope": "haengdangol", "category": "", "dish": "",
                             "limit": None, "minute": None, "weekdays": [], "landmark": ""}}
        with patch("backend.search.service.interpret_question", return_value=wrong):
            for question in ("아무 식당이나 추천해줘", "메뉴 추천해줘"):
                with self.subTest(question=question):
                    result = self.ask(question)
                    self.assertIn("교외 식당", result["answer"]["text"])
                    self.assertEqual(len(result["places"]), 2)
                    self.assertTrue(all(not place["is_on_campus"] for place in result["places"]))
                    self.assertTrue(all(place["matching_menu"] for place in result["places"]))
                    secondary = result["answer"]["secondary_school_meals"]
                    self.assertTrue(1 <= len(secondary) <= 2)
                    self.assertTrue(all(row["menu"]["price"] > 0 for row in secondary))
                    self.assertTrue({row["id"] for row in result["places"]}.isdisjoint(row["id"] for row in secondary))
                    with closing(open_database()) as db:
                        self.assertTrue(all(get_place(db, "restaurant", row["id"])["is_on_campus"]
                                            for row in secondary))
            explicit = self.ask("교내 식당 추천해줘")
            self.assertTrue(explicit["places"])
            self.assertTrue(all(place["is_on_campus"] for place in explicit["places"]))
            self.assertNotIn("secondary_school_meals", explicit["answer"])
            outside_only = self.ask("학교 근처에서 밥 추천해줘")
            self.assertTrue(outside_only["places"])
            self.assertNotIn("secondary_school_meals", outside_only["answer"])

    # 직전 추천을 피하는 추첨 검증
    def test_generic_meal_recommendations_draw_a_new_pair_and_avoid_the_previous_pair(self):
        with patch("backend.search.service.interpret_question", side_effect=OSError):
            first = self.ask("아무 식당이나 추천해줘")
            draws = [self.ask("메뉴 추천해줘", ai=False) for _ in range(6)]
            second = self.ask("메뉴 추천해줘", ai=False,
                              previous_recommendation_ids=[p["id"] for p in first["places"]])
        first_ids = {place["id"] for place in first["places"]}
        second_ids = {place["id"] for place in second["places"]}
        self.assertGreater(len({frozenset(p["id"] for p in draw["places"]) for draw in draws}), 1,
                           "같은 조건의 새 요청에서 항상 같은 식당이 반환됐습니다.")
        self.assertTrue(first_ids.isdisjoint(second_ids), "다음 추천에서도 같은 교외 식당이 반환됐습니다.")
        self.assertTrue(first["answer"]["recommendation"]["can_retry"])
        self.assertEqual(len(second_ids), 2)
        self.assertEqual(second_ids, {ref["id"] for ref in second["answer"]["references"]})
        self.assertTrue(all(not place["is_on_campus"] and place["matching_menu"][0]["price"] > 0
                            for place in second["places"]))
        self.assertIn("secondary_school_meals", second["answer"])

    # 전체 목록 순서를 유지하는 두 곳 추천 검증
    def test_food_discovery_draws_two_answer_choices_without_reordering_the_list(self):
        with patch("backend.search.service.interpret_question", side_effect=OSError):
            for question in ("돈까스 파는 곳", "카페 추천", "김밥 어디서 먹을 수 있어?"):
                for ai in (False, True):
                    with self.subTest(question=question, ai=ai):
                        first = self.ask(question, ai=ai)
                        self.assertTrue(first["answer"].get("recommendation", {}).get("can_retry"),
                                        "조건 검색의 상단 답변을 다시 뽑을 수 없습니다.")
                        first_ids = [place["id"] for place in first["places"]]
                        shown = {ref["id"] for ref in first["answer"]["references"]}
                        self.assertGreater(len(first_ids), 4)
                        self.assertEqual(len(shown), 2)
                        self.assertLess(shown, set(first_ids))
                        second = self.ask(question, ai=ai, previous_recommendation_ids=sorted(shown))
                        self.assertEqual([place["id"] for place in second["places"]], first_ids)
                        next_shown = {ref["id"] for ref in second["answer"]["references"]}
                        self.assertEqual(len(next_shown), 2)
                        self.assertTrue(shown.isdisjoint(next_shown))
                        self.assertLess(next_shown, set(first_ids))
            ordered = self.ask("가장 저렴한 돈까스 추천")
            self.assertNotIn("recommendation", ordered["answer"])

    # 부가 메뉴 제외 검증
    def test_category_recommendations_offer_matching_menus_not_add_ons(self):
        cases = (
            ("카페 추천", "cafe", r"커피|아메리카노|라떼|에이드|카푸치노|차|에스프레소|밀크티"),
            ("양식 추천", "western", r"파스타|리조[또토]|리소토|피자|스테이크|쿠스쿠스|타진|오짜|알리오 올리오|알리오올리오"),
            ("다이어트 음식 추천", "light", r"샐러드|포케"),
            ("브런치 추천해줘", "brunch", r"브런치|샌드위치|샐러드|토스트|베이글"),
            ("일식 추천해줘", "japanese", r"초밥|타코야끼|라멘|돈카츠|돈가스|덮밥|카레|우동|카츠"),
        )
        with patch("backend.search.service.interpret_question", side_effect=OSError):
            for question, profile, menu_pattern in cases:
                for ai in (False, True):
                    with self.subTest(question=question, ai=ai):
                        result = self.ask(question, ai=ai)
                        self.assertEqual(result["analysis"].get("food_profile"), profile,
                                         "추천 종류가 메뉴 선택까지 전달되지 않았습니다.")
                        self.assertTrue(result["places"])
                        for place in result["places"]:
                            self.assertFalse(place["is_on_campus"])
                            self.assertRegex(place["matching_menu"][0]["name"], menu_pattern)
                            self.assertNotRegex(place["matching_menu"][0]["name"], r"추가|바게트|애플사이다비니거")
            self.assertIn("열량", self.ask("다이어트 음식 추천")["answer"]["text"])

    # 분류로 부족한 검색 결과 보완 검증
    def test_registered_category_recovers_a_sparse_first_search(self):
        model = {"scope": "restaurant", "target": "general", "keyword": "분식집추천",
                 "max_price": None, "limit_minutes": None, "dining_minutes": None, "legs": None}
        with patch("backend.search.service.interpret_question", return_value=model):
            result = self.ask("교외 분식집 있나요?")
        self.assertTrue(result["places"], "등록 분류 '분식'으로 질문을 보완하지 못했습니다.")
        self.assertEqual(result["analysis"]["search_expansion"], "분식")
        self.assertTrue(all("분식" in p["category"] and not p["is_on_campus"] for p in result["places"]))

    # 별칭으로 복수 건물 복원 검증
    def test_registered_alias_recovers_all_named_buildings(self):
        with closing(open_database()) as db:
            result = self.visitor.search(db, {"kind": "facility", "q": "벤젠고리 관련 건물들을 확인하고 싶어요"})
        self.assertEqual(result["analysis"]["search_expansion"], "벤젠고리")
        self.assertEqual({p["building_no"] for p in result["places"]}, {"51", "61", "62"})

    # 복합 질문의 검증된 근거 사용 확인
    def test_compound_meal_reply_reviews_verified_results(self):
        model = {"action": "recommend_restaurant", "scope": "restaurant", "target": "general", "keyword": "",
                 "max_price": 8000, "limit_minutes": 45, "dining_minutes": None, "legs": None}
        question = "8,000원 이하 밥 메뉴 중에서 45분 안에 왕복하고 먹을 곳 추천해줘"
        with patch("backend.search.service.interpret_question", return_value=model):
            with patch("backend.search.composition.generate_answer", create=True) as review:
                review.side_effect = lambda question, evidence: "\n".join(s["name"] for s in evidence["stores"]) + "\n" + evidence["conditions"]
                result = self.ask(question)
        self.assertTrue(review.called, "예산과 이동 시간 복합 질문에서 검색 결과를 AI가 재검토하지 않았습니다.")
        self.assertEqual(result["analysis"]["answer_review"], "applied")
        self.assertIn("45분 이내", result["answer"]["text"])
        self.assertTrue(result["answer"]["references"])
        self.assertTrue(all(p["meal_estimate"]["total_minutes"] <= 45 and
                            p["matching_menu"][0]["price"] <= 8000 for p in result["places"]))
        with (patch("backend.search.service.interpret_question", return_value=model),
              patch("backend.search.composition.generate_answer", return_value=["unregistered"])):
            fallback = self.ask(question)
        self.assertEqual(fallback["analysis"]["answer_review"], "fallback")
        self.assertEqual(fallback["answer"]["references"], result["answer"]["references"])
        self.assertNotIn("unregistered", fallback["answer"]["text"])
        with (patch("backend.search.service.interpret_question", side_effect=OSError),
              patch("backend.search.composition.generate_answer", return_value=["1"]) as review):
            reviewed_rules = self.ask(question)
        self.assertEqual(reviewed_rules["analysis"]["fallback_reason"], "provider_unavailable")
        review.assert_not_called()
        self.assertTrue(reviewed_rules["places"])

    # 새벽 시간 결과와 다음 영업 안내 검증
    def test_campus_three_am_has_no_matching_places_and_a_registered_next_opening(self):
        with (patch("backend.search.service.interpret_question", side_effect=OSError),
              patch("backend.dining.lookup.datetime", wraps=datetime) as clock):
            clock.now.return_value = datetime(2026, 12, 11, 4, 0, tzinfo=KST)
            result = self.ask("새벽 3시에 영업하는 교내 식당 알려줘.")
        self.assertIn("교내에서 03:00에 영업하는 등록 식당은 없습니다", result["answer"]["text"])
        self.assertIn("행단골(천원의아침밥) 12-11 08:00", result["answer"]["text"])
        self.assertEqual(result["places"], [])
        self.assertEqual(result["answer"]["references"], [])

    # 학생회관 주메뉴 가격 표시 검증
    def test_student_hall_three_food_places_only_show_priced_main_meals(self):
        with patch("backend.search.service.interpret_question", side_effect=OSError):
            result = self.ask("학생회관에 있는 식당 세 곳만 알려줘.")
        self.assertEqual(len(result["places"]), 3)
        self.assertEqual([p["name"] for p in result["places"]], [r[1] for r in result["answer"]["table"]["rows"]])
        self.assertIn("대표 식사 메뉴와 가격 미등록", result["answer"]["table"]["rows"][1][-1])
        self.assertEqual(result["places"][1]["list_price"], "")
        self.assertEqual(result["places"][2]["matching_menu"][0]["name"], "자장면")
        self.assertEqual(result["places"][2]["list_price"], "5,000원")

    # 마지막 주문 시각 누락 구분 검증
    def test_order_at_marks_missing_last_order_apart_from_confirmed_ordering(self):
        from backend.dining.catalog import CatalogQuery, analyze_schedule

        places = [
            {"id": 1, "kind": "restaurant", "name": "영업과 주문 확인", "operating_hours": "금: 11:00–20:00 (LO 19:00)"},
            {"id": 2, "kind": "restaurant", "name": "영업시간만 등록", "operating_hours": "금: 11:00–20:00"},
        ]
        now = datetime(2026, 12, 11, 4, 30, tzinfo=KST)
        chosen, answer = analyze_schedule(places, CatalogQuery("order_at", "outside", minute=960, weekdays=(4,)), now)
        self.assertEqual(chosen, places[:1])
        self.assertEqual([row[-1] for row in answer["table"]["rows"]], ["확인", "미등록"])
        self.assertIn("주문 마감이 미등록인 후보는 1곳", answer["text"])

    # 영업 일정과 식사 시간 분리 검증
    def test_schedule_does_not_set_a_meal_duration(self):
        end = self.ask("오후 3시에 주문 마감하는 식당은?")
        self.assertEqual(end["analysis"]["operation"], "last_order")
        self.assertNotIn("meal", end["analysis"])
        self.assertTrue(all("주문 마감 15:00" in row[2] or "15:00" in row[2].split("주문 마감 ", 1)[-1]
                            for row in end["answer"]["table"]["rows"]))
        closing = self.ask("교내 카페 중 가장 늦게 문 닫는 곳은 어디야?")
        self.assertEqual(closing["analysis"]["operation"], "latest_close")
        self.assertTrue(any(row[1:] == ["커피빈", "21:00"] for row in closing["answer"]["table"]["rows"]))

    # 잘못된 모델 해석 시 명확한 집계 조건 유지 검증
    def test_unambiguous_catalog_requests_survive_disagreeing_model_intent(self):
        wrong = {"scope": "restaurant", "max_price": None,
                 "catalog": {"operation": "currently_open", "scope": "campus", "category": "", "dish": "",
                             "limit": None, "minute": None, "weekdays": [], "landmark": ""}}
        cases = [
            ("지금 문 연 식당 알려줘.", "currently_open", "한국 시각", None),
            ("밤 11시 넘어서도 하는 식당 있어?", "after", "23:00", None),
            ("북문 쪽에 있는 카페 알려줘.", "near_cafe", "북문 기준", None),
            ("행단골에는 어떤 식당이 있어?", "vendors", "6곳", 6),
            ("오후 4시에도 주문 가능한 한식집 알려줘.", "order_at", "16:00", None),
            ("행단골 메뉴와 가격을 표로 정리해 줘.", "table", "등록 메뉴와 가격", 16),
            ("학생회관에 있는 식당 세 곳만 알려줘.", "vendors", "3곳", 3),
            ("새벽 3시에 영업하는 교내 식당 알려줘.", "open_at", "03:00", None),
        ]
        with patch("backend.search.service.interpret_question", return_value=wrong):
            for text, operation, phrase, row_count in cases:
                with self.subTest(text=text):
                    result = self.ask(text)
                    self.assertEqual(result["analysis"]["operation"], operation)
                    self.assertEqual(result["analysis"]["interpreted_by"], "registered-rules")
                    self.assertIn(phrase, result["answer"]["text"])
                    if row_count is not None:
                        self.assertEqual(len(result["answer"]["table"]["rows"]), row_count)

    # 새벽에 전날 영업시간 반영 검증
    def test_early_open_at_uses_previous_evening_schedule(self):
        from backend.dining.catalog import CatalogQuery, analyze_schedule

        overnight = {"id": 1, "kind": "restaurant", "name": "야간 식당",
                     "operating_hours": "목: 17:00 - 익일 05:00 (LO 04:00)\n금: 정기휴무"}
        now = datetime(2026, 12, 11, 4, 30, tzinfo=KST)
        for operation in ("open_at", "order_at"):
            with self.subTest(operation=operation):
                query = CatalogQuery(operation, "all", minute=180, weekdays=(4,))
                chosen, answer = analyze_schedule([overnight], query, now)
                self.assertEqual(chosen, [overnight])
                self.assertEqual(answer["table"]["rows"][0][:2], ["야간 식당", "금(목요일부터)"])
                self.assertIn("03:00", answer["text"])

    # 거리 카드와 정렬 기준점 일치 검증
    def test_distance_card_uses_catalog_ranking_coordinate(self):
        with patch("backend.search.service.interpret_question", side_effect=OSError):
            result = self.ask("가장 가까운 식당 말고 두 번째로 가까운 식당 알려줘.")
        place, = result["places"]
        self.assertEqual(result["answer"]["table"]["rows"][0][1], f"{round(place['catalog_distance_m'])}m")
        self.assertEqual(place["catalog_distance_origin"], "삼성학술정보관")

    # 후속 질문의 최저가 계산 검증
    def test_followup_computes_menu_minimum_with_context(self):
        question = "그중에서 가장 저렴한 곳은?"
        self.assertFalse(self.ask(question)["places"])
        answer = self.ask(question, "돈가스 파는 식당 알려줘.")
        self.assertEqual(answer["analysis"]["operation"], "cheapest")
        self.assertTrue(answer["places"])
        self.assertTrue(all("돈가스" in canonical_dish(row[1]) for row in answer["answer"]["table"]["rows"]))

    # 지도와 집계의 동일 가격 규칙 검증
    def test_map_menu_uses_same_price_rules_as_catalog(self):
        from backend.storage.discovery import discovery_data

        with closing(open_database()) as db:
            mapped = {place["name"]:place for place in discovery_data(db, DATABASE.parent)["restaurants"]}
        bo_ssam = next(row for row in mapped["짱식당"]["menu"] if row[0] == "보쌈1인 정식")
        self.assertEqual(bo_ssam, ["보쌈1인 정식", None, "unverified"])
        ma_la = next(row for row in mapped["수해복마라탕 성대점"]["menu"] if row[0].startswith("마라탕 (100g"))
        self.assertEqual((ma_la[1], ma_la[4]), (2000, 7000))


if __name__ == "__main__":
    unittest.main()
