from __future__ import annotations

from typing import Any, Dict, List, Tuple

from planner.candidate_builder import Candidate
from runtime.common import clamp

FIT_KEYS = ['vision', 'ocr', 'audio_understanding', 'reasoning', 'planning', 'tool_use', 'coding', 'multimodal_fusion', 'long_context', 'realtime', 'compute_strength']


def check_hard_constraints(stage: Dict[str, Any], candidate: Candidate, policy: Dict[str, Any]) -> Tuple[bool, List[str]]:
    failures: List[str] = []
    for rule in stage.get('hard_constraints', []):
        rtype = str(rule.get('type', ''))
        if rtype == 'min_capability':
            key = str(rule.get('capability', ''))
            minimum = float(rule.get('min', 0.0))
            value = float(candidate.capability.get(key, 0.0))
            if value < minimum:
                failures.append(str(rule.get('label') or f'{key}<{minimum:.2f}'))
        elif rtype == 'forbid_site':
            site = str(rule.get('site', ''))
            if site and candidate.site == site:
                failures.append(str(rule.get('label') or f'禁止使用站点 {site}'))
    return (len(failures) == 0), failures


def stage_component_scores(stage: Dict[str, Any], candidate: Candidate, policy: Dict[str, Any]) -> Dict[str, float]:
    req = stage['requirements']
    fit_num = 0.0
    fit_den = 0.0
    for key in FIT_KEYS:
        weight = float(req.get(key, 0.0))
        if weight <= 0:
            continue
        fit_num += weight * float(candidate.capability.get(key, 0.0))
        fit_den += weight
    fit = fit_num / fit_den if fit_den > 0 else 0.5

    compute_need = max(float(req.get('compute_strength', 0.0)), 0.0)
    if compute_need > 0:
        compute_score = float(candidate.capability.get('compute_strength', 0.0))
        fit = (fit * fit_den + compute_need * compute_score) / (fit_den + compute_need) if (fit_den + compute_need) > 0 else fit

    site_bias = float((stage.get('site_bias') or {}).get(candidate.site, 0.0))
    fit = clamp(fit + site_bias)

    latency_pressure = max(0.10, float(req.get('realtime', 0.0)))
    latency_ms = float(candidate.metrics.get('latency_ms', 0.0) or 0.0)
    latency_norm = max(float(policy.get('normalization', {}).get('latency_ms', 2500.0)), 1.0)
    latency_score = clamp(1.0 - latency_pressure * min(latency_ms / latency_norm, 1.25))
    data_volume_need = float(req.get('data_volume', 0.0))
    if data_volume_need > 0:
        if candidate.site == 'cloud':
            latency_score = clamp(latency_score - 0.22 * data_volume_need)
        elif candidate.site == 'edge':
            latency_score = clamp(latency_score - 0.06 * data_volume_need)
    if stage.get('kind') in ['ingest', 'perception'] and candidate.site == 'cloud':
        latency_score = clamp(latency_score - 0.08)

    privacy_need = float(req.get('privacy', 0.0))
    privacy_score = clamp(1.0 - privacy_need * float(candidate.metrics.get('privacy_risk', 0.5)))
    if stage.get('kind') in ['ingest', 'perception'] and candidate.site == 'cloud':
        privacy_score = clamp(privacy_score - 0.10 * max(privacy_need, data_volume_need))

    cost_need = float(req.get('cost', 0.0))
    long_ctx_need = float(req.get('long_context', 0.0))
    cloud_volume_penalty = 0.0
    if candidate.site == 'cloud':
        cloud_volume_penalty = 0.20 * max(data_volume_need, long_ctx_need)
    elif candidate.site == 'edge':
        cloud_volume_penalty = 0.06 * max(data_volume_need, long_ctx_need)
    cost_proxy = float(candidate.metrics.get('cost_proxy', 0.2))
    billing = float(candidate.metrics.get('billing_penalty', 0.0))
    ownership = float(candidate.metrics.get('ownership_penalty', 0.0))
    cost_score = clamp(1.0 - cost_need * (cost_proxy + billing * 0.55 + ownership * 0.40 + cloud_volume_penalty))

    safety_need = float(req.get('safety', 0.0))
    safety_alignment = float(candidate.capability.get('safety_alignment', 0.7))
    telemetry_coverage = float(candidate.metrics.get('telemetry_coverage', 0.0))
    risk_score = clamp(
        0.55 * fit +
        0.25 * (1.0 - safety_need * (1.0 - safety_alignment)) +
        0.20 * telemetry_coverage
    )
    return {'fit': round(fit, 6), 'latency': round(latency_score, 6), 'risk': round(risk_score, 6), 'privacy': round(privacy_score, 6), 'cost': round(cost_score, 6)}


def weighted_score(components: Dict[str, float], policy: Dict[str, Any]) -> float:
    total = 0.0
    for key, value in components.items():
        total += float(policy.get('weights', {}).get(key, 0.0)) * float(value)
    return total


def transition_penalty(prev_stage: Dict[str, Any] | None, prev_candidate: Candidate | None, stage: Dict[str, Any], candidate: Candidate, policy: Dict[str, Any]) -> float:
    if prev_stage is None or prev_candidate is None:
        return 0.0
    cfg = policy.get('transition', {})
    penalty = 0.0
    if prev_candidate.site != candidate.site:
        #penalty += float(cfg.get('cross_site_base', 0.08))
        penalty += float(cfg.get('data_volume_scale', 0.07)) * max(float(prev_stage['requirements'].get('data_volume', 0.0)), float(stage['requirements'].get('data_volume', 0.0)))
        penalty += float(cfg.get('privacy_scale', 0.07)) * max(float(prev_stage['requirements'].get('privacy', 0.0)), float(stage['requirements'].get('privacy', 0.0)))
    elif prev_candidate.model_id != candidate.model_id:
        penalty += float(cfg.get('same_site_model_switch', 0.01))
    return penalty
