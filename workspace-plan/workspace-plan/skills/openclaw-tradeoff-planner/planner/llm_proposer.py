from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from runtime.common import utc_now_iso

ENV_BASE_URL = 'OPENCLAW_PLANNER_LLM_BASE_URL'
ENV_MODEL = 'OPENCLAW_PLANNER_LLM_MODEL'
ENV_API_KEY = 'OPENCLAW_PLANNER_LLM_API_KEY'
ENV_TIMEOUT = 'OPENCLAW_PLANNER_LLM_TIMEOUT'

ALLOWED_STAGE_KINDS = [
    'ingest',
    'perception',
    'compression',
    'retrieval',
    'reasoning',
    'planning',
    'generation',
    'verification',
]


def _extract_json_object(text: str) -> Dict[str, Any] | None:
    text = (text or '').strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
        return payload if isinstance(payload, dict) else None
    except Exception:
        pass
    start = text.find('{')
    end = text.rfind('}')
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(text[start:end + 1])
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def llm_proposal_enabled(request: Dict[str, Any] | None = None) -> bool:
    request = request or {}
    planner_options = request.get('planner_options', {}) if isinstance(request, dict) else {}
    mode = str(planner_options.get('llm_proposal', 'auto')).lower()
    if mode in {'disable', 'false', 'off', '0'}:
        return False
    if request.get('task_graph') or request.get('task_graph_proposal'):
        return False
    if mode in {'force', 'true', 'on', '1'}:
        return True
    return bool(os.environ.get(ENV_BASE_URL) and os.environ.get(ENV_MODEL))


def propose_task_graph_with_llm(request: Dict[str, Any], signals: Dict[str, float], stage_library: Dict[str, Any] | None = None) -> Dict[str, Any]:
    explicit = request.get('task_graph_proposal')
    if isinstance(explicit, dict):
        return {
            'enabled': True,
            'used': True,
            'source': 'request.task_graph_proposal',
            'proposal': explicit,
            'model': 'request_inline',
            'created_at': utc_now_iso(),
            'error': '',
        }

    if not llm_proposal_enabled(request):
        return {
            'enabled': False,
            'used': False,
            'source': 'disabled',
            'proposal': None,
            'model': '',
            'created_at': utc_now_iso(),
            'error': '',
        }

    base_url = str(os.environ.get(ENV_BASE_URL, '')).rstrip('/')
    model = str(os.environ.get(ENV_MODEL, '')).strip()
    if not base_url or not model:
        return {
            'enabled': True,
            'used': False,
            'source': 'missing_env',
            'proposal': None,
            'model': model,
            'created_at': utc_now_iso(),
            'error': f'需要环境变量 {ENV_BASE_URL} 和 {ENV_MODEL}',
        }

    timeout = float(os.environ.get(ENV_TIMEOUT, '12') or 12)
    headers = {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
    }
    api_key = os.environ.get(ENV_API_KEY)
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    task = str(request.get('task') or '')
    templates = []
    if isinstance(stage_library, dict):
        for item in stage_library.get('templates', [])[:8]:
            if isinstance(item, dict):
                templates.append({
                    'id': item.get('id', ''),
                    'display_name': item.get('display_name', ''),
                    'operations': item.get('operations', []),
                    'match_keywords': item.get('match_keywords', [])[:6],
                })

    system_prompt = (
        '你是一个严格输出 JSON 的任务图规划器。'
        '请根据任务文本生成 DAG 任务图，不要输出 markdown，不要解释。'
        '只允许使用这些 kind：' + ', '.join(ALLOWED_STAGE_KINDS) + '。'
        '输出格式必须是一个 JSON 对象，包含 stages 字段。'
        '每个 stage 必须包含 id, kind, display_name, parents, requirements, notes。'
        'requirements 的值必须在 0 到 1 之间。'
        'parents 必须引用已有节点 id，且整体必须无环。'
    )
    user_prompt = {
        'task': task,
        'task_signals': signals,
        'candidate_templates': templates,
        'desired_behavior': {
            'prefer_dag_over_chain': True,
            'allow_branch_and_merge': True,
            'keep_graph_small': True,
            'max_nodes': 7,
            'need_machine_readable_json': True,
        },
        'output_schema_example': {
            'stages': [
                {
                    'id': 'perception',
                    'kind': 'perception',
                    'display_name': '信息抽取',
                    'parents': [],
                    'requirements': {'vision': 0.6, 'privacy': 0.7},
                    'notes': ['把原始输入转成结构化结果'],
                },
                {
                    'id': 'reasoning',
                    'kind': 'reasoning',
                    'display_name': '任务理解与推理',
                    'parents': ['perception'],
                    'requirements': {'reasoning': 0.8},
                    'notes': ['综合多路输入形成判断'],
                },
            ]
        },
    }

    body = {
        'model': model,
        'temperature': 0.1,
        'response_format': {'type': 'json_object'},
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': json.dumps(user_prompt, ensure_ascii=False)},
        ],
    }

    try:
        from runtime.common import timed_request
        resp = timed_request(f'{base_url}/chat/completions', method='POST', headers=headers, body=body, timeout=timeout)
        payload = resp.get('payload', {})
        choices = payload.get('choices') if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ValueError('LLM 返回缺少 choices')
        message = choices[0].get('message', {}) if isinstance(choices[0], dict) else {}
        content = message.get('content', '') if isinstance(message, dict) else ''
        proposal = _extract_json_object(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
        if not proposal:
            raise ValueError('LLM 返回内容不是可解析的 JSON 对象')
        return {
            'enabled': True,
            'used': True,
            'source': 'llm',
            'proposal': proposal,
            'model': model,
            'created_at': utc_now_iso(),
            'elapsed_ms': round(float(resp.get('elapsed_ms', 0.0) or 0.0), 2),
            'error': '',
        }
    except Exception as exc:
        return {
            'enabled': True,
            'used': False,
            'source': 'llm_error',
            'proposal': None,
            'model': model,
            'created_at': utc_now_iso(),
            'error': str(exc),
        }
