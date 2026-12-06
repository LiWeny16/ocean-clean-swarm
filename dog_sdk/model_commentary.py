"""Generate short extra commentary on Vbot using an OpenAI-compatible endpoint."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)
CONFIG_PATH = Path(__file__).with_name("commentary.local.json")

_SCENES = {
    "welcome": "比赛开始，热情招呼参赛选手。",
    "cheer": "给正在操作小车的选手加油。",
    "scored": "庆祝一次成功回收。",
    "penalty": "鼓励遇到困难的选手。",
    "victory": "为整场海洋清理比赛收尾。",
}
_REMARK = re.compile(r"[\u3400-\u9fff，。！？、…—]{4,35}")
_TIMEOUT_S = 3.0
_MIN_INTERVAL_S = 6.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ModelCommentary:
    def __init__(self, base_url: str, model: str, api_key: str) -> None:
        url = urllib.parse.urlsplit(base_url.strip())
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("Commentary requires a direct HTTPS base URL")
        if not model.strip() or not api_key.strip() or any(c.isspace() for c in api_key):
            raise ValueError("Model ID and API key must be configured")
        self._url = url.geturl().rstrip("/") + "/chat/completions"
        self._model = model.strip()
        self._key = api_key
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._busy = False
        self._closed = False
        self._next_request = 0.0

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> ModelCommentary | None:
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            client = cls(config["base_url"], config["model"], config["api_key"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Vbot model commentary configuration rejected (%s)", type(exc).__name__)
            return None
        logger.info("Vbot model commentary enabled for %s", client._model)
        return client

    def generate(self, event: str) -> str | None:
        scene = _SCENES.get(event)
        if scene is None:
            return None
        request = urllib.request.Request(
            self._url,
            data=json.dumps(
                {
                    "model": self._model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "你是海洋垃圾分类赛的机器狗解说。说一句简短有趣的现场点评，"
                                "只用简体中文和常用中文标点，最多二十五字。"
                                "不猜比分、选手姓名或具体赛况，不写动作说明。"
                            ),
                        },
                        {"role": "user", "content": scene},
                    ],
                    "max_tokens": 96,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "stream": False,
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self._http.open(request, timeout=_TIMEOUT_S) as response:
                result = json.loads(response.read(64 * 1024))
            remark = result["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as exc:
            logger.warning("Vbot commentary provider returned HTTP %s", exc.code)
            return None
        except (OSError, ValueError, AttributeError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Vbot commentary response unavailable (%s)", type(exc).__name__)
            return None
        return remark if _REMARK.fullmatch(remark) else None

    def after_speech(self, event: str, text: str, speak: Callable[[str], None]) -> None:
        """Let current game announcements finish before adding one optional remark."""
        now = time.monotonic()
        with self._lock:
            self._cancel.set()
            if self._closed or self._busy or now < self._next_request or event not in _SCENES:
                return
            self._cancel = threading.Event()
            cancel = self._cancel
            self._busy = True
            self._next_request = now + _MIN_INTERVAL_S
        estimated_speech_end = now + min(7.0, 0.4 + len(text) / 5.5)
        threading.Thread(
            target=self._deliver,
            args=(event, estimated_speech_end, cancel, speak),
            daemon=True,
            name="vbot-commentary",
        ).start()

    def _deliver(
        self,
        event: str,
        speak_after: float,
        cancel: threading.Event,
        speak: Callable[[str], None],
    ) -> None:
        try:
            remark = self.generate(event)
            if remark and not cancel.wait(max(0.0, speak_after - time.monotonic())):
                speak(remark)
        finally:
            with self._lock:
                self._busy = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel.set()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    client = ModelCommentary.load()
    line = client.generate("cheer") if client else None
    if line is None:
        raise SystemExit("Model commentary did not return a usable line")
    print(line)
