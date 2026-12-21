from unittest.mock import ANY
from backend.storage.repository import open_database, DATABASE
import unittest
from unittest.mock import patch

from backend.search import service
from serve import PUBLIC_ASSETS, WEB, render_page


class LocalSearchTests(unittest.TestCase):
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(service, "ai_status", return_value={"available": True}))

    def test_ai_interprets_even_local_queries(self):
        with patch.object(service, "interpret_question", side_effect=OSError) as model:
            for question in ("사루야 메뉴", "파치 월요일 영업시간", "제휴 카페", "디도는 어디야?",
                             "벤젠고리", "03101호에서 480102호까지", "식당 추천", "한식 추천",
                             "돈까스 파는 곳", "모바일 학생증 앱", "캠퍼스 투어 어느 탭에서 봐?"):
                with self.subTest(q=question):
                    result = service.search(self.db, {"q": question, "use_ai": True})
                    self.assertTrue(result["answer"]["text"])
                    self.assertEqual(result["analysis"]["fallback_reason"], "provider_unavailable")
                    model.assert_called_once_with(question, "facility", ANY)
                    model.reset_mock()

    def test_explicit_constraints_and_ambiguous_text_keep_ai(self):
        for question in ("사루야 메뉴 중 8000원 이하인 것만 추천해줘", "CNS센터까지 걸어가고 싶어. 출발은 디도야."):
            with self.subTest(q=question), patch.object(service, "interpret_question", side_effect=OSError) as interpret:
                result = service.search(self.db, {"q": question, "use_ai": True})
                interpret.assert_called_once_with(question, "facility", ANY)
                self.assertEqual(result["analysis"]["fallback_reason"], "provider_unavailable")

    def test_local_path_keeps_validation(self):
        with self.assertRaises(ValueError):
            service.search(self.db, {"q": "사루야 메뉴", "use_ai": "true"})
        with patch.object(service, "ai_status", return_value={"available": False}), self.assertRaises(PermissionError):
            service.search(self.db, {"q": "사루야 메뉴", "use_ai": True})

    def test_public_assets_available(self):
        for asset in PUBLIC_ASSETS:
            self.assertTrue((WEB / asset).is_file(), asset)
        for page in ("index.html", "gps-test.html"):
            self.assertTrue(render_page(WEB / page, DATABASE))
