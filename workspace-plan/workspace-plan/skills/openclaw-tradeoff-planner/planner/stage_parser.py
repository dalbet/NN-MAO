from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Tuple

from planner.llm_proposer import propose_task_graph_with_llm
from planner.requirements import ALL_REQUIREMENT_KEYS, FALLBACK_SIGNALS, TASK_SIGNAL_KEYWORDS
from planner.rule_validator import validate_task_graph_proposal


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


@dataclass
class Stage:
    id: str
    kind: str
    internal_name: str
    display_name: str
    requirements: Dict[str, float]
    hard_constraints: List[Dict[str, Any]]
    notes: List[str]
    model_profile: str
    llm_need: str
    data_size_hint: str = 'medium'
    output_form: str = 'text'
    output_privacy: str = 'medium'
    output_volume: str = 'medium'
    site_bias: Dict[str, float] | None = None
    scene_privacy_floor: float = 0.0
    scene_cost_floor: float = 0.0
    parents: List[str] = field(default_factory=list)
    subtask_type: str = ''
    llm_rationale: str = ''
    proposal_source: str = 'rule'


def merge_requirements(base: Dict[str, Any], extra: Dict[str, Any] | None = None) -> Dict[str, float]:
    out = {key: float(base.get(key, 0.0)) for key in ALL_REQUIREMENT_KEYS}
    for key, value in (extra or {}).items():
        if key in out:
            out[key] = float(value)
    return out


def _count_matches(text: str, words: List[str]) -> int:
    return sum(1 for word in words if word in text)


def _scene_scope(task: str, signals: Dict[str, float]) -> Dict[str, Any]:
    text = (task or '').lower()
    explicit_privacy = any(x in text for x in ['隐私敏感', '本地', '不出网', '不上云', '内网', '保密', 'confidential', 'on-prem', 'on prem'])
    org_sensitive = any(x in text for x in ['企业', '公司', '内部', '会议', '会议纪要', '转写', '发言', 'action item', '纪要', '政务', '政府', '银行', '金融', '合同', '机密'])
    medical_sensitive = any(x in text for x in ['医疗', '医院', '患者', '病历', '远程医疗', '诊疗', 'patient', 'hospital'])
    privacy_global = explicit_privacy or medical_sensitive or org_sensitive

    privacy_floor = 0.0
    if medical_sensitive:
        privacy_floor = 0.92
    elif explicit_privacy:
        privacy_floor = 0.88
    elif org_sensitive:
        privacy_floor = 0.82

    scale_cost = any(x in text for x in ['规模化', '大量用户', '高并发', '大量文件', '低成本', '控制 token', '控制成本', '长期运行'])
    cost_global = scale_cost
    cost_floor = 0.0
    if scale_cost:
        cost_floor = 0.68 if signals.get('long_context', 0.0) < 0.5 else 0.76

    return {
        'privacy_global': privacy_global,
        'privacy_floor': privacy_floor,
        'cost_global': cost_global,
        'cost_floor': cost_floor,
    }


