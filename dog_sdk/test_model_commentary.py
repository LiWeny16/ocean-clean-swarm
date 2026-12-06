import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

from model_commentary import ModelCommentary


class ModelCommentaryTest(unittest.TestCase):
    def setUp(self):
        self.client = ModelCommentary("https://model.example/v1", "demo", "fixture-token")
        self.client._http.open = Mock()
        self.addCleanup(self.client.close)

    def mock_reply(self, line):
        data = json.dumps({"choices": [{"message": {"content": line}}]}).encode()
        self.client._http.open.return_value = io.BytesIO(data)

    def test_asks_for_event_comment_without_sending_the_official_text(self):
        self.mock_reply("海风都在给你摇尾巴！")
        self.assertEqual(self.client.generate("cheer"), "海风都在给你摇尾巴！")
        request = self.client._http.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://model.example/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture-token")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "demo")
        self.assertNotIn("fixture-token", request.data.decode())
        self.assertEqual(payload["messages"][1]["content"], "给正在操作小车的选手加油。")

    def test_bad_model_responses_are_optional(self):
        self.mock_reply("<think>analysis</think>冲呀！")
        self.assertIsNone(self.client.generate("welcome"))
        self.client._http.open.side_effect = HTTPError(
            "https://model.example/v1/chat/completions", 502, "Bad gateway", {}, None
        )
        self.assertIsNone(self.client.generate("scored"))
        self.assertIsNone(self.client.generate("unknown"))

    def test_newer_speech_cancels_a_pending_remark(self):
        generating = threading.Event()
        release = threading.Event()
        delivered = Mock()
        def generate(event):
            generating.set()
            self.assertTrue(release.wait(2))
            return "海风都在给你摇尾巴！"
        self.client.generate = generate
        self.client.after_speech("cheer", "比赛开始", delivered)
        self.assertTrue(generating.wait(1))
        self.client.after_speech("other", "更新的播报", delivered)
        release.set()
        for thread in threading.enumerate():
            if thread.name == "vbot-commentary":
                thread.join(2)
        delivered.assert_not_called()

    def test_configuration_is_opt_in_and_requires_https(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "commentary.local.json"
            self.assertIsNone(ModelCommentary.load(config))
            config.write_text(json.dumps({
                "base_url": "http://model.example/v1", "model": "demo", "api_key": "fixture-token"
            }), encoding="utf-8")
            self.assertIsNone(ModelCommentary.load(config))
