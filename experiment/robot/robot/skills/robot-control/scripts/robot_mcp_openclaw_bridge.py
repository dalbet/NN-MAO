#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import os
import re
import time
from difflib import SequenceMatcher
from urllib import error as urllib_error
from urllib import request as urllib_request


class HTTPError(Exception):
    def __init__(self, message: str, response_text: str = "", status_code: int | None = None):
        super().__init__(message)
        self.response_text = response_text
        self.status_code = status_code


JETSON_HOST = os.environ.get("JETSON_HOST", "192.168.31.40")
JETSON_PORT = int(os.environ.get("JETSON_PORT", "8080"))
JETSON_BASE = f"http://{JETSON_HOST}:{JETSON_PORT}"

TASKS_URL = f"{JETSON_BASE}/robot/tasks"
STATUS_URL = f"{JETSON_BASE}/robot/status"
EXECUTE_URL = f"{JETSON_BASE}/robot/execute"
RESET_URL = f"{JETSON_BASE}/robot/reset"
SCENE_INFO_URL = f"{JETSON_BASE}/robot/scene_info"

TASK_MAP = {
    "open_middle_drawer": {"en": "open the middle drawer of the cabinet", "zh": "打开中间抽屉", "keywords": ["打开中间抽屉", "中间抽屉", "open middle drawer", "middle drawer", "drawer middle"]},
    "put_bowl_on_stove": {"en": "put the bowl on the stove", "zh": "把碗放到炉子上", "keywords": ["把碗放到炉子上", "把碗放在炉子上", "put bowl on stove", "bowl on stove", "把碗放到灶台上"]},
    "put_wine_on_cabinet": {"en": "put the wine bottle on top of the cabinet", "zh": "把红酒瓶放到柜子上", "keywords": ["把红酒瓶放到柜子上", "把酒瓶放到柜子上","把红酒放柜子上", "put wine on cabinet", "wine bottle on cabinet"]},
    "open_top_drawer_put_bowl_inside": {"en": "open the top drawer and put the bowl inside", "zh": "打开顶部抽屉并把碗放进去", "keywords": ["打开顶部抽屉并把碗放进去", "碗放进顶部抽屉", "top drawer bowl inside", "open top drawer put bowl inside"]},
    "put_bowl_on_cabinet": {"en": "put the bowl on top of the cabinet", "zh": "把碗放到柜子上", "keywords": ["把碗放到柜子上", "把碗放在柜子上", "put bowl on cabinet", "bowl on cabinet"]},
    "push_plate_to_front_of_stove": {"en": "push the plate to the front of the stove", "zh": "把盘子推到炉子前面", "keywords": ["把盘子推到炉子前面", "push plate to front of stove", "plate front stove", "把盘子往前推"]},
    "put_cream_cheese_in_bowl": {"en": "put the cream cheese in the bowl", "zh": "把奶油奶酪放进碗里", "keywords": ["把奶油奶酪放进碗里", "cream cheese in bowl", "cheese in bowl", "奶酪放进碗里"]},
    "turn_on_stove": {"en": "turn on the stove", "zh": "打开炉子", "keywords": ["打开炉子", "开炉子", "turn on stove", "start stove", "打开灶台"]},
    "put_bowl_on_plate": {"en": "put the bowl on the plate", "zh": "把碗放到盘子上", "keywords": ["把碗放到盘子上", "把碗放在盘子上", "put bowl on plate", "bowl on plate"]},
    "put_wine_on_rack": {"en": "put the wine bottle on the rack", "zh": "把红酒瓶放到架子上", "keywords": ["把红酒瓶放到架子上", "把酒瓶放到架子上", "put wine on rack", "wine bottle on rack"]},
}

INTENT_KEYWORDS = {
    "scene": ["桌子上有什么", "桌上有什么", "场景", "scene", "what's on the table", "what is on the table", "看看桌子", "看下桌子", "当前有什么"],
    "status": ["状态", "busy", "在干嘛", "现在怎么样", "robot status", "机器人状态", "正在做什么"],
    "reset": ["重置", "复位", "reset", "归位", "回到初始", "重新开始"],
    "tasks": ["支持什么", "有哪些任务", "tasks", "可执行任务", "能做什么"],
}