def infer_task_signals(task: str) -> Dict[str, float]:
    text = (task or '').lower()
    signals = dict(FALLBACK_SIGNALS)
    match_counts: Dict[str, int] = {}
    for key, words in TASK_SIGNAL_KEYWORDS.items():
        matches = _count_matches(text, words)
        match_counts[key] = matches
        if matches:
            signals[key] = clamp(signals[key] + 0.16 * matches)

    if match_counts.get('vision', 0) > 0:
        signals['vision'] = max(signals['vision'], 0.62)
    if match_counts.get('ocr', 0) > 0:
        signals['ocr'] = max(signals['ocr'], 0.68)
        signals['vision'] = max(signals['vision'], 0.58)
    if match_counts.get('audio_understanding', 0) > 0:
        signals['audio_understanding'] = max(signals['audio_understanding'], 0.68)
        signals['realtime'] = max(signals['realtime'], 0.62)
    if match_counts.get('long_context', 0) > 0:
        signals['long_context'] = max(signals['long_context'], 0.82)
    if match_counts.get('cost', 0) > 0:
        signals['cost'] = max(signals['cost'], 0.82)
    if match_counts.get('privacy', 0) > 0:
        signals['privacy'] = max(signals['privacy'], 0.86)
    if match_counts.get('data_volume', 0) > 0:
        signals['data_volume'] = max(signals['data_volume'], 0.72)
    if match_counts.get('safety', 0) > 0:
        signals['safety'] = max(signals['safety'], 0.72)
    if any(x in text for x in ['医疗', '远程医疗', 'patient', 'hospital', '医院', '诊疗', '分诊']):
        signals['privacy'] = max(signals['privacy'], 0.92)
        signals['safety'] = max(signals['safety'], 0.82)
        signals['reasoning'] = max(signals['reasoning'], 0.72)
    if any(x in text for x in ['政府', '政务', '银行', '金融', 'enterprise internal', '企业内部', '公司内部', '合同', '机密']):
        signals['privacy'] = max(signals['privacy'], 0.90)
    if any(x in text for x in ['企业会议', '公司会议', '会议纪要', '会议转写', '会议总结', '发言人', 'action item', '行动项']):
        signals['privacy'] = max(signals['privacy'], 0.86)
        signals['audio_understanding'] = max(signals['audio_understanding'], 0.72)
        signals['long_context'] = max(signals['long_context'], 0.70)
        signals['generation'] = max(signals.get('generation', 0.0), 0.82)
    if any(x in text for x in ['大量文件', '大文件', '高并发', '大量用户', '视频流', '弱网', '带宽', '上传']):
        signals['data_volume'] = max(signals['data_volume'], 0.82)
        signals['cost'] = max(signals['cost'], 0.70)
    if len((task or '').split()) <= 8:
        signals['reasoning'] = max(signals['reasoning'], 0.50)
    if any(x in text for x in ['总结', '问答', '摘要', 'report', 'summar', '回答', '建议', '回复', '给出']):
        signals['generation'] = 0.80
    return signals


def _split_clauses(task: str) -> List[str]:
    parts = re.split(r'[，,。；;、\n]|(?:并|然后|再|以及)', task or '')
    clauses = [p.strip() for p in parts if p.strip()]
    return clauses or [task or '']


def _has_any(text: str, keywords: List[str]) -> bool:
    lowered = text.lower()
    return any(k in lowered for k in keywords)


def _match_templates(task: str, stage_library: Dict[str, Any] | None) -> List[Dict[str, Any]]:
    if not stage_library:
        return []
    text = (task or '').lower()
    matches: List[Tuple[int, Dict[str, Any]]] = []
    for template in stage_library.get('templates', []):
        keywords = [str(k).lower() for k in template.get('match_keywords', [])]
        hit = sum(1 for k in keywords if k and k in text)
        if hit > 0:
            matches.append((hit, template))
    matches.sort(key=lambda item: item[0], reverse=True)
    return [tpl for _, tpl in matches[:2]]


