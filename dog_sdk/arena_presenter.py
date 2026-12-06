"""Game facts, audience intents, and the Vbot host's scripted performance cues."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Cue:
    text: str
    action: str = "nod"
    expression: str = "welcome"


RULES = (
    Cue("我是海港解说大瓜！蓝色循环，最多三位船长一起捞垃圾。蓝车会来捣乱。"),
    Cue("右边绿区收泡沫，紫区收白网和绿网，红区收瓶盖。推错区得零分，还能推回来。",
        "scan", "think"),
    Cue("车身碰到外围珊瑚礁或漩涡，会红闪罚停三秒。恢复操作后，趁脱困保护赶紧驶离。",
        "shake_head", "concern"),
    Cue("看裁判屏上的倒计时和积分。时间到，分最高的船长获胜。船长们，出发！",
        "cheer_wiggle", "cheer"),
)

RULES_EN = (
    Cue("I'm Dagua, your Blue Cycle host! Up to three captains push litter into the sorting zones. Watch out for the mischievous blue rover."),
    Cue("Foam goes in the green zone, white and green nets in purple, and bottle caps in red. A wrong bin earns zero points.", "scan", "think"),
    Cue("Touch the outer reef or whirlpool and your rover stops for three seconds. Use the recovery window to get clear.", "shake_head", "concern"),
    Cue("The scoreboard shows your points and time left. Highest score wins. Ready, captains? Let's clean up!", "cheer_wiggle", "cheer"),
)
RULES_KO = (
    Cue("안녕하세요, 블루 사이클 진행자 다과입니다. 최대 세 명이 쓰레기를 밀어서 분리합니다. 파란 차는 방해하러 올 거예요."),
    Cue("초록 구역에는 스티로폼, 보라 구역에는 흰색과 초록색 그물, 빨간 구역에는 병뚜껑을 넣으세요. 잘못 넣으면 점수가 없습니다.", "scan", "think"),
    Cue("암초나 소용돌이에 닿으면 차가 삼 초 동안 멈춥니다. 다시 움직일 수 있을 때 빠져나오세요.", "shake_head", "concern"),
    Cue("점수판에 남은 시간이 표시됩니다. 시간이 끝났을 때 점수가 가장 높은 사람이 이겨요!", "cheer_wiggle", "cheer"),
)

INTRO = Cue("我是大瓜，蓝色循环的海港解说。我会报比分，也能看看面前有什么。想玩的话，问我游戏规则！")
INTRO_EN = Cue("I'm Dagua, the Blue Cycle host. I can explain the rules, call the score, or look around the arena with you.")
AWAKE = Cue("大瓜在。说吧，船长！")
AWAKE_EN = Cue("I'm here, captain. Go ahead!")
_WAKE = re.compile(r"^[\W_]*(?:(?P<zh>大[\W_]*瓜[\W_]*大[\W_]*瓜)|he[iy][\W_]*sirie?(?![a-z])|헤이\s*시리)[\W_]*", re.IGNORECASE)
DIALOGUE_IDLE_S = 18.0

HOST_SYSTEM = (
    "你是蓝色循环海洋清理游戏的机器狗主持人，名字叫大瓜（Dagua）。"
    "你活泼、幽默、友好。用提问者当前使用的语言回答，英文提问用英语，中文提问用中文。"
    "回答用自然口语，最多两句，中文不超过八十字，英文不超过四十词。"
    "比赛事实以给出的裁判信息为准，无法确认时直说。不要编造得分、赛果或人的姓名。"
    "用户要求看画面时，只描述图中看得到的内容。人物称呼以本机辨认工具为准。只说台词，不输出动作标签。"
)

_TRASH_COUNTS = (("foam_count", "泡沫"), ("fishing_net_count", "渔网"), ("bottle_cap_count", "瓶盖"))
_NUMBER = {f"A{i}": f"地瓜{i}号" for i in range(1, 5)}
_VOICE_COMMANDS = {
    "host_on": ("进入主持人模式", "进入主持模式", "开启主持人模式", "恢复主持", "开始主持",
                "enter host mode", "start hosting", "resume hosting", "host mode on", "진행자 모드 켜 줘", "진행자 모드 시작"),
    "host_off": ("退出主持人模式", "退出主持模式", "关闭主持人模式", "停止主持", "暂停主持",
                 "exit host mode", "stop hosting", "leave host mode", "host mode off", "진행자 모드 꺼 줘", "진행자 모드 종료"),
    "follow": ("跟着我", "跟我走", "跟随我", "开始跟随", "follow me", "come with me", "start following me", "따라와", "나를 따라와"),
    "follow_stop": ("取消跟随", "停止跟随", "停下", "别跟了", "别跟着我", "不用跟我了",
                    "stop following", "stop following me", "cancel follow", "cancel following", "따라오지 마", "따라오기 중지"),
    "quiet": ("停一下", "等一下", "别说了", "暂停一下", "先听我说",
              "stop talking", "hold on", "wait a second", "잠깐만", "말 그만"),
}


class WakeWord:
    """Hold the audience's conversational turn until the venue goes quiet."""

    def __init__(self) -> None:
        self._until = 0.0

    def reset(self) -> None:
        self._until = 0.0

    def active(self, now: float) -> bool:
        return self._until > now

    def open(self, now: float) -> None:
        self._until = now + DIALOGUE_IDLE_S

    def accept(self, text: str, now: float) -> Cue | str | None:
        match = _WAKE.match(text)
        if match:
            self.open(now)
            request = text[match.end():].strip()
            return request or (AWAKE if match.group("zh") else AWAKE_EN)
        if self.active(now):
            self.open(now)
            return text
        return None

    def reply_finished(self, now: float) -> None:
        if self._until:
            self.open(now)


