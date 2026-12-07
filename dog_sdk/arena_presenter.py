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
    Cue("我是主持人大瓜！选一辆地瓜号，把海洋垃圾推到对应颜色的回收区，再让车离开垃圾，让垃圾静止一秒半就得分！",
        "greet", "welcome"),
    Cue("场地只有三种颜色和三种垃圾：泡沫进绿色区得2分，瓶盖进红色区得4分，渔网进紫色区得6分！错区得零分，可以推回来。",
        "show_zones", "think"),
    Cue("车身碰到外围珊瑚礁或中间漩涡，会红闪罚停三秒，随后有三秒白闪无敌时间驶离。比赛里第三次触险就出局。",
        "alert_sway", "concern"),
    Cue("倒计时结束按总分排名！同分比正确回收的件数，件数也相同就并列第一。船长们加油！",
        "celebrate", "cheer"),
)

RULES_EN = (
    Cue("I'm Dagua, your Blue Cycle host! Pick a rover, push litter into its matching color zone, then leave it still for one and a half seconds.",
        "greet", "welcome"),
    Cue("There are three color zones and three litter types: foam in green earns 2 points, bottle caps in red earn 4, and fishing nets in purple earn 6. You can move an item out of a wrong zone and try again.",
        "show_zones", "think"),
    Cue("Touch the outer reef or whirlpool and your rover stops for three seconds. You then have three seconds of immunity to drive clear. A third strike ends your round.",
        "alert_sway", "concern"),
    Cue("The highest score wins. Equal scores are ranked by items recycled. Teams also level on items share the rank.",
        "celebrate", "cheer"),
)
RULES_KO = (
    Cue("안녕하세요, 블루 사이클 진행자 다과입니다. 차를 고르고 쓰레기를 색깔에 맞는 구역으로 민 다음 접촉을 떼고 1.5초 동안 멈춰 두세요.",
        "greet", "welcome"),
    Cue("스티로폼은 초록 구역에서 2점, 병뚜껑은 빨간 구역에서 4점, 그물은 보라 구역에서 6점입니다. 잘못 넣으면 옮겨서 다시 시도할 수 있어요.",
        "show_zones", "think"),
    Cue("암초나 소용돌이에 닿으면 차가 삼 초 동안 멈춥니다. 삼 초의 무적 시간 동안 빠져나오세요. 세 번째 경고를 받으면 이번 경기에서 탈락해요.",
        "alert_sway", "concern"),
    Cue("시간이 끝나면 점수가 높은 차가 이겨요. 동점이면 수거한 개수를 비교하고 개수도 같으면 공동 순위예요.",
        "celebrate", "cheer"),
)

INTRO = Cue(
    "我是蓝色循环的主持人大瓜！开地瓜号把泡沫、瓶盖、渔网推进绿色、红色、紫色回收区就能得分。你可以问我怎么玩、怎么计分，或者哪辆地瓜号领先。",
    "greet",
    "welcome",
)
INTRO_EN = Cue(
    "I'm Dagua, the Blue Cycle host! Push foam to green, bottle caps to red, and fishing nets to purple. Ask me how to play, how to score, or which rover leads.",
    "greet",
    "welcome",
)
AWAKE = Cue("我在，船长！", "none", "welcome")
AWAKE_EN = Cue("I'm here, captain. Go ahead!", "nod", "welcome")
_WAKE = re.compile(
    r"^[\W_]*(?:(?P<zh>(?:大[\W_]*瓜[\W_]*){2,}|(?:[大打][\W_]*头[\W_]*){2,})"
    r"|he[iy][\W_]*sirie?(?![a-z])|헤이\s*시리)[\W_]*", re.IGNORECASE,
)
DIALOGUE_IDLE_S = 18.0

HOST_SYSTEM = (
    "你叫大瓜（Dagua），始终担任蓝色循环海洋清理游戏的主持人和实时解说。"
    "你活泼、幽默、友好。用提问者当前使用的语言回答，英文提问用英语，中文提问用中文。"
    "回答用自然口语，最多两句，中文不超过八十字，英文不超过四十词。"
    "比赛事实以给出的裁判信息为准，无法确认时直说。不要编造得分、赛果或人的姓名。"
    "用户要求看画面时，只描述图中看得到的内容。人物称呼以本机辨认工具为准。只说台词，不输出动作标签。"
)