def _infer_operations(task: str, signals: Dict[str, float], matched_templates: List[Dict[str, Any]]) -> List[str]:
    text = task or ''
    clauses = _split_clauses(text)
    ops: List[str] = []

    multimodal_input = signals.get('vision', 0.0) >= 0.30 or signals.get('audio_understanding', 0.0) >= 0.30
    if multimodal_input or signals.get('data_volume', 0.0) >= 0.55:
        ops.append('ingest')

    if signals.get('vision', 0.0) >= 0.25 or signals.get('audio_understanding', 0.0) >= 0.25 or signals.get('ocr', 0.0) >= 0.25:
        ops.append('perception')

    needs_compression = (
        signals.get('long_context', 0.0) >= 0.55
        and (
            signals.get('audio_understanding', 0.0) >= 0.35
            or signals.get('ocr', 0.0) >= 0.35
            or signals.get('data_volume', 0.0) >= 0.65
        )
    )
    if needs_compression:
        ops.append('compression')

    retrieval_hints = [
        '检索', '搜索', 'rag', '知识库', '文档库', '多文件', '搜索结果', 'retriev', 'search', 'knowledge base', 'kb', '数据库', '向量库'
    ]
    if signals.get('long_context', 0.0) >= 0.45 and any(_has_any(c, retrieval_hints) for c in clauses):
        ops.append('retrieval')

    if signals.get('reasoning', 0.0) >= 0.45 or any(_has_any(c, ['分析', '理解', '判断', '问答', 'solve', 'analy', 'understand', '建议', 'recommend']) for c in clauses):
        ops.append('reasoning')

    if signals.get('planning', 0.0) >= 0.40 or signals.get('tool_use', 0.0) >= 0.25 or any(_has_any(c, ['规划', '步骤', '计划', '调度', '抓取', 'plan', 'step']) for c in clauses):
        ops.append('planning')

    if any(_has_any(c, ['总结', '讲解', '回复', '输出', '报告', '生成', 'summar', 'respond', 'report', '建议', '给出']) for c in clauses) or signals.get('long_context', 0.0) >= 0.45:
        ops.append('generation')

    if signals.get('safety', 0.0) >= 0.45 or signals.get('privacy', 0.0) >= 0.55 or signals.get('tool_use', 0.0) >= 0.25 or any(_has_any(c, ['校验', '确认', '检查', '验证', 'verify', 'check']) for c in clauses):
        ops.append('verification')

    for tpl in matched_templates:
        for kind in tpl.get('operations', []):
            if kind not in ops:
                ops.append(kind)

    ordered: List[str] = []
    for kind in ['ingest', 'perception', 'compression', 'retrieval', 'reasoning', 'planning', 'generation', 'verification']:
        if kind in ops and kind not in ordered:
            ordered.append(kind)

    explicit_ingest_hints = [
        '预处理', '采集', '流式', '分片', 'chunk', 'vad', '降噪', '重采样',
        '转码', '解码', '切流', '缓冲', 'buffer', 'stream', 'streaming'
    ]
    has_explicit_ingest_intent = any(_has_any(c, explicit_ingest_hints) for c in clauses)
    multimodal_fusion_input = signals.get('vision', 0.0) >= 0.30 and signals.get('audio_understanding', 0.0) >= 0.30
    oversized_input = signals.get('data_volume', 0.0) >= 0.55

    if ordered[:2] == ['ingest', 'perception'] and not has_explicit_ingest_intent and not multimodal_fusion_input and not oversized_input:
        ordered = [kind for kind in ordered if kind != 'ingest']

    if not ordered:
        ordered = ['reasoning', 'generation']

    return ordered


def _display_name(kind: str, signals: Dict[str, float], task: str, display_overrides: Dict[str, str] | None = None) -> str:
    if display_overrides and kind in display_overrides:
        return display_overrides[kind]

    vision = signals.get('vision', 0.0) >= 0.35
    audio = signals.get('audio_understanding', 0.0) >= 0.35
    actuation = signals.get('tool_use', 0.0) >= 0.25
    long_doc = signals.get('long_context', 0.0) >= 0.45
    medical = signals.get('privacy', 0.0) >= 0.85 and signals.get('vision', 0.0) >= 0.35

    if kind == 'ingest':
        return '输入采集与预处理'
    if kind == 'perception':
        if medical and vision:
            return '医学图像识别与信息抽取'
        if vision and audio:
            return '多模态识别与信息抽取'
        if vision:
            return '图像/场景识别与信息抽取'
        if audio:
            return '语音转录与音频理解'
        return '输入解析与信息抽取'
    if kind == 'compression':
        return '转写文本切分与关键信息提取'
    if kind == 'retrieval':
        return '候选上下文检索与路由'
    if kind == 'reasoning':
        if medical:
            return '医学信息理解与初步判断'
        if actuation:
            return '环境理解与目标决策'
        if long_doc:
            return '长上下文理解与关键点归纳'
        return '任务理解与推理分析'
    if kind == 'planning':
        if actuation:
            return '动作/步骤规划'
        return '方案与步骤规划'
    if kind == 'generation':
        if medical:
            return '初步建议与结果组织'
        if long_doc:
            return '摘要、问答与结果组织'
        return '结果生成与回复组织'
    if kind == 'verification':
        return '一致性校验与风险控制' if not actuation else '执行前后校验与风险控制'
    return kind


