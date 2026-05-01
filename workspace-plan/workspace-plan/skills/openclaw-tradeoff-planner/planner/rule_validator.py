from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Tuple

ALLOWED_STAGE_KINDS = {
    'ingest',
    'perception',
    'compression',
    'retrieval',
    'reasoning',
    'planning',
    'generation',
    'verification',
}

DEFAULT_DATA_SIZE_HINT = {
    'ingest': 'large',
    'perception': 'medium',
    'compression': 'medium',
    'retrieval': 'medium',
    'reasoning': 'small',
    'planning': 'small',
    'generation': 'small',
    'verification': 'small',
}

KNOWN_REQUIREMENT_KEYS = {
    'vision',
    'ocr',
    'audio_understanding',
    'reasoning',
    'planning',
    'tool_use',
    'coding',
    'multimodal_fusion',
    'long_context',
    'realtime',
    'compute_strength',
    'privacy',
    'cost',
    'data_volume',
    'safety',
}


def _clamp(value: Any, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        x = float(value)
    except Exception:
        x = 0.0
    return max(lo, min(hi, x))


def _normalize_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    return []


def _pick_parents(node: Dict[str, Any]) -> List[str]:
    for key in ['parents', 'depends_on', 'upstream', 'after']:
        if key in node:
            return _normalize_list(node.get(key))
    return []


def _normalize_requirements(req: Any) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(req, dict):
        return out
    for key, value in req.items():
        skey = str(key).strip()
        if skey in KNOWN_REQUIREMENT_KEYS:
            out[skey] = _clamp(value)
    return out


def _topological_sort(nodes: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]], List[str]]:
    by_id = {str(node['id']): node for node in nodes}
    indegree = {str(node['id']): 0 for node in nodes}
    outgoing: Dict[str, List[str]] = {str(node['id']): [] for node in nodes}
    edges: List[Tuple[str, str]] = []
    for node in nodes:
        nid = str(node['id'])
        for parent in node.get('parents', []):
            outgoing.setdefault(parent, []).append(nid)
            indegree[nid] = indegree.get(nid, 0) + 1
            edges.append((parent, nid))
    queue = deque(sorted([node_id for node_id, deg in indegree.items() if deg == 0]))
    ordered_ids: List[str] = []
    while queue:
        cur = queue.popleft()
        ordered_ids.append(cur)
        for nxt in outgoing.get(cur, []):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    cycle_nodes = [node_id for node_id, deg in indegree.items() if deg > 0]
    ordered = [by_id[node_id] for node_id in ordered_ids]
    return ordered, edges, cycle_nodes


def validate_task_graph_proposal(proposal: Dict[str, Any] | None, source: str = 'unknown') -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    proposal = proposal or {}
    raw_nodes = proposal.get('stages') or proposal.get('nodes') or []
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return {
            'ok': False,
            'errors': ['proposal 缺少 stages/nodes 列表'],
            'warnings': warnings,
            'stages': [],
            'edges': [],
            'topology': [],
            'source': source,
            'validator': {
                'source': source,
                'status': 'rejected',
                'warnings': warnings,
                'errors': ['proposal 缺少 stages/nodes 列表'],
            },
        }

    normalized: List[Dict[str, Any]] = []
    seen_ids = set()
    for idx, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            errors.append(f'第 {idx + 1} 个节点不是对象')
            continue
        node_id = str(raw.get('id') or '').strip()
        if not node_id:
            errors.append(f'第 {idx + 1} 个节点缺少 id')
            continue
        if node_id in seen_ids:
            errors.append(f'节点 id 重复：{node_id}')
            continue
        seen_ids.add(node_id)

        kind = str(raw.get('kind') or '').strip()
        if kind not in ALLOWED_STAGE_KINDS:
            errors.append(f'节点 {node_id} 的 kind 不支持：{kind}')
            continue

        parents = []
        for parent in _pick_parents(raw):
            if parent == node_id:
                warnings.append(f'节点 {node_id} 含有自引用 parent，已忽略')
                continue
            if parent not in parents:
                parents.append(parent)

        node = {
            'id': node_id,
            'kind': kind,
            'internal_name': str(raw.get('internal_name') or kind),
            'display_name': str(raw.get('display_name') or node_id),
            'parents': parents,
            'notes': _normalize_list(raw.get('notes')),
            'data_size_hint': str(raw.get('data_size_hint') or DEFAULT_DATA_SIZE_HINT.get(kind, 'medium')),
            'requirements': _normalize_requirements(raw.get('requirements')),
            'hard_constraints': list(raw.get('hard_constraints', [])) if isinstance(raw.get('hard_constraints'), list) else [],
            'site_bias': dict(raw.get('site_bias', {})) if isinstance(raw.get('site_bias'), dict) else {},
            'subtask_type': str(raw.get('subtask_type') or raw.get('subtype') or ''),
            'llm_rationale': str(raw.get('llm_rationale') or raw.get('reason') or ''),
            'mix': dict(raw.get('mix', {})) if isinstance(raw.get('mix'), dict) else {},
            'output_form': str(raw.get('output_form') or ''),
            'output_privacy': str(raw.get('output_privacy') or ''),
            'output_volume': str(raw.get('output_volume') or ''),
            'model_profile': str(raw.get('model_profile') or ''),
            'llm_need': str(raw.get('llm_need') or ''),
        }
        normalized.append(node)

    by_id = {node['id']: node for node in normalized}
    if normalized and all(not node.get('parents') for node in normalized[1:]) and not normalized[0].get('parents') and len(normalized) >= 2:
        for idx in range(1, len(normalized)):
            normalized[idx]['parents'] = [normalized[idx - 1]['id']]
        warnings.append('proposal 未显式提供 parents，validator 已按输入顺序补成线性 DAG')

    for node in normalized:
        for parent in list(node.get('parents', [])):
            if parent not in by_id:
                errors.append(f'节点 {node["id"]} 引用了不存在的 parent：{parent}')

    if errors:
        return {
            'ok': False,
            'errors': errors,
            'warnings': warnings,
            'stages': normalized,
            'edges': [],
            'topology': [],
            'source': source,
            'validator': {
                'source': source,
                'status': 'rejected',
                'warnings': warnings,
                'errors': errors,
            },
        }

    ordered, edges, cycle_nodes = _topological_sort(normalized)
    if cycle_nodes:
        errors.append('proposal 中存在环路：' + ', '.join(cycle_nodes))

    if not errors:
        roots = [node['id'] for node in ordered if not node.get('parents')]
        sinks = [node['id'] for node in ordered if node['id'] not in {src for src, _ in edges}]
        if not roots:
            errors.append('proposal 中没有根节点')
        if not sinks:
            errors.append('proposal 中没有终点节点')
        for node in ordered:
            if node['display_name'] == node['id']:
                warnings.append(f'节点 {node["id"]} 未提供 display_name，已回退为 id')

    status = 'accepted' if not errors else 'rejected'
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'stages': ordered if not errors else normalized,
        'edges': [{'from': src, 'to': dst} for src, dst in edges],
        'topology': [node['id'] for node in ordered] if not errors else [],
        'source': source,
        'validator': {
            'source': source,
            'status': status,
            'warnings': warnings,
            'errors': errors,
            'root_nodes': [node['id'] for node in ordered if not node.get('parents')] if not errors else [],
            'sink_nodes': [node['id'] for node in ordered if node['id'] not in {src for src, _ in edges}] if not errors else [],
        },
    }
