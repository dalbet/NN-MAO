from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from planner.candidate_builder import Candidate
from planner.cost_model import check_hard_constraints, stage_component_scores, transition_penalty, weighted_score


@dataclass
class PlanState:
    score: float
    assignments: List[Dict[str, Any]] = field(default_factory=list)
    components_sum: Dict[str, float] = field(default_factory=lambda: {
        'fit': 0.0,
        'latency': 0.0,
        'risk': 0.0,
        'privacy': 0.0,
        'cost': 0.0,
    })
    transitions: int = 0
    evidence_levels: List[str] = field(default_factory=list)


def evidence_level(candidate: Candidate) -> str:
    src = str(candidate.evidence.get('telemetry_source', '')) + '|' + str(candidate.evidence.get('discovery_source', ''))
    if 'live' in src:
        return 'live'
    if 'synthetic' in src or 'fallback' in src:
        return 'fallback'
    return 'registry'


def _copy_stage(stage: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(stage)
    out['requirements'] = dict(stage.get('requirements', {}))
    out['hard_constraints'] = list(stage.get('hard_constraints', []))
    out['notes'] = list(stage.get('notes', []))
    out['site_bias'] = dict(stage.get('site_bias', {}) or {})
    out['scene_privacy_floor'] = float(stage.get('scene_privacy_floor', 0.0) or 0.0)
    out['scene_cost_floor'] = float(stage.get('scene_cost_floor', 0.0) or 0.0)
    out['parents'] = list(stage.get('parents', []))
    return out


def _assigned_by_stage(assignments: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for item in assignments:
        stage_id = str(item.get('stage', ''))
        if stage_id:
            out[stage_id] = item
    return out


def _candidate_index(candidates: List[Candidate]) -> Dict[Tuple[str, str, str], Candidate]:
    out: Dict[Tuple[str, str, str], Candidate] = {}
    for cand in candidates:
        out[(cand.site, cand.model_id, cand.canonical_id)] = cand
    return out


def _apply_prev_output(stage: Dict[str, Any], prev_assignment: Dict[str, Any] | None) -> Dict[str, Any]:
    if not prev_assignment or prev_assignment.get('status') == 'unassigned':
        return _copy_stage(stage)

    out = _copy_stage(stage)
    prev_output_form = str(prev_assignment.get('output_form', ''))
    prev_output_volume = str(prev_assignment.get('output_volume', ''))
    prev_output_privacy = str(prev_assignment.get('output_privacy', ''))

    req = out['requirements']
    privacy_floor = float(out.get('scene_privacy_floor', 0.0) or 0.0)
    cost_floor = float(out.get('scene_cost_floor', 0.0) or 0.0)

    if prev_output_form in {'structured_semantics', 'transcript_text', 'ocr_text', 'retrieved_chunk'} and out.get('kind') in {
        'reasoning', 'compression', 'retrieval', 'planning', 'generation', 'verification'
    }:
        req['vision'] = min(req.get('vision', 0.0), 0.12)
        req['audio_understanding'] = min(req.get('audio_understanding', 0.0), 0.12)
        req['ocr'] = min(req.get('ocr', 0.0), 0.10)
        req['multimodal_fusion'] = min(req.get('multimodal_fusion', 0.0), 0.25)
        req['data_volume'] = min(req.get('data_volume', 0.0), 0.18)
        req['privacy'] = max(
            privacy_floor,
            min(req.get('privacy', 0.0), 0.65 if prev_output_privacy == 'medium' else req.get('privacy', 0.0))
        )
        req['cost'] = max(cost_floor, req.get('cost', 0.0))
        out['notes'].append('上游阶段已把原始多模态输入转成结构化/文本结果，当前阶段不再强依赖原始图像或音频。')

    if prev_output_form == 'compressed_transcript':
        req['audio_understanding'] = min(req.get('audio_understanding', 0.0), 0.06)
        req['vision'] = min(req.get('vision', 0.0), 0.06)
        req['ocr'] = min(req.get('ocr', 0.0), 0.06)
        req['multimodal_fusion'] = min(req.get('multimodal_fusion', 0.0), 0.12)
        req['data_volume'] = min(req.get('data_volume', 0.0), 0.12)
        req['long_context'] = min(req.get('long_context', 0.0), 0.36)
        req['privacy'] = max(privacy_floor, req.get('privacy', 0.0))
        req['cost'] = max(cost_floor, req.get('cost', 0.0))
        out['notes'].append('上游阶段已完成长文本压缩，当前阶段的上下文和带宽压力已降低。')

    if prev_output_form in {'reasoned_summary', 'structured_plan', 'final_response', 'verified_result'}:
        req['data_volume'] = min(req.get('data_volume', 0.0), 0.10)
        req['privacy'] = max(
            privacy_floor,
            min(req.get('privacy', 0.0), 0.45 if prev_output_privacy == 'medium' else req.get('privacy', 0.0))
        )
        req['cost'] = max(cost_floor, req.get('cost', 0.0))

    if prev_output_volume == 'small':
        req['data_volume'] = min(req.get('data_volume', 0.0), 0.12)
    elif prev_output_volume == 'medium':
        req['data_volume'] = min(req.get('data_volume', 0.0), 0.35)

    req['privacy'] = max(privacy_floor, req.get('privacy', 0.0))
    req['cost'] = max(cost_floor, req.get('cost', 0.0))
    return out


def _apply_parent_outputs(stage: Dict[str, Any], parent_assignments: List[Dict[str, Any]]) -> Dict[str, Any]:
    out = _copy_stage(stage)
    valid_parents = [p for p in parent_assignments if p and p.get('status', 'assigned') == 'assigned']
    if not valid_parents:
        return out
    for parent in valid_parents:
        out = _apply_prev_output(out, parent)
    if len(valid_parents) >= 2:
        out['notes'].append('当前阶段是多父节点汇合点，搜索时会综合多个上游输出对该阶段输入形态的影响。')
    return out


def _parent_transition_penalty(
    parent_stage_rows: List[Dict[str, Any]],
    parent_candidates: List[Candidate | None],
    stage: Dict[str, Any],
    candidate: Candidate,
    policy: Dict[str, Any],
) -> float:
    penalties: List[float] = []
    for prev_stage, prev_candidate in zip(parent_stage_rows, parent_candidates):
        if prev_stage is None or prev_candidate is None:
            continue
        penalties.append(transition_penalty(prev_stage, prev_candidate, stage, candidate, policy))
    if not penalties:
        return 0.0
    return sum(penalties) / max(len(penalties), 1)


def search_best_plan(stages: List[Dict[str, Any]], candidates: List[Candidate], policy: Dict[str, Any]) -> List[PlanState]:
    beam_width = int(policy.get('search', {}).get('beam_width', 24))
    collapse_penalty = float(policy.get('transition', {}).get('single_site_collapse_penalty', 0.05))
    states: List[PlanState] = [PlanState(score=0.0)]
    total_stages = len(stages)
    stage_index = {str(stage.get('id', '')): stage for stage in stages}
    cand_index = _candidate_index(candidates)

    for idx, stage in enumerate(stages):
        next_states: List[PlanState] = []
        parent_ids = list(stage.get('parents', []))

        for state in states:
            assigned_map = _assigned_by_stage(state.assignments)
            parent_assignments = [assigned_map.get(parent_id) for parent_id in parent_ids]
            parent_stage_rows = [stage_index.get(parent_id) for parent_id in parent_ids]
            parent_candidates = [
                cand_index.get((p.get('site'), p.get('model_id'), p.get('canonical_id'))) if p and p.get('status') == 'assigned' else None
                for p in parent_assignments
            ]
            stage_effective = _apply_parent_outputs(stage, [p for p in parent_assignments if p])

            stage_generated = 0
            for cand in candidates:
                allowed, _failures = check_hard_constraints(stage_effective, cand, policy)
                if not allowed:
                    continue

                comps = stage_component_scores(stage_effective, cand, policy)
                trans = _parent_transition_penalty(parent_stage_rows, parent_candidates, stage_effective, cand, policy)
                stage_score = weighted_score(comps, policy) - trans

                if idx == total_stages - 1 and len(state.assignments) >= 1:
                    assigned_sites = {a['site'] for a in state.assignments if a.get('status', 'assigned') == 'assigned' and a.get('site')}
                    if len(assigned_sites) == 1 and cand.site in assigned_sites and total_stages >= 2:
                        stage_score -= collapse_penalty

                new_state = PlanState(
                    score=state.score + stage_score,
                    assignments=list(state.assignments),
                    components_sum=dict(state.components_sum),
                    transitions=state.transitions,
                    evidence_levels=list(state.evidence_levels),
                )

                changed_parent = False
                for parent_candidate in parent_candidates:
                    if parent_candidate is not None and (parent_candidate.site != cand.site or parent_candidate.model_id != cand.model_id):
                        changed_parent = True
                        break
                if changed_parent:
                    new_state.transitions += 1

                for key, value in comps.items():
                    new_state.components_sum[key] += float(value)

                new_state.assignments.append({
                    'status': 'assigned',
                    'stage': stage['id'],
                    'stage_display_name': stage.get('display_name', stage['id']),
                    'stage_internal_name': stage.get('internal_name', stage['kind']),
                    'kind': stage['kind'],
                    'parents': parent_ids,
                    'site': cand.site,
                    'model_id': cand.model_id,
                    'canonical_id': cand.canonical_id,
                    'components': comps,
                    'transition_penalty': round(trans, 6),
                    'latency_ms': round(float(cand.metrics.get('latency_ms', 0.0)), 2),
                    'telemetry_source': cand.evidence.get('telemetry_source', ''),
                    'discovery_source': cand.evidence.get('discovery_source', ''),
                    'models_api_reachable': bool(cand.evidence.get('models_api_reachable', False)),
                    'hard_constraints': stage_effective.get('hard_constraints', []),
                    'stage_model_profile': stage_effective.get('model_profile', ''),
                    'stage_llm_need': stage_effective.get('llm_need', ''),
                    'effective_requirements': stage_effective.get('requirements', {}),
                    'output_form': stage.get('output_form', ''),
                    'output_privacy': stage.get('output_privacy', ''),
                    'output_volume': stage.get('output_volume', ''),
                    'subtask_type': stage.get('subtask_type', ''),
                    'proposal_source': stage.get('proposal_source', ''),
                    'metrics': {
                        'latency_ms': round(float(cand.metrics.get('latency_ms', 0.0)), 2),
                        'ttft_ms': round(float(cand.metrics.get('ttft_ms', 0.0)), 2),
                        'output_tps': round(float(cand.metrics.get('output_tps', 0.0)), 2),
                        'telemetry_coverage': round(float(cand.metrics.get('telemetry_coverage', 0.0)), 2),
                    },
                })
                new_state.evidence_levels.append(evidence_level(cand))
                next_states.append(new_state)
                stage_generated += 1

            if stage_generated == 0:
                fallback_state = PlanState(
                    score=state.score,
                    assignments=list(state.assignments),
                    components_sum=dict(state.components_sum),
                    transitions=state.transitions,
                    evidence_levels=list(state.evidence_levels),
                )
                fallback_state.assignments.append({
                    'status': 'unassigned',
                    'stage': stage['id'],
                    'stage_display_name': stage.get('display_name', stage['id']),
                    'stage_internal_name': stage.get('internal_name', stage['kind']),
                    'kind': stage['kind'],
                    'parents': parent_ids,
                    'site': None,
                    'model_id': None,
                    'canonical_id': None,
                    'components': None,
                    'transition_penalty': 0.0,
                    'latency_ms': None,
                    'telemetry_source': '',
                    'discovery_source': '',
                    'models_api_reachable': False,
                    'hard_constraints': stage_effective.get('hard_constraints', []),
                    'stage_model_profile': stage_effective.get('model_profile', ''),
                    'stage_llm_need': stage_effective.get('llm_need', ''),
                    'effective_requirements': stage_effective.get('requirements', {}),
                    'output_form': stage.get('output_form', ''),
                    'output_privacy': stage.get('output_privacy', ''),
                    'output_volume': stage.get('output_volume', ''),
                    'subtask_type': stage.get('subtask_type', ''),
                    'proposal_source': stage.get('proposal_source', ''),
                    'metrics': {},
                    'reason': '当前阶段在本轮候选中没有满足硬约束的模型；继续为后续阶段规划。',
                })
                fallback_state.evidence_levels.append('none')
                next_states.append(fallback_state)

        next_states.sort(key=lambda s: s.score, reverse=True)
        states = next_states[:beam_width]
        if not states:
            break

    return states