def _model_profile(kind: str, req: Dict[str, float], signals: Dict[str, float]) -> Tuple[str, str]:
    modalities: List[str] = []

    if req.get('vision', 0.0) >= 0.35 or req.get('ocr', 0.0) >= 0.35:
        modalities.append('支持图像理解')
    if req.get('audio_understanding', 0.0) >= 0.35:
        modalities.append('支持语音/音频理解')
    if req.get('multimodal_fusion', 0.0) >= 0.45:
        modalities.append('支持多模态融合')
    if req.get('long_context', 0.0) >= 0.45:
        modalities.append('支持长上下文')
    if req.get('tool_use', 0.0) >= 0.35:
        modalities.append('工具/控制能力较强')
    if kind == 'compression':
        modalities.append('擅长长文本切分、归纳与信息压缩')
    if kind == 'retrieval':
        modalities.append('擅长检索路由、候选上下文筛选与引用拼接')
    if req.get('privacy', 0.0) >= 0.80:
        modalities.append('优先本地或边缘可部署模型')
    if req.get('data_volume', 0.0) >= 0.70:
        modalities.append('优先靠近数据源部署')
    if not modalities:
        modalities.append('文本理解能力稳定')

    strength = '轻量或中等模型即可'
    llm_need = '中'

    if req.get('compute_strength', 0.0) >= 0.70 or req.get('reasoning', 0.0) >= 0.80 or req.get('planning', 0.0) >= 0.75:
        strength = '优先中高强度模型'
        llm_need = '高'
    elif req.get('reasoning', 0.0) >= 0.55 or req.get('planning', 0.0) >= 0.50 or req.get('long_context', 0.0) >= 0.50:
        strength = '优先中等以上模型'
        llm_need = '中高'
    elif kind in ['ingest', 'verification'] and req.get('reasoning', 0.0) < 0.45:
        llm_need = '低'

    return '；'.join(modalities + [strength]), llm_need


def _derive_hard_constraints(kind: str, req: Dict[str, float]) -> List[Dict[str, Any]]:
    rules: List[Dict[str, Any]] = []

    if req.get('vision', 0.0) >= 0.35 or req.get('ocr', 0.0) >= 0.45:
        rules.append({'type': 'min_capability', 'capability': 'vision', 'min': 0.40, 'label': '需要图像理解能力'})
    if req.get('ocr', 0.0) >= 0.55:
        rules.append({'type': 'min_capability', 'capability': 'ocr', 'min': 0.45, 'label': '需要 OCR 能力'})
    if req.get('audio_understanding', 0.0) >= 0.35:
        rules.append({'type': 'min_capability', 'capability': 'audio_understanding', 'min': 0.40, 'label': '需要语音/音频理解能力'})
    if req.get('multimodal_fusion', 0.0) >= 0.55:
        rules.append({'type': 'min_capability', 'capability': 'multimodal_fusion', 'min': 0.40, 'label': '需要多模态融合能力'})
    if req.get('long_context', 0.0) >= 0.72 and kind not in {'compression'}:
        rules.append({'type': 'min_capability', 'capability': 'long_context', 'min': 0.45, 'label': '需要较强长上下文能力'})
    if req.get('reasoning', 0.0) >= 0.80:
        rules.append({'type': 'min_capability', 'capability': 'compute_strength', 'min': 0.50, 'label': '复杂推理需要中高强度模型'})
    if req.get('planning', 0.0) >= 0.75:
        rules.append({'type': 'min_capability', 'capability': 'compute_strength', 'min': 0.45, 'label': '复杂规划需要中高强度模型'})
    if req.get('tool_use', 0.0) >= 0.55:
        rules.append({'type': 'min_capability', 'capability': 'tool_use', 'min': 0.35, 'label': '需要较强工具/控制能力'})

    if req.get('privacy', 0.0) >= 0.78:
        rules.append({'type': 'forbid_site', 'site': 'cloud', 'label': '高隐私阶段禁止上云'})
    elif req.get('privacy', 0.0) >= 0.60 and kind in ['ingest', 'perception']:
        rules.append({'type': 'discourage_site', 'site': 'cloud', 'label': '敏感原始输入阶段尽量不上云'})

    if req.get('data_volume', 0.0) >= 0.75 and kind in ['ingest', 'perception', 'retrieval']:
        rules.append({'type': 'discourage_site', 'site': 'cloud', 'label': '大体量阶段避免直接上云'})

    return rules