COMPOSITE_GOALS = {
    "热奶酪": ["put_cream_cheese_in_bowl", "put_bowl_on_stove", "turn_on_stove"],
    "热一下奶酪": ["put_cream_cheese_in_bowl", "put_bowl_on_stove", "turn_on_stove"],
    "我想要热奶酪": ["put_cream_cheese_in_bowl", "put_bowl_on_stove", "turn_on_stove"],
    "heat cheese": ["put_cream_cheese_in_bowl", "put_bowl_on_stove", "turn_on_stove"],
    "heat the cream cheese": ["put_cream_cheese_in_bowl", "put_bowl_on_stove", "turn_on_stove"],
}




def normalize_text(text: str) -> str:
    text = text.strip().lower()
    text = text.replace("，", " ").replace("。", " ").replace(",", " ").replace(".", " ")
    text = text.replace("：", " ").replace(":", " ").replace("！", " ").replace("?", " ").replace("？", " ")
    text = re.sub(r"\s+", " ", text)
    return text


CANONICAL_SYNONYMS = {
    "open": ["打开", "拉开", "open", "pull open"],
    "put": ["放", "放到", "放在", "放进", "put", "place", "move"],
    "push": ["推", "推到", "往前推", "push"],
    "turn_on": ["打开", "开启", "turn on", "start", "开火", "点火"],
    "middle": ["中间", "中层", "middle"],
    "top": ["上面", "顶部", "上层", "top"],
    "drawer": ["抽屉", "drawer"],
    "cabinet": ["柜子", "橱柜", "cabinet"],
    "bowl": ["碗", "小碗", "bowl"],
    "plate": ["盘子", "盘", "plate"],
    "stove": ["炉子", "灶台", "炉灶", "stove"],
    "wine": ["红酒瓶", "酒瓶", "wine bottle", "wine"],
    "cheese": ["奶油奶酪", "奶酪", "cream cheese", "cheese"],
    "rack": ["架子", "置物架", "rack"],
    "inside": ["里面", "里边", "进去", "inside"],
    "front": ["前面", "前方", "front"],
}

TASK_FEATURES = {
    "open_middle_drawer": ["open", "middle", "drawer", "cabinet"],
    "put_bowl_on_stove": ["put", "bowl", "stove"],
    "put_wine_on_cabinet": ["put", "wine", "cabinet"],
    "open_top_drawer_put_bowl_inside": ["open", "top", "drawer", "put", "bowl", "inside"],
    "put_bowl_on_cabinet": ["put", "bowl", "cabinet"],
    "push_plate_to_front_of_stove": ["push", "plate", "front", "stove"],
    "put_cream_cheese_in_bowl": ["put", "cheese", "bowl", "inside"],
    "turn_on_stove": ["turn_on", "stove"],
    "put_bowl_on_plate": ["put", "bowl", "plate"],
    "put_wine_on_rack": ["put", "wine", "rack"],
}


def _contains_any(text: str, phrases: list[str]) -> bool:
    return any(normalize_text(p) in text for p in phrases)


def extract_canonical_tokens(user_text: str) -> set[str]:
    text = normalize_text(user_text)
    tokens: set[str] = set(text.split())
    for canonical, variants in CANONICAL_SYNONYMS.items():
        if _contains_any(text, variants):
            tokens.add(canonical)
    return tokens


def fuzzy_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_text(a), normalize_text(b)).ratio()


