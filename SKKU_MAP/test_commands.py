"""같은 명령을 실행하는지, AI가 등록된 안내만 고를 수 있는지 검증한다."""

import unittest
from unittest.mock import patch
from backend.ai.schema import SEARCH_SCOPES, intent_payload, validate_intent
from backend.search import service
from backend.search.actions import ACTIONS
from backend.search.models import SearchCommand
from backend.storage.repository import open_database, search_options


class SearchCommandTests(unittest.TestCase):
    def setUp(self):
        self.db = open_database()
        self.addCleanup(self.db.close)
        self.options = search_options(self.db)
        self.enterContext(patch.object(service, "ai_status", return_value={"available": True}))
        self.enterContext(patch.object(service, "compose_answer", side_effect=lambda result, question: result))
        self.enterContext(patch("backend.ai.intent.send_responses", side_effect=AssertionError("unexpected request")))
        self.guide = dict(action="get_guide", scope="guide", keyword="", target="general", guide_key="student-id-lost",
                          categories=[], max_price=None, dining_minutes=None, limit_minutes=None,
                          legs=None, route=None, catalog=None)

    def test_supported_scopes(self):
        self.assertEqual(set(SEARCH_SCOPES), set(ACTIONS) | {"route"})

    def test_both_modes_share_command(self):
        intent = dict(self.guide, action="search_facility", scope="facility", target="facility", keyword="복사실", guide_key="")
        with (patch.object(service, "interpret_question", return_value=intent) as model,
              patch.object(service, "execute", wraps=service.execute) as execute):
            for ai in (False, True):
                result = service.search(self.db, dict(q="복사실", kind="facility", use_ai=ai))
                command = execute.call_args.args[-1]
                self.assertIsInstance(command, SearchCommand)
                self.assertEqual(command.scope, "facility")
                self.assertEqual(result["match_type"], "exact")
            self.assertEqual(execute.call_count, 2)
            self.assertEqual(model.call_count, 1)

    def test_model_guide_is_loaded_from_db(self):
        payload = intent_payload("카드를 잃어버렸어요", "facility", self.options)
        fields = payload["text"]["format"]["schema"]["properties"]
        self.assertIn("복사실", payload["instructions"])
        self.assertEqual(set(fields["guide_key"]["enum"]), {"", *self.options["guides"]})
        with patch.object(service, "interpret_question", return_value=self.guide):
            response = service.search(self.db, dict(q="카드를 잃어버렸어요", use_ai=True))
        self.assertEqual(response["analysis"]["guide"], self.guide["guide_key"])
        expected = self.db.execute("SELECT answer FROM campus_guides WHERE guide_key=?", (self.guide["guide_key"],)).fetchone()[0]
        self.assertEqual(response["answer"]["text"], expected)

    def test_unregistered_guide_rejected(self):
        with self.assertRaises(ValueError):
            validate_intent(dict({k:v for k,v in self.guide.items() if k != "scope"}, action="get_guide", building="", guide_key="invalid"), "질문", guides=self.options["guides"])

    def test_no_choice_leaks_between_requests(self):
        intent_payload("질문", "facility", self.options)
        payload = intent_payload("질문", "facility")
        fields = payload["text"]["format"]["schema"]["properties"]
        self.assertNotIn("categories", fields)
        self.assertNotIn("guide_key", fields)