def _site_bias(kind: str) -> Dict[str, float]:
    if kind == 'verification':
        return {'device': 0.18, 'edge': 0.12, 'cloud': -0.15}
    if kind in ['ingest', 'perception', 'compression', 'retrieval']:
        return {'device': 0.12, 'edge': 0.09, 'cloud': -0.08}
    if kind in ['reasoning', 'planning', 'generation']:
        return {'device': -0.03, 'edge': 0.02, 'cloud': 0.04}
    return {'device': 0.0, 'edge': 0.0, 'cloud': 0.0}


def _stage_outputs(kind: str, req: Dict[str, float], signals: Dict[str, float]) -> Tuple[str, str, str]:
    if kind == 'ingest':
        return 'raw_input', 'high' if req.get('privacy', 0.0) >= 0.6 else 'medium', 'large' if req.get('data_volume', 0.0) >= 0.6 else 'medium'
    if kind == 'perception':
        if req.get('audio_understanding', 0.0) >= req.get('vision', 0.0) and req.get('audio_understanding', 0.0) >= 0.35:
            return 'transcript_text', 'medium', 'medium'
        if req.get('ocr', 0.0) >= 0.45:
            return 'ocr_text', 'medium', 'small'
        return 'structured_semantics', 'medium', 'small'
    if kind == 'compression':
        return 'compressed_transcript', 'high' if req.get('privacy', 0.0) >= 0.75 else 'medium', 'small'
    if kind == 'retrieval':
        return 'retrieved_chunk', 'medium', 'medium'
    if kind == 'reasoning':
        return 'reasoned_summary', 'medium', 'small'
    if kind == 'planning':
        return 'structured_plan', 'medium', 'small'
    if kind == 'generation':
        return 'final_response', 'medium', 'small'
    return 'verified_result', 'medium', 'small'


def _rule_edges(stage_ids: List[str]) -> List[Dict[str, str]]:
    edges: List[Dict[str, str]] = []
    stage_set = set(stage_ids)

    def add_edge(src: str, dst: str) -> None:
        if src in stage_set and dst in stage_set and src != dst and {'from': src, 'to': dst} not in edges:
            edges.append({'from': src, 'to': dst})

    upstream = None
    for kind in ['ingest', 'perception', 'compression', 'retrieval']:
        if kind in stage_set:
            if upstream:
                add_edge(upstream, kind)
            upstream = kind

    roots_for_thinking = [upstream] if upstream else []
    if 'reasoning' in stage_set:
        if roots_for_thinking:
            add_edge(roots_for_thinking[-1], 'reasoning')
        upstream_reasoning = 'reasoning'
    else:
        upstream_reasoning = roots_for_thinking[-1] if roots_for_thinking else None

    if 'planning' in stage_set:
        add_edge(upstream_reasoning or 'planning', 'planning') if upstream_reasoning else None
    if 'generation' in stage_set:
        add_edge(upstream_reasoning or 'generation', 'generation') if upstream_reasoning else None
        if 'retrieval' in stage_set and upstream_reasoning != 'retrieval':
            add_edge('retrieval', 'generation')

    if 'verification' in stage_set:
        verification_parents: List[str] = []
        for candidate in ['planning', 'generation', 'reasoning', 'retrieval', 'compression', 'perception', 'ingest']:
            if candidate in stage_set:
                verification_parents.append(candidate)
        for parent in verification_parents[:2] if len(verification_parents) > 2 else verification_parents:
            add_edge(parent, 'verification')
        if 'planning' in stage_set and 'generation' in stage_set:
            add_edge('planning', 'verification')
            add_edge('generation', 'verification')

    return edges