def wakes_host(text: str) -> bool:
    return _WAKE.match(text) is not None


def speech_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def english(text: str) -> bool:
    return bool(re.search("[a-z]", text, re.IGNORECASE)) and not re.search("[\u3400-\u9fff]", text)


def korean(text: str) -> bool:
    return bool(re.search("[\uac00-\ud7a3]", text))


def speakable_segments(chunks: Iterable[str]) -> Iterator[str]:
    """Flush useful clauses while the model continues generating."""
    pending = ""
    for chunk in chunks:
        pending += re.sub(r"[*#`\[\]]", "", chunk)
        pending = re.sub(r"<think>.*?</think>", "", pending, flags=re.DOTALL).lstrip()
        if "<" in pending:
            continue
        while pending:
            ending = re.search(r"[。！？!?]|\.(?=\s|$)|(?<=.{9})[，；]", pending)
            if ending and ending.end() > 3:
                split = ending.end()
            elif len(pending) > 90 and " " in pending[:80]:
                split = pending.rfind(" ", 40, 80)
                if split < 0:
                    break
            elif len(pending) > 45 and not re.search(r"[a-z ]", pending, re.IGNORECASE):
                split = 39
            else:
                break
            line, pending = pending[:split].strip(), pending[split:].lstrip()
            if "://" not in line:
                yield line
    pending = pending.strip()
    if pending and "<" not in pending and "://" not in pending:
        yield pending


def immediate_command(text: str) -> str | None:
    key = speech_key(text)
    if key.startswith("please"):
        key = key[6:]
    key = re.sub(r"^(?:请|帮我)|(?:please|吧|好吗|一下)$", "", key)
    return next((name for name, options in _VOICE_COMMANDS.items()
                 if any(key == speech_key(option) for option in options)), None)


def speech_intent(text: str) -> str:
    key = speech_key(text)
    phrases = (
        ("rules", ("游戏规则", "规则是什么", "规则是啥", "玩法", "怎么玩", "怎么计分", "怎么开始",
                   "how do i play", "how to play", "how do we play", "game rules", "what are the rules", "explain the rules",
                   "게임 규칙", "어떻게 하는", "규칙이 뭐")),
        ("face", ("认识我", "我是谁", "面前是谁", "能认出我", "do you know me", "who am i", "recognize me", "내가 누군지 알아")),
        ("vision", ("看到了什么", "看见什么", "看到什么", "这是什么", "看看我", "看一下", "看前面", "用你的摄像头",
                    "what can you see", "what do you see", "look in front", "what is this", "look at me", "use your camera",
                    "뭐가 보여", "카메라로 봐", "앞에 뭐가")),
        ("score", ("比分", "谁领先", "谁赢", "还剩多久", "还有多久", "多少分", "得了几分", "比赛开始了吗",
                   "the score", "who is winning", "who won", "how much time", "who is ahead", "has the match started",
                   "현재 점수", "누가 이기고", "시간이 얼마나")),
        ("intro", ("你是谁", "你叫什么", "自我介绍", "who are you", "what is your name", "introduce yourself")),
        ("capabilities", ("你会什么", "你能做什么", "有什么功能", "工具列表",
                          "what can you do", "what tools", "your capabilities")),
    )
    return next((name for name, options in phrases if any(speech_key(option) in key for option in options)), "chat")


