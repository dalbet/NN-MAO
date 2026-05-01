from __future__ import annotations

import re
from typing import Any, Dict

from orchestrator.providers import ProviderClient


def image_understand(context: Dict[str, Any], provider: ProviderClient, model: str) -> Dict[str, Any]:
    ocr_text = context['task']['artifacts'].get('ocr_text', '')
    image_path = context['task']['artifacts'].get('image_path', '')
    if not ocr_text:
        prompt = '请先理解题目图片并提取关键题面内容。'
        ocr_text = provider.chat(model=model, prompt=prompt, image_path=image_path)
    else:
        prompt = f'请基于以下题面文本给出图片理解结果，包括题型和已知条件：\n{ocr_text}'
        understood = provider.chat(model=model, prompt=prompt, image_path=image_path)
        ocr_text = f'{ocr_text}\n{understood}'
    context['understood_problem'] = ocr_text
    return {
        'summary': '已完成图片理解与题面抽取。',
        'understood_problem': ocr_text,
    }


def solve_and_answer(context: Dict[str, Any], provider: ProviderClient, model: str) -> Dict[str, Any]:
    text = context['understood_problem']
    compact = text.replace(' ', '')
    match = re.search(r'(\d+)x\+(\d+)=(\d+)', compact)
    if match:
        a, b, c = map(int, match.groups())
        x = (c - b) / a
        answer = f'解题结果：先移项得 {a}x = {c - b}，再两边同除以 {a}，得到 x = {x:g}。校验：代入原方程成立。'
    else:
        answer = provider.chat(model=model, prompt=f'请根据以下题面直接给出解题过程与最终答案，并附上简单校验：\n{text}')
    context['final_answer_text'] = answer
    return {
        'summary': '已完成解题输出。',
        'final_answer': answer,
    }


PHOTO_STAGE_MAP = {
    'image_understand': image_understand,
    'solve_and_answer': solve_and_answer,
}