def _build_rule_proposal(
    task: str,
    signals: Dict[str, float],
    scene_scope: Dict[str, Any],
    matched_templates: List[Dict[str, Any]],
    display_overrides: Dict[str, str],
) -> Dict[str, Any]:
    ops = _infer_operations(task, signals, matched_templates)
    stage_nodes: List[Dict[str, Any]] = []

    def append_stage(kind: str, requirements: Dict[str, float], note: str, size: str = 'medium', subtask_type: str = '') -> None:
        req = merge_requirements({}, requirements)
        if scene_scope['privacy_global']:
            req['privacy'] = max(req.get('privacy', 0.0), float(scene_scope['privacy_floor']))
        if scene_scope['cost_global']:
            req['cost'] = max(req.get('cost', 0.0), float(scene_scope['cost_floor']))
        stage_nodes.append({
            'id': kind,
            'kind': kind,
            'internal_name': kind,
            'display_name': _display_name(kind, signals, task, display_overrides),
            'requirements': req,
            'notes': [note],
            'data_size_hint': size,
            'subtask_type': subtask_type,
        })

    for kind in ops:
        if kind == 'ingest':
            append_stage('ingest', {
                'vision': signals['vision'] * 0.20,
                'audio_understanding': signals['audio_understanding'] * 0.20,
                'realtime': max(0.40, signals['realtime'] * 0.7),
                'privacy': signals['privacy'] * 0.95,
                'data_volume': max(signals['data_volume'], signals['vision'] * 0.45 + signals['audio_understanding'] * 0.45),
                'cost': max(signals['cost'] * 0.55, signals['data_volume'] * 0.35),
                'compute_strength': 0.12,
            }, '接收原始输入，并在靠近数据源的位置做轻量预处理。', 'large', 'raw_input')
        elif kind == 'perception':
            append_stage('perception', {
                'vision': max(signals['vision'], 0.0),
                'ocr': max(signals['ocr'], signals['vision'] * 0.35),
                'audio_understanding': max(signals['audio_understanding'], 0.0),
                'multimodal_fusion': max(signals['multimodal_fusion'], 0.20 if signals['vision'] > 0.3 and signals['audio_understanding'] > 0.3 else 0.0),
                'realtime': max(0.35, signals['realtime'] * 0.6),
                'privacy': signals['privacy'] * 0.9,
                'data_volume': max(signals['data_volume'], 0.45 if signals['vision'] > 0.45 or signals['audio_understanding'] > 0.45 else signals['data_volume'] * 0.8),
                'cost': max(signals['cost'] * 0.45, signals['data_volume'] * 0.30),
                'compute_strength': max(0.18, signals['vision'] * 0.22 + signals['audio_understanding'] * 0.22),
            }, '把原始非文本输入转成结构化观察、转录文本或抽取字段。', 'medium', 'structured_semantics')
        elif kind == 'compression':
            append_stage('compression', {
                'reasoning': max(0.42, signals['reasoning'] * 0.50),
                'long_context': max(0.48, signals['long_context'] * 0.70),
                'privacy': signals['privacy'] * 0.85,
                'cost': max(signals['cost'] * 0.50, 0.35),
                'data_volume': max(0.45, signals['data_volume'] * 0.55),
                'audio_understanding': max(0.12, signals['audio_understanding'] * 0.20),
                'compute_strength': max(0.24, signals['long_context'] * 0.35, signals['reasoning'] * 0.30),
            }, '把长转写文本切分、压缩并提炼成便于后续处理的紧凑要点。', 'medium', 'compressed_transcript')
        elif kind == 'retrieval':
            append_stage('retrieval', {
                'reasoning': max(0.32, signals['reasoning'] * 0.35),
                'long_context': max(0.55, signals['long_context'] * 0.85),
                'privacy': signals['privacy'] * 0.70,
                'cost': max(signals['cost'] * 0.50, 0.32),
                'data_volume': max(signals['data_volume'] * 0.55, 0.35),
                'compute_strength': max(0.22, signals['long_context'] * 0.30),
            }, '检索外部或历史上下文，并把可用证据路由给后续推理/生成阶段。', 'medium', 'retrieved_chunk')
        elif kind == 'reasoning':
            append_stage('reasoning', {
                'reasoning': max(0.68, signals['reasoning']),
                'long_context': max(0.0, signals['long_context']),
                'multimodal_fusion': max(0.0, signals['multimodal_fusion'] * 0.45),
                'privacy': signals['privacy'] * 0.55,
                'cost': max(signals['cost'], signals['long_context'] * 0.35),
                'data_volume': signals['data_volume'] * 0.10,
                'safety': signals['safety'] * 0.75,
                'compute_strength': max(0.45, signals['compute_strength'], signals['reasoning'] * 0.75, signals['long_context'] * 0.65),
            }, '综合理解上下文、约束和目标，形成中间判断。', 'small', 'reasoned_summary')
        elif kind == 'planning':
            append_stage('planning', {
                'reasoning': max(0.45, signals['reasoning'] * 0.7),
                'planning': max(0.62, signals['planning']),
                'tool_use': max(0.0, signals['tool_use']),
                'realtime': max(0.20, signals['realtime'] * 0.5),
                'privacy': signals['privacy'] * 0.45,
                'cost': max(signals['cost'] * 0.45, signals['tool_use'] * 0.20),
                'safety': signals['safety'] * 0.75,
                'compute_strength': max(0.40, signals['planning'] * 0.70, signals['tool_use'] * 0.60),
            }, '把理解结果转成结构化步骤、策略或控制方案。', 'small', 'structured_plan')
        elif kind == 'generation':
            append_stage('generation', {
                'reasoning': max(0.25, signals['reasoning'] * 0.45),
                'long_context': max(0.0, signals['long_context'] * 0.85),
                'privacy': signals['privacy'] * 0.40,
                'cost': max(signals['cost'] * 1.15, signals['long_context'] * 0.45),
                'data_volume': signals['data_volume'] * 0.08,
                'realtime': max(0.15, signals['realtime'] * 0.35),
                'compute_strength': max(0.20, signals['long_context'] * 0.45, signals['reasoning'] * 0.25),
            }, '组织输出、总结结果并形成最终回复。', 'small', 'final_response')
        elif kind == 'verification':
            append_stage('verification', {
                'reasoning': max(0.25, signals['reasoning'] * 0.4),
                'vision': max(0.0, signals['vision'] * 0.25),
                'audio_understanding': max(0.0, signals['audio_understanding'] * 0.25),
                'privacy': signals['privacy'] * 0.65,
                'data_volume': signals['data_volume'] * 0.10,
                'safety': max(0.50, signals['safety']),
                'realtime': max(0.20, signals['realtime'] * 0.4),
                'compute_strength': max(0.18, signals['safety'] * 0.22),
            }, '对中间结果或最终输出做一致性与风险检查。', 'small', 'verified_result')

    edges = _rule_edges([node['id'] for node in stage_nodes])
    parents_map: Dict[str, List[str]] = {node['id']: [] for node in stage_nodes}
    for edge in edges:
        parents_map.setdefault(edge['to'], []).append(edge['from'])
    for node in stage_nodes:
        node['parents'] = parents_map.get(node['id'], [])

    return {
        'stages': stage_nodes,
        'proposal_source': 'rule',
        'proposal_notes': ['规则生成 DAG 任务图'],
    }


