import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from backend.dining.cafeteria import cafeteria_choices, menu_rows, today_menu
from backend.navigation.routing import KST


class CampusDiningTests(unittest.TestCase):
    page = """
    <input type="hidden" id="srDt" name="srDt" value="2026-12-08"/>
    <input type="hidden" id="srCategory" name="srCategory" value="L"/>
    <div class="corner_box">
      <h5><span>한식</span></h5>
      <div class="menu_title"><pre>밥<br>미역국</pre></div>
      <span> 가격 : 6,000원 </span>
    </div>
    """

    # 요청한 끼니와 가격 추출 검증
    def test_parses_requested_meal_and_price(self):
        self.assertEqual(menu_rows(self.page, "2026-12-08", "L"),
                         [{"name": "밥 미역국", "counter": "한식", "price": 6000}])

    # 다른 날짜와 식사 시간대 오표시 방지 검증
    def test_never_reports_a_different_date_or_meal_as_today(self):
        with self.assertRaises(ValueError):
            menu_rows(self.page, "2026-12-09", "L")
        with self.assertRaises(ValueError):
            menu_rows(self.page, "2026-12-08", "D")

    # 주간 메뉴의 요청일과 변경 사항 반영 검증
    def test_weekly_menu_uses_requested_day_and_applies_dated_changes(self):
        page = self.page + """
        <div class="weekly_list">
          <div class="weeListWrap"><div class="weeListTit">월 (12.07)</div>
            <div class="weeListCont"><h6>한식</h6><ul><li><span>메뉴</span><pre>월요일 메뉴</pre></li></ul></div>
          </div>
          <div class="weeListWrap"><div class="weeListTit">화 (12.08)</div>
            <div class="weeListCont"><h6>한식 <span>코너</span></h6><ul><li><span>메뉴</span><pre>돈가스(5.5)
[월] 덮밥(6.0)
[화] 비빔밥(6.5)</pre></li></ul></div>
            <div class="weeListCont"><h6>중식</h6><ul><li><span>메뉴</span><pre>자장면(5.0)
화요일은 기존 메뉴 대신 팥죽(7.5) 메뉴 제공</pre></li></ul></div>
          </div>
        </div>
        """
        self.assertEqual(menu_rows(page, "2026-12-08", "L", weekly=True), [
            {"name": "돈가스", "counter": "한식", "price": 5500},
            {"name": "비빔밥", "counter": "한식", "price": 6500},
            {"name": "팥죽", "counter": "중식", "price": 7500},
        ])

    # 라운지 주간 메뉴와 토요일 시간 검증
    def test_s_lounge_uses_official_weekly_menu_and_saturday_venue_hours(self):
        choices = {place["id"]: place for place in cafeteria_choices()}
        lounge = choices["s_lounge"]
        self.assertEqual((lounge["building"], lounge["location"], lounge["meals"]),
                         ("37", "CNS센터 7층", ["lunch", "dinner"]))
        with (patch("backend.dining.cafeteria.datetime") as clock,
              patch("backend.dining.cafeteria.fetch_menu", return_value=[]) as fetch):
            clock.now.return_value = datetime(2026, 12, 12, 12, tzinfo=KST)
            lunch = today_menu("lunch", "s_lounge")
            self.assertTrue(lunch["verified"])
            self.assertTrue(lunch["schedule_matches_day"])
            self.assertTrue(lunch["venue_hours_only"])
            self.assertEqual((lunch["hours_label"], lunch["hours"]), ("토요일", ("10:30", "15:00")))
            source, date, category, weekly, _ = fetch.call_args.args
            self.assertEqual((date, category, weekly), ("2026-12-12", "L", True))
            self.assertEqual(parse_qs(urlsplit(source).query)["srResId"], ["17"])
            clock.now.return_value = datetime(2026, 12, 13, 12, tzinfo=KST)
            self.assertFalse(today_menu("dinner", "s_lounge")["schedule_matches_day"])
