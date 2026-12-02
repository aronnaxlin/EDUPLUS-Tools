"""提交链路（features/submit.py + core.api_send + features/status.py 错误映射）测试。

全程只连本地 mock 服务器（tools/mock_eduplus.py），绝不访问真实 EDUPLUS。
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from eduplus_tools.core.client import EduplusClient
from eduplus_tools.core.config import EduplusConfig
from eduplus_tools.features import submit
from eduplus_tools.features.status import (
    SessionExpiredError,
    UpstreamError,
    check_session,
    request_json,
    unwrap,
)
from tools.mock_eduplus import make_server


class MockServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmpdir.name) / "requests.jsonl"
        self.server = make_server(port=0, log_path=self.log_path)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        config = EduplusConfig(session="MOCK_TOKEN", course_id="c1", base_url=f"http://127.0.0.1:{self.port}")
        self.client = EduplusClient(config)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmpdir.cleanup()

    def _requests(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_api_send_defaults_to_dry_run_and_does_not_touch_network(self) -> None:
        config = EduplusConfig(session="MOCK_TOKEN", course_id="c1", base_url="http://127.0.0.1:1")
        client = EduplusClient(config)  # 端口 1 无服务，联网必炸
        plan = client.api_send("/api/course/hwAnswerSheets", method="post", params={"homeworkPublishId": "p1"})
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["method"], "POST")
        self.assertEqual(plan["url"], "http://127.0.0.1:1/api/course/hwAnswerSheets?homeworkPublishId=p1")

    def test_api_send_query_param_edge_cases(self) -> None:
        all_none = self.client.api_send("/api/test", params={"a": None})
        self.assertEqual(all_none["url"], f"http://127.0.0.1:{self.port}/api/test")

        existing_query = self.client.api_send("/api/test?foo=1", params={"bar": "2", "skip": None})
        self.assertEqual(existing_query["url"], f"http://127.0.0.1:{self.port}/api/test?foo=1&bar=2")

    def test_submit_and_withdraw_default_dry_run_plans(self) -> None:
        submit_plan = submit.submit_homework(self.client, "pub-1")
        self.assertTrue(submit_plan["dry_run"])
        self.assertEqual(submit_plan["method"], "POST")
        self.assertTrue(submit_plan["url"].endswith("/api/course/hwAnswerSheets?homeworkPublishId=pub-1"))

        withdraw_plan = submit.withdraw_homework(self.client, "hw-1")
        self.assertTrue(withdraw_plan["dry_run"])
        self.assertEqual(withdraw_plan["method"], "PUT")
        self.assertTrue(withdraw_plan["url"].endswith("/api/course/hwAnswerSheets/cancle?homeworkId=hw-1"))

        save_plan = submit.save_answer(self.client, "q-1", "答案")
        self.assertTrue(save_plan["dry_run"])
        self.assertEqual(save_plan["method"], "PUT")
        self.assertEqual(save_plan["payload"], {"homeworkQuestionId": "q-1", "userAnswer": "答案"})
        self.assertEqual(self._requests(), [])  # dry-run 没有请求到达 mock

    def test_empty_ids_rejected_before_network(self) -> None:
        with self.assertRaises(ValueError):
            submit.submit_homework(self.client, "  ", send=True)
        with self.assertRaises(ValueError):
            submit.withdraw_homework(self.client, "", send=True)
        with self.assertRaises(ValueError):
            submit.save_answer(self.client, "", "42", send=True)
        self.assertEqual(self._requests(), [])

    def test_save_answer_send_hits_mock_with_json_body_and_utf8(self) -> None:
        result = submit.save_answer(self.client, "q-1", "<p>中文答案</p>", send=True)
        self.assertIs(result, True)
        entry = self._requests()[-1]
        self.assertEqual(entry["method"], "PUT")
        self.assertEqual(entry["path"], "/api/course/hwAnswers/answer")
        self.assertEqual(entry["content_type"], "application/json")
        self.assertIn("中文答案", entry["body"])
        self.assertEqual(
            json.loads(entry["body"]),
            {"homeworkQuestionId": "q-1", "userAnswer": "<p>中文答案</p>"},
        )

        for qid, val in (("q-single", "A"), ("q-multi", "AB"), ("q-bool", "true")):
            self.assertIs(submit.save_answer(self.client, qid, val, send=True), True)
            req = self._requests()[-1]
            self.assertEqual(json.loads(req["body"]), {"homeworkQuestionId": qid, "userAnswer": val})

    def test_submit_send_uses_query_params(self) -> None:
        result = submit.submit_homework(self.client, "pub-9", send=True)
        self.assertIs(result, True)
        entry = self._requests()[-1]
        self.assertEqual(entry["method"], "POST")
        self.assertEqual(entry["path"], "/api/course/hwAnswerSheets?homeworkPublishId=pub-9")
        self.assertEqual(entry["body"], "")

    def test_withdraw_send_uses_query_params(self) -> None:
        result = submit.withdraw_homework(self.client, "hw-1", send=True)
        self.assertIs(result, True)
        entry = self._requests()[-1]
        self.assertEqual(entry["method"], "PUT")
        self.assertEqual(entry["path"], "/api/course/hwAnswerSheets/cancle?homeworkId=hw-1")

    def test_send_401_raises_session_expired_error(self) -> None:
        with self.assertRaises(SessionExpiredError) as ctx:
            submit.submit_homework(self.client, "fail401", send=True)
        self.assertEqual(ctx.exception.upstream_code, 4010000)

    def test_send_500_non_json_raises_upstream_error(self) -> None:
        with self.assertRaises(UpstreamError) as ctx:
            submit.submit_homework(self.client, "fail500", send=True)
        self.assertNotIsInstance(ctx.exception, SessionExpiredError)
        self.assertIn("500", str(ctx.exception))

    def test_request_json_and_check_session_handle_http_401_and_500(self) -> None:
        ok = check_session(self.client)
        self.assertTrue(ok.valid)
        self.assertEqual(ok.upstream_code, 2000000)

        expired_data = request_json(self.client, "/api/login/verify?case=fail401")
        self.assertEqual(expired_data["code"], 4010000)
        with self.assertRaises(SessionExpiredError) as ctx:
            unwrap(expired_data, "测试")
        self.assertEqual(ctx.exception.upstream_code, 4010000)

        # 模拟 /api/login/verify 直接返回 HTTP 401 JSON 业务体时，check_session 应返回 valid=False
        expired_client = EduplusClient(
            EduplusConfig(session="MOCK_TOKEN", course_id="c1", base_url=f"http://127.0.0.1:{self.port}/fail401")
        )
        expired_check = check_session(expired_client)
        self.assertFalse(expired_check.valid)
        self.assertEqual(expired_check.upstream_code, 4010000)

        with self.assertRaises(UpstreamError) as err_ctx:
            request_json(self.client, "/api/mock/fail500")
        self.assertNotIsInstance(err_ctx.exception, SessionExpiredError)
        self.assertIn("500", str(err_ctx.exception))

    def test_mock_server_matches_exact_and_templated_fixtures(self) -> None:
        hw_list = unwrap(request_json(self.client, "/api/course/homeworks/published/student?courseId=mock-course-0001"), "作业列表")
        self.assertIsInstance(hw_list, list)
        self.assertEqual(len(hw_list), 2)

        hw_detail = unwrap(request_json(self.client, "/api/course/homeworks/published/mock-pub-0001/student"), "作业详情")
        self.assertIsInstance(hw_detail, dict)
        self.assertEqual(hw_detail["id"], "mock-pub-0001")

        q_detail = unwrap(request_json(self.client, "/api/course/homeworkQuestions/mock-question-0001/student/detail"), "题目详情")
        self.assertIsInstance(q_detail, dict)
        self.assertEqual(q_detail["id"], "mock-question-0001")


if __name__ == "__main__":
    unittest.main()