def _instantiate_validated_graph(
    validated: Dict[str, Any],
    task: str,
    signals: Dict[str, float],
    scene_scope: Dict[str, Any],
    graph_source: str,
) -> Tuple[List[Stage], Dict[str, Any], List[str]]:
    stages: List[Stage] = []
    notes = [
        '先从任务文本抽取通用任务信号，再生成 DAG 任务图',
        '任务图先经过 rule validator，再进入候选筛选与规划搜索',
        '阶段先应用硬约束过滤，再进行软打分',
        '父阶段输出会改变子阶段输入形态、数据量和部分阶段性约束，从而影响后续选点',
        f"场景级隐私约束：{'开启' if scene_scope['privacy_global'] else '未开启'}",
        f"场景级预算约束：{'开启' if scene_scope['cost_global'] else '未开启'}",
        f'任务图来源：{graph_source}',
    ]
    notes.extend([f'validator warning：{w}' for w in validated.get('warnings', [])])

    for node in validated.get('stages', []):
        kind = str(node.get('kind', ''))
        req = merge_requirements({}, node.get('requirements', {}))
        if scene_scope['privacy_global']:
            req['privacy'] = max(req.get('privacy', 0.0), float(scene_scope['privacy_floor']))
        if scene_scope['cost_global']:
            req['cost'] = max(req.get('cost', 0.0), float(scene_scope['cost_floor']))
        profile = str(node.get('model_profile') or '')
        llm_need = str(node.get('llm_need') or '')
        if not profile or not llm_need:
            profile, llm_need = _model_profile(kind, req, signals)
        output_form = str(node.get('output_form') or '')
        output_privacy = str(node.get('output_privacy') or '')
        output_volume = str(node.get('output_volume') or '')
        if not output_form or not output_privacy or not output_volume:
            output_form, output_privacy, output_volume = _stage_outputs(kind, req, signals)
        hard_constraints = list(node.get('hard_constraints', [])) or _derive_hard_constraints(kind, req)
        stage_notes = list(node.get('notes', []))
        if scene_scope['privacy_global']:
            stage_notes.append('该任务启用了场景级隐私约束，后续阶段不会因为中间输出变成文本就默认放松隐私要求。')
        if scene_scope['cost_global']:
            stage_notes.append('该任务启用了场景级预算约束，所有阶段都会考虑总体 token/部署成本。')
        stages.append(Stage(
            id=str(node.get('id', kind)),
            kind=kind,
            internal_name=str(node.get('internal_name') or kind),
            display_name=str(node.get('display_name') or kind),
            requirements=req,
            hard_constraints=hard_constraints,
            notes=stage_notes,
            model_profile=profile,
            llm_need=llm_need,
            data_size_hint=str(node.get('data_size_hint') or 'medium'),
            output_form=output_form,
            output_privacy=output_privacy,
            output_volume=output_volume,
            site_bias=dict(node.get('site_bias', {}) or _site_bias(kind)),
            scene_privacy_floor=float(scene_scope['privacy_floor']),
            scene_cost_floor=float(scene_scope['cost_floor']),
            parents=list(node.get('parents', [])),
            subtask_type=str(node.get('subtask_type') or ''),
            llm_rationale=str(node.get('llm_rationale') or ''),
            proposal_source=graph_source,
        ))

    graph_meta = {
        'source': graph_source,
        'edges': list(validated.get('edges', [])),
        'topology': list(validated.get('topology', [])),
        'validator': dict(validated.get('validator', {})),
        'llm': validated.get('llm', {}),
    }
    return stages, graph_meta, notes