def score_task(user_text: str, task_id: str, task_info: dict) -> float:
    text = normalize_text(user_text)
    tokens = extract_canonical_tokens(user_text)
    score = 0.0

    for phrase in [task_info["zh"], task_info["en"], *task_info["keywords"]]:
        np = normalize_text(phrase)
        if np and np in text:
            score += 7.0
        ratio = fuzzy_ratio(text, np)
        if ratio >= 0.92:
            score += 10.0
        elif ratio >= 0.78:
            score += 5.0
        elif ratio >= 0.62:
            score += 2.5

    features = TASK_FEATURES.get(task_id, [])
    matched = sum(1 for feat in features if feat in tokens)
    score += matched * 3.0
    if features:
        score += (matched / len(features)) * 4.0

    char_hints = [
        ("抽屉", "open_middle_drawer", 2.5),
        ("抽屉", "open_top_drawer_put_bowl_inside", 2.5),
        ("碗", "put_bowl_on_stove", 2.0),
        ("碗", "put_bowl_on_cabinet", 2.0),
        ("碗", "put_bowl_on_plate", 2.0),
        ("盘", "push_plate_to_front_of_stove", 2.0),
        ("炉", "put_bowl_on_stove", 1.5),
        ("炉", "turn_on_stove", 2.0),
        ("酒", "put_wine_on_cabinet", 2.0),
        ("酒", "put_wine_on_rack", 2.0),
        ("奶酪", "put_cream_cheese_in_bowl", 2.0),
        ("架", "put_wine_on_rack", 1.5),
    ]
    for ch, target_task, bonus in char_hints:
        if ch in user_text and task_id == target_task:
            score += bonus

    return score


def map_text_to_task(user_text: str):
    scores = {task_id: score_task(user_text, task_id, info) for task_id, info in TASK_MAP.items()}
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_task, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0

    if best_score < 7.0:
        return None, {"reason": "low_confidence", "scores": scores, "top_candidates": ranked[:4]}
    if best_score - second_score < 1.8 and best_score < 12.0:
        return None, {"reason": "ambiguous", "scores": scores, "top_candidates": ranked[:4]}
    return best_task, {"reason": "matched", "scores": scores, "top_candidates": ranked[:4]}


def route_text_command(user_text: str) -> dict:
    text = normalize_text(user_text)
    tokens = extract_canonical_tokens(user_text)

    for phrase, sequence in COMPOSITE_GOALS.items():
        phrase_norm = normalize_text(phrase)
        if phrase_norm in text or fuzzy_ratio(text, phrase_norm) >= 0.75:
            return {"kind": "composite", "sequence": sequence, "matched_phrase": phrase}

    for intent, keywords in INTENT_KEYWORDS.items():
        for kw in keywords:
            kw_norm = normalize_text(kw)
            if kw_norm in text or fuzzy_ratio(text, kw_norm) >= 0.78:
                return {"kind": intent, "matched_keyword": kw}

    if {"stove", "turn_on"}.issubset(tokens):
        return {"kind": "execute", "task_id": "turn_on_stove", "detail": {"reason": "soft_rule"}}
    if {"cheese", "bowl"}.issubset(tokens):
        return {"kind": "execute", "task_id": "put_cream_cheese_in_bowl", "detail": {"reason": "soft_rule"}}
    if {"bowl", "stove"}.issubset(tokens):
        return {"kind": "execute", "task_id": "put_bowl_on_stove", "detail": {"reason": "soft_rule"}}
    if {"wine", "rack"}.issubset(tokens):
        return {"kind": "execute", "task_id": "put_wine_on_rack", "detail": {"reason": "soft_rule"}}
    if {"wine", "cabinet"}.issubset(tokens):
        return {"kind": "execute", "task_id": "put_wine_on_cabinet", "detail": {"reason": "soft_rule"}}

    task_id, detail = map_text_to_task(user_text)
    if task_id is None:
        return {"kind": "unsupported", "detail": detail}
    return {"kind": "execute", "task_id": task_id, "detail": detail}


def _http_json(url: str, method: str = "GET", payload=None, timeout: int = 20):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib_request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib_error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        raise HTTPError(f"HTTP {e.code} for {method} {url}", response_text=body, status_code=e.code) from e
    except urllib_error.URLError as e:
        raise RuntimeError(f"Network error for {method} {url}: {e.reason}") from e


def get_json(url: str):
    return _http_json(url, method="GET", timeout=20)


def post_json(url: str, payload=None, timeout=30):
    return _http_json(url, method="POST", payload=payload, timeout=timeout)


def summarize_final_status(status: dict | None) -> list[str]:
    if not status:
        return ["未拿到最终状态。"]
    updates = []
    verification = status.get("last_verification") or {}
    if verification:
        success = verification.get("task_success")
        confidence = verification.get("confidence")
        reason = verification.get("reason") or verification.get("visual_analysis") or verification.get("raw_analysis")
        if success is True:
            updates.append(f"视觉验证判定任务成功，置信度={confidence}。")
        elif success is False:
            updates.append(f"视觉验证判定任务未完成，置信度={confidence}，原因：{reason}")
    result = status.get("last_result") or {}
    if result.get("retrying"):
        updates.append(result.get("message", "任务验证失败，正在自动重试。"))
    elif result.get("message"):
        updates.append(result["message"])
    return updates or ["命令已执行完成或已回到空闲状态。"]