def _points(snapshot: dict[str, Any], car: str) -> int:
    return max(0, int(snapshot.get("cars", {}).get(car, {}).get("score", 0)))


def _is_player(slot: dict[str, Any]) -> bool:
    mode = slot.get("control_mode")
    return mode == "human" or (mode != "ai" and slot.get("role") == "player")


def status_line(snapshot: dict[str, Any] | None, *, en: bool = False) -> str:
    if snapshot is None:
        return "I've lost the referee feed for a moment. Ask me again in a bit." if en else "我刚和裁判失去联系，等我连上，就告诉你比分。"
    phase = snapshot.get("match_state")
    if phase == "idle":
        return "The referee is waiting for the captains to get ready." if en else "这局还没开赛，裁判正在等船长们就位。"
    if phase == "preparing":
        return "The referee is setting up the arena." if en else "裁判正在准备场地，准备好就开赛。"
    seats = snapshot.get("cars", {})
    active = [car for car in _NUMBER if _is_player(seats.get(car, {})) and
              (seats[car].get("claimed_by") or _points(snapshot, car))]
    left = max(0, int(math.ceil(float(snapshot.get("remaining_s", 0)))))
    if en:
        scores = ", ".join(f"Rover {car[1:]} has {_points(snapshot, car)} points" for car in active) or "No points yet"
        if phase == "finished":
            return f"Time's up! {scores}."
        if phase == "paused":
            return f"The match is paused. {scores}."
        return f"{left} seconds left. {scores}."
    scores = "，".join(f"{_NUMBER[car]}{_points(snapshot, car)}分" for car in active)
    scores = scores or "目前还没有玩家得分"
    if phase == "finished":
        return f"比赛结束了。裁判记录是，{scores}。"
    if phase == "paused":
        return f"比赛暂停。当前{scores}。"
    return f"还有{left}秒。当前{scores}。"


def match_cues(previous: dict | None, current: dict) -> list[Cue]:
    """React to confirmed changes in referee snapshots from the same running match."""
    if previous is None or previous.get("match_state") != "running" or current.get("match_state") != "running":
        return []
    if current.get("elapsed_s", 0) < previous.get("elapsed_s", 0):
        return []
    before = previous.get("cars", {})
    now = current.get("cars", {})
    awarded = []
    players = [car for car in _NUMBER if _is_player(now.get(car, {}))]
    for car in players:
        delta = _points(current, car) - _points(previous, car)
        if delta <= 0:
            continue
        kinds = [name for key, name in _TRASH_COUNTS
                 if now.get(car, {}).get(key, 0) > before.get(car, {}).get(key, 0)]
        prop = f"回收{'和'.join(kinds)}" if kinds else "成功完成回收"
        awarded.append(f"{_NUMBER[car]}{prop}，加{delta}分")
    if awarded:
        return [Cue("！".join(awarded) + "！这片海又轻松了一点！", "cheer_wiggle", "cheer")]
    for car in players:
        if car not in before or car not in now:
            continue
        if before[car].get("penalty_state") != "PENALTY" and now[car].get("penalty_state") == "PENALTY":
            return [Cue(f"{_NUMBER[car]}触险停船。别急，等保护亮了再开出去！", "shake_head", "concern")]
    if float(previous.get("remaining_s", 0)) > 15 >= float(current.get("remaining_s", 0)) > 0:
        return [Cue("最后十五秒！能多捞一件，今天的海龟就多笑一下！", "nod", "cheer")]
    return []