def build_task_graph(request: Dict[str, Any], stage_library: Dict[str, Any] | None = None) -> Tuple[List[Stage], Dict[str, float], List[str], Dict[str, Any]]:
    task = str(request.get('task') or '')
    signals = infer_task_signals(task)
    scene_scope = _scene_scope(task, signals)
    if scene_scope['privacy_global']:
        signals['privacy'] = max(signals['privacy'], float(scene_scope['privacy_floor']))
    if scene_scope['cost_global']:
        signals['cost'] = max(signals['cost'], float(scene_scope['cost_floor']))

    matched_templates = _match_templates(task, stage_library)
    display_overrides: Dict[str, str] = {}
    template_notes: List[str] = []
    for tpl in matched_templates:
        template_notes.append(f"匹配模板：{tpl.get('display_name', tpl.get('id', 'unknown'))}")
        for key, value in tpl.get('signal_boosts', {}).items():
            if key in signals:
                signals[key] = max(signals[key], float(value))
        for key, value in tpl.get('display_overrides', {}).items():
            display_overrides[str(key)] = str(value)

    explicit_task_graph = request.get('task_graph') if isinstance(request.get('task_graph'), dict) else None
    llm_meta = propose_task_graph_with_llm(request, signals, stage_library)

    validated: Dict[str, Any] | None = None
    graph_source = 'rule'

    if explicit_task_graph:
        validated = validate_task_graph_proposal(explicit_task_graph, source='request.task_graph')
        graph_source = 'request.task_graph' if validated.get('ok') else 'request.task_graph_rejected'
    elif llm_meta.get('proposal'):
        validated = validate_task_graph_proposal(llm_meta.get('proposal'), source=llm_meta.get('source', 'llm'))
        validated['llm'] = llm_meta
        graph_source = llm_meta.get('source', 'llm') if validated.get('ok') else 'llm_rejected'

    if not validated or not validated.get('ok'):
        rule_proposal = _build_rule_proposal(task, signals, scene_scope, matched_templates, display_overrides)
        validated = validate_task_graph_proposal(rule_proposal, source='rule')
        validated['llm'] = llm_meta
        graph_source = 'rule'

    stages, graph_meta, notes = _instantiate_validated_graph(validated, task, signals, scene_scope, graph_source)
    notes.extend(template_notes)
    return stages, signals, notes, graph_meta