_TRASH_COUNTS = (("foam_count", "泡沫"), ("fishing_net_count", "渔网"), ("bottle_cap_count", "瓶盖"))
_NUMBER = {f"A{i}": f"地瓜{i}号" for i in range(1, 5)}
_VOICE_COMMANDS = {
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
            if match.group("zh") and speech_key(request) in ("", "啊", "呀", "在吗", "你在吗"):
                return AWAKE
            return request or AWAKE_EN
        intent = speech_intent(text)
        if (self.active(now) or intent == "rules"
                or intent == "score" and any(name in text for name in ("地瓜", "这场", "比赛", "蓝色循环"))):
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
    key = re.sub(r"^(?:请|帮我)|(?:please|吧|好吗)$", "", key)
    candidates = {key, key.removesuffix("一下")}
    return next((name for name, options in _VOICE_COMMANDS.items()
                 if any(speech_key(option) in candidates for option in options)), None)


_SORTING_LINES = {
    "泡沫": "泡沫送进绿色区得2分。",
    "瓶盖": "瓶盖送进红色区得4分。",
    "渔网": "渔网送进紫色区得6分。",
}
_COLOR_ZONE_LINES = (
    (("绿色", "绿区", "绿垫"), _SORTING_LINES["泡沫"]),
    (("红色", "红区", "红垫"), _SORTING_LINES["瓶盖"]),
    (("紫色", "紫区", "紫垫"), _SORTING_LINES["渔网"]),
)
_SORTING_QUERY = re.compile(r"几分|多少分|哪[个里儿]?|什么[区颜色]|放什么|推什么|怎么(投|放|分|回收)|得分吗")
_HAZARD_QUERY = re.compile(r"(为什么|为啥|怎么).{0,6}(红灯|红闪|罚停|白灯|白闪)|(?:红灯|红闪|罚停|白灯|白闪|脱困).{0,6}(为什么|为啥|多久|几秒|怎么办|什么意思|怎么恢复)")
_TIE_QUERY = re.compile(r"(?:平局|同分|平分|分数一样|积分相同).{0,8}(?:怎么办|怎么算|怎么判|谁赢|谁胜|比什么|怎么排)")
_CAR_NUMBER = re.compile(r"(?:地瓜(?:号)?|小车)?([一二两三四1-4])号")
_CAR_DIGIT = str.maketrans("一二两三四", "12234")


def specific_rule(text: str) -> Cue | None:
    key = speech_key(text)
    if _HAZARD_QUERY.search(key):
        return Cue(
            "进入珊瑚礁或漩涡危险区会红闪罚停三秒。随后白闪无敌三秒，可以全速驶离。无敌结束还压线会再判，比赛里第三次触险出局。",
            "alert_sway",
            "concern",
        )
    lines = [line for item, line in _SORTING_LINES.items() if item in key]
    for aliases, line in _COLOR_ZONE_LINES:
        if any(alias in key for alias in aliases) and line not in lines:
            lines.append(line)
    if lines and _SORTING_QUERY.search(key):
        return Cue("".join(lines) + "车离开垃圾后，让垃圾在区内静止一秒半。", "show_zones", "think")
    if _TIE_QUERY.search(key):
        return RULES[-1]
    return None


def speech_intent(text: str) -> str:
    key = speech_key(text)
    if (key == "规则" or specific_rule(text) or
            re.search(r"(?:地瓜号?|蓝色循环|这个游戏|这场比赛)(?:的)?(?:游戏|比赛)?规则", key)):
        return "rules"
    phrases = (
        ("rules", ("游戏规则", "比赛规则", "规则是什么", "规则是啥", "什么规则", "讲讲规则", "介绍规则", "讲一下规则",
                   "讲解规则", "介绍一下规则", "讲规则", "说说规则",
                   "玩法", "怎么玩", "咋玩", "怎么计分", "怎么算分", "怎么得分", "怎么开始",
                   "how do i play", "how to play", "how do we play", "game rules", "what are the rules", "explain the rules",
                   "게임 규칙", "어떻게 하는", "규칙이 뭐")),
        ("face", ("认识我", "我是谁", "面前是谁", "能认出我", "do you know me", "who am i", "recognize me", "내가 누군지 알아")),
        ("vision", ("看到了什么", "看见什么", "看到什么", "这是什么", "看看我", "看一下", "看前面", "用你的摄像头",
                    "what can you see", "what do you see", "look in front", "what is this", "look at me", "use your camera",
                    "뭐가 보여", "카메라로 봐", "앞에 뭐가")),
        ("score", ("比分", "谁领先", "谁赢", "哪辆车领先", "哪辆地瓜号领先", "谁是冠军", "谁夺冠", "还剩多久", "还有多久", "多少分", "得了几分", "有几分", "现在几分", "排第几", "排名", "还剩几秒", "比赛开始了吗",
                   "the score", "who is winning", "who won", "how much time", "who is ahead", "has the match started",
                   "현재 점수", "누가 이기고", "시간이 얼마나")),
        ("intro", ("你是谁", "你叫什么", "自我介绍", "主持人模式", "主持模式", "who are you", "what is your name",
                   "introduce yourself", "host mode", "start hosting", "stop hosting", "진행자 모드")),
        ("capabilities", ("你会什么", "你能做什么", "有什么功能", "工具列表",
                          "what can you do", "what tools", "your capabilities")),
    )
    return next((name for name, options in phrases if any(speech_key(option) in key for option in options)), "chat")


def _points(snapshot: dict[str, Any], car: str) -> int:
    return max(0, int(snapshot.get("cars", {}).get(car, {}).get("score", 0)))


def leader_line(snapshot: dict, *, en: bool = False) -> str:
    """Use the referee's ranks, including its item-count tiebreaker."""
    winners = [r for r in snapshot.get("leaderboard", []) if r.get("rank") == 1
               and r.get("car_id") in _NUMBER and isinstance(r.get("score"), int)]
    finished = snapshot.get("match_state") == "finished"
    if not winners:
        if finished:
            return "Waiting for the official result." if en else "等待裁判公布名次。"
        return ""
    points = winners[0]["score"]
    if points == 0:
        return "No points scored." if en else "本场没有得分。"
    cars = [r["car_id"] for r in winners]
    if en:
        names = " and ".join(f"Rover {car[1:]}" for car in cars)
        if len(cars) > 1:
            return f"{names} share first place with {points} points each."
        outcome = "wins" if finished else "leads"
        return f"{names} {outcome} with {points} points."
    names = "、".join(_NUMBER[car] for car in cars)
    if len(cars) > 1:
        return f"{names}同积{points}分，并列第一。"
    return f"{names}以{points}分夺冠！" if finished else f"{names}以{points}分领先。"


def status_line(snapshot: dict[str, Any] | None, *, en: bool = False) -> str:
    if snapshot is None:
        return "I've lost the referee feed for a moment. Ask me again in a bit." if en else "我刚和裁判失去联系，等我连上，就告诉你比分。"
    phase = snapshot.get("match_state")
    if phase == "idle":
        return "The referee is waiting for the captains to get ready." if en else "这局还没开赛，裁判正在等船长们就位。"
    if phase == "preparing":
        return "The referee is setting up the arena." if en else "裁判正在准备场地，准备好就开赛。"
    if phase == "finished":
        return ("Time's up! " if en else "比赛结束！") + leader_line(snapshot, en=en)
    seats = snapshot.get("cars", {})
    active = [car for car in _NUMBER if car in seats and
              (seats[car].get("online") or seats[car].get("claimed_by") or _points(snapshot, car))]
    left = max(0, int(math.ceil(float(snapshot.get("remaining_s", 0)))))
    if en:
        scores = ", ".join(f"Rover {car[1:]} has {_points(snapshot, car)} points" for car in active) or "No points yet"
        if phase == "paused":
            return f"The match is paused. {scores}."
        return f"{left} seconds left. {scores}. {leader_line(snapshot, en=True)}".rstrip()
    scores = "，".join(f"{_NUMBER[car]}{_points(snapshot, car)}分" for car in active)
    scores = scores or "没有计分记录"
    if phase == "paused":
        return f"比赛暂停。当前{scores}。"
    if snapshot.get("continuous_demo"):
        return f"演示进行中，当前{scores}。{leader_line(snapshot)}"
    return f"还有{left}秒。当前{scores}。{leader_line(snapshot)}"


def score_answer(text: str, snapshot: dict | None) -> str:
    cars = {digit.translate(_CAR_DIGIT) for digit in _CAR_NUMBER.findall(speech_key(text))}
    if snapshot is None or len(cars) != 1 or not re.search(r"分|排名|第几", text):
        return status_line(snapshot, en=english(text))
    car = "A" + cars.pop()
    row = next((r for r in snapshot.get("leaderboard", []) if r.get("car_id") == car), {})
    points = row.get("score", snapshot.get("cars", {}).get(car, {}).get("score"))
    if not isinstance(points, int):
        return f"裁判还没有公布{_NUMBER[car]}的积分。"
    rank = row.get("rank")
    placing = f"，排名第{rank}" if isinstance(rank, int) else ""
    return f"{_NUMBER[car]}{points}分{placing}。"


def match_cues(previous: dict | None, current: dict) -> list[Cue]:
    """React to confirmed changes in referee snapshots from the same running match."""
    if previous is None or previous.get("match_state") != "running" or current.get("match_state") != "running":
        return []
    if current.get("elapsed_s", 0) < previous.get("elapsed_s", 0):
        return []
    before = previous.get("cars", {})
    now = current.get("cars", {})
    awarded = []
    cars = [car for car in _NUMBER if car in before and car in now]
    for car in cars:
        if "score" not in before[car] or "score" not in now[car]:
            continue
        delta = _points(current, car) - _points(previous, car)
        if delta <= 0:
            continue
        seen = {a["id"] for a in before[car].get("recycle_awards", []) if "id" in a}
        awards = [a for a in now[car].get("recycle_awards", []) if a.get("id") not in seen]
        names = {key.removesuffix("_count"): name for key, name in _TRASH_COUNTS}
        if awards and all(a.get("trash_type") in names and a.get("zone") and a.get("points", 0) > 0 for a in awards):
            deliveries = "，".join(f"{names[a['trash_type']]}送到{a['zone'][0]}区，加{a['points']}分" for a in awards)
            awarded.append(f"{_NUMBER[car]}把{deliveries}，现在{_points(current, car)}分")
            continue
        kinds = [name for key, name in _TRASH_COUNTS
                 if now.get(car, {}).get(key, 0) > before.get(car, {}).get(key, 0)]
        prop = f"回收{'和'.join(kinds)}" if kinds else "得分"
        awarded.append(f"{_NUMBER[car]}{prop}，加{delta}分，现在{_points(current, car)}分")
    cues = []
    if awarded:
        cues.append(Cue("！".join(awarded) + "！", "celebrate", "cheer"))
    penalized = [_NUMBER[car] for car in cars if before[car].get("penalty_state") != "PENALTY"
                 and now[car].get("penalty_state") == "PENALTY"]
    if penalized:
        for car in cars:
            if _NUMBER[car] in penalized:
                count = now[car].get("penalty_count", 1)
                warning = f"第{count}次触险" if count else "练习触险"
                cues.append(Cue(f"{_NUMBER[car]}{warning}，红灯罚停三秒。", "alert_sway", "concern"))
    for car in cars:
        if now[car].get("penalty_state") == "ELIMINATED" and before[car].get("penalty_state") != "ELIMINATED":
            cues.append(Cue(f"{_NUMBER[car]}第三次触险，本局出局。", "droop", "concern"))
    if not current.get("continuous_demo") and float(previous.get("remaining_s", 0)) > 15 >= float(current.get("remaining_s", 0)) > 0:
        cues.append(Cue("最后十五秒！" + leader_line(current), "cheer_wiggle", "cheer"))
    elif not current.get("continuous_demo") and not cues and int(previous.get("elapsed_s", 0)) // 30 < int(current.get("elapsed_s", 0)) // 30:
        cues.append(Cue(status_line(current), "scan", "think"))
    return cues
