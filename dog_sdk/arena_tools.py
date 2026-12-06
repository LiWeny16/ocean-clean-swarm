"""Small, typed tools exposed by the arena presenter's model endpoint."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from arena_presenter import immediate_command, speech_key
from model_commentary import ToolCall


def _tool(name: str, description: str, properties: dict | None = None) -> dict:
    properties = properties or {}
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(properties),
                           "additionalProperties": False},
        },
    }


GESTURES = {
    "nod": ("点头", "nod", "고개를 끄덕"),
    "shake_head": ("摇头", "shake your head", "고개를 저어"),
    "look_left": ("向左看", "往左看", "look left", "왼쪽을 봐"),
    "look_right": ("向右看", "往右看", "look right", "오른쪽을 봐"),
    "look_at_speaker": ("看着我", "看向我", "look at me", "나를 봐"),
    "droop": ("低头", "look down", "고개 숙여"),
    "cheer_wiggle": ("跳舞", "庆祝动作", "dance", "춤춰"),
    "stand": ("站起来", "站好", "stand up", "일어나"),
    "laydown": ("趴下", "lie down", "엎드려"),
    "turn": ("转圈", "转一下", "turn around", "한 바퀴 돌아"),
}

TOOLS = {
    tool["function"]["name"]: tool for tool in (
        _tool("get_game_state", "Read official phase, timer, human scores and recent referee events."),
        _tool("get_game_rules", "Read Blue Cycle rules, sorting zones and penalties."),
        _tool("get_host_state", "Read host mode, voice language support, and whether Dagua is currently following."),
        _tool("look_at_scene", "Take one fresh dog-camera frame to answer a question about the visible scene."),
        _tool("scan_objects", "Use local YOLO to count visible people and list nearby objects."),
        _tool("identify_speaker", "Check the front-facing speaker against the device's enrolled captain list."),
        _tool("play_gesture", "Perform an explicitly requested dog gesture in time with the spoken reply.",
              {"gesture": {"type": "string", "enum": list(GESTURES)}}),
        _tool("start_follow", "Begin following the requester after they explicitly ask to be followed and the arena is clear."),
        _tool("stop_follow", "Immediately release the current following target."),
        _tool("set_host_mode", "Enter or leave arena host mode on an explicit request.",
              {"enabled": {"type": "boolean"}}),
        _tool("list_tools", "List the capabilities Dagua can use during conversation."),
    )
}

CAPABILITY_LINE = (
    "我能报比分、读秒、讲规则，用自己的相机看现场、数人和辨认登记过的船长，"
    "也能跟着你走、取消跟随、做动作、切换主持模式。"
)
CAPABILITY_EN = (
    "I can call the score, explain the rules, look around, count people, recognize enrolled captains, "
    "follow you, stop, perform gestures, or switch host mode."
)

_ACTIONS = {
    "start_follow": "follow",
    "stop_follow": "follow_stop",
    "set_host_mode": {"host_on", "host_off"},
}


def select_tools(text: str, intent: str) -> list[dict]:
    """Keep the tool schema off ordinary small-talk requests."""
    key = speech_key(text)
    selected = {
        "score": ("get_game_state",),
        "rules": ("get_game_rules",),
        "face": ("identify_speaker",),
        "vision": ("look_at_scene", "scan_objects"),
        "capabilities": ("list_tools", "get_host_state"),
    }.get(intent, ())
    names = list(selected)
    if any(speech_key(word) in key for words in GESTURES.values() for word in words):
        names.append("play_gesture")
    if command := immediate_command(text):
        names.extend(name for name, expected in _ACTIONS.items()
                     if command == expected or isinstance(expected, set) and command in expected)
    if any(word in key for word in ("主持状态", "你在跟随", "whatareyoudoing", "areyoufollowing", "hoststatus")):
        names.append("get_host_state")
    if any(word in key for word in ("刚才", "谁得分", "小车在哪", "蓝车在哪", "剩下的垃圾",
                                   "whatjusthappened", "whoscored", "whereistherover", "litterisleft")):
        names.append("get_game_state")
    if any(word in key for word in ("几个人", "有多少人", "数一下", "countpeople", "howmanypeople")):
        names.append("scan_objects")
    return [TOOLS[name] for name in dict.fromkeys(names)]


def checked_args(call: ToolCall, utterance: str) -> dict[str, Any] | None:
    if call.name not in TOOLS:
        return None
    try:
        args = json.loads(call.arguments or "{}")
    except ValueError:
        return None
    if not isinstance(args, dict):
        return None
    if call.name == "play_gesture":
        gesture = args.get("gesture")
        if set(args) != {"gesture"} or not isinstance(gesture, str) or gesture not in GESTURES:
            return None
        key = speech_key(utterance)
        safe = gesture not in ("stand", "laydown", "turn") or any(
            key == speech_key(command) or key == "请" + speech_key(command) or key == "please" + speech_key(command)
            for command in GESTURES[gesture]
        )
        negate = any(word in key for word in ("别", "不要", "不用", "donot", "dont", "never", "하지마"))
        return args if safe and not negate and any(speech_key(word) in key for word in GESTURES[gesture]) else None
    if call.name == "set_host_mode":
        if set(args) != {"enabled"} or type(args["enabled"]) is not bool:
            return None
        expected = "host_on" if args["enabled"] else "host_off"
        return args if immediate_command(utterance) == expected else None
    if call.name in ("start_follow", "stop_follow") and immediate_command(utterance) != _ACTIONS[call.name]:
        return None
    return {} if not args else None


@dataclass(frozen=True)
class ToolResult:
    data: str
    image: bytes | None = None
    gesture: str | None = None