def poll_status(rounds=12, interval=1.0):
    updates = []
    last = None
    for _ in range(rounds):
        try:
            st = get_json(STATUS_URL)
            last = st
            if st.get("busy"):
                updates.append(f"正在执行操作… 当前任务={st.get('last_executed_task')}，尝试次数={st.get('attempt')}/{st.get('max_retries', 0) + 1}，已执行步数≈{st.get('last_task_steps')}")
                time.sleep(interval)
            else:
                updates.extend(summarize_final_status(st))
                break
        except Exception as e:
            updates.append(f"状态轮询失败：{e}")
            break
    return {"updates": updates, "final_status": last}


def execute_task_id(task_id: str, max_steps: int, max_retries: int, mid_verify: bool):
    accepted = post_json(EXECUTE_URL, {"task_id": task_id, "max_steps": max_steps, "max_retries": max_retries, "mid_verify": mid_verify})
    return {"accepted": accepted, "followup": poll_status()}


def execute_sequence(task_ids: list[str], max_steps: int, max_retries: int, mid_verify: bool):
    steps = []
    for task_id in task_ids:
        result = execute_task_id(task_id, max_steps=max_steps, max_retries=max_retries, mid_verify=mid_verify)
        steps.append({"task_id": task_id, "task_zh": TASK_MAP[task_id]["zh"], **result})
        final_status = (result.get("followup") or {}).get("final_status") or {}
        if final_status.get("last_task_success") is False:
            return {"ok": False, "message": f"组合任务在步骤 {task_id} 失败，已停止后续动作。", "steps": steps}
    return {"ok": True, "steps": steps}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", type=str)
    parser.add_argument("--task-id", type=str)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--tasks", action="store_true")
    parser.add_argument("--scene", action="store_true")
    parser.add_argument("--max-steps", type=int, default=240)
    parser.add_argument("--max-retries", type=int, default=1)
    parser.add_argument("--mid-verify", action="store_true")
    args = parser.parse_args()
    try:
        if args.status:
            out = get_json(STATUS_URL)
        elif args.reset:
            accepted = post_json(RESET_URL)
            out = {"accepted": accepted, "followup": poll_status()}
        elif args.tasks:
            out = get_json(TASKS_URL)
        elif args.scene:
            out = get_json(SCENE_INFO_URL)
        elif args.task_id:
            out = execute_task_id(args.task_id, max_steps=args.max_steps, max_retries=args.max_retries, mid_verify=args.mid_verify)
        elif args.text:
            route = route_text_command(args.text)
            kind = route["kind"]
            if kind == "status":
                out = get_json(STATUS_URL)
            elif kind == "reset":
                accepted = post_json(RESET_URL)
                out = {"accepted": accepted, "followup": poll_status()}
            elif kind == "tasks":
                out = get_json(TASKS_URL)
            elif kind == "scene":
                out = get_json(SCENE_INFO_URL)
            elif kind == "composite":
                sequence = route["sequence"]
                out = {"ok": True, "matched_goal": route["matched_phrase"], "sequence": sequence, "result": execute_sequence(sequence, max_steps=args.max_steps, max_retries=args.max_retries, mid_verify=args.mid_verify)}
            elif kind == "execute":
                task_id = route["task_id"]
                out = {"ok": True, "mapped_task_id": task_id, "mapped_task_zh": TASK_MAP[task_id]["zh"], "match_detail": route["detail"], **execute_task_id(task_id, max_steps=args.max_steps, max_retries=args.max_retries, mid_verify=args.mid_verify)}
            else:
                out = {"ok": False, "message": "无法可靠匹配到支持的固定任务。", "detail": route.get("detail", {}), "supported_task_ids": list(TASK_MAP.keys())}
        else:
            out = {"ok": False, "message": "请提供参数"}
    except Exception as e:
        out = {"ok": False, "error": str(e)}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
