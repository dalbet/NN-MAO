from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

from runtime.common import clamp, get_model_entry, infer_compute_strength, price_floor


@dataclass
class Candidate:
    site: str
    model_id: str
    canonical_id: str
    capability: Dict[str, float]
    metrics: Dict[str, float]
    evidence: Dict[str, Any]


def build_candidates(discovery: Dict[str, Any], registry: Dict[str, Any], aggregates: Dict[str, Any], site_profiles: Dict[str, Any], policy: Dict[str, Any]) -> List[Candidate]:
    site_defaults = site_profiles.get('site_defaults', {})
    site_configs = {str(site['site']): site for site in site_profiles.get('sites', [])}
    result: List[Candidate] = []
    for site_row in discovery.get('sites', []):
        if not bool(site_row.get('models_api_reachable', False)):
            continue
        site = str(site_row['site'])
        default_row = site_defaults.get(site, {})
        site_cfg = site_configs.get(site, {})
        for model_row in site_row.get('models', []):
            model_id = str(model_row['id'])
            canonical_id = str(model_row.get('canonical_id') or model_id)
            entry = get_model_entry(registry, canonical_id)
            cap = dict(entry.get('capability_prior', {}))
            cap['compute_strength'] = infer_compute_strength(model_id, entry)
            for key, value in default_row.get('capability_bias', {}).items():
                cap[key] = clamp(cap.get(key, 0.0) + float(value))
            agg_key = f'{site}::{canonical_id}'
            agg = aggregates.get(agg_key, {})
            p50_e2e = float(agg.get('p50_e2e_ms', 0.0) or 0.0)
            p50_ttft = float(agg.get('p50_ttft_ms', 0.0) or 0.0)
            tps = float(agg.get('p50_output_tps', 0.0) or 0.0)
            norm = policy.get('normalization', {})
            rt_score = 0.0
            if p50_e2e > 0:
                rt_score += policy.get('telemetry_blending', {}).get('realtime_mix', 0.4) * (1.0 - min(p50_e2e / max(float(norm.get('latency_ms', 2500.0)), 1.0), 1.0))
            if p50_ttft > 0:
                rt_score += 0.2 * (1.0 - min(p50_ttft / max(float(norm.get('ttft_ms', 1200.0)), 1.0), 1.0))
            if tps > 0:
                rt_score += policy.get('telemetry_blending', {}).get('throughput_mix', 0.2) * min(tps / max(float(norm.get('output_tps', 60.0)), 1.0), 1.0)
            if rt_score > 0:
                cap['realtime'] = clamp(max(cap.get('realtime', 0.0), rt_score))
            if cap.get('compute_strength', 0.0) > 0:
                cap['reasoning'] = clamp(max(cap.get('reasoning', 0.0), 0.35 + 0.55 * float(cap['compute_strength'])))
                cap['planning'] = clamp(max(cap.get('planning', 0.0), 0.30 + 0.45 * float(cap['compute_strength'])))
            latency_ms = p50_e2e if p50_e2e > 0 else float(site_row.get('http_probe_ms', 0.0) or 0.0)
            metrics = {
                'base_ping_ms': 0.0 if site == 'device' else float(site_row.get('base_ping_ms', site_cfg.get('base_ping_ms', 0.0))),
                'http_probe_ms': float(site_row.get('http_probe_ms', 0.0)),
                'latency_ms': latency_ms,
                'ttft_ms': p50_ttft,
                'output_tps': tps,
                'privacy_risk': float(site_cfg.get('privacy_risk', default_row.get('privacy_risk', 0.5))),
                'billing_penalty': float(site_cfg.get('billing_penalty', default_row.get('billing_penalty', 0.2))),
                'ownership_penalty': float(site_cfg.get('ownership_penalty', default_row.get('ownership_penalty', 0.0))),
                'cost_proxy': min(price_floor(entry) / max(float(norm.get('price_per_mtok', 10.0)), 1.0), 1.0),
                'telemetry_coverage': 1.0 if (p50_e2e > 0 or p50_ttft > 0 or tps > 0) else 0.0,
            }
            evidence = {
                'discovery_source': site_row.get('source', ''),
                'telemetry_source': agg.get('last_source', 'registry_only'),
                'site_region': site_cfg.get('region', ''),
                'models_api_reachable': bool(agg.get('models_api_reachable', site_row.get('models_api_reachable', False))),
                'model_entry_source': 'registry' if canonical_id in registry.get('models', {}) else 'inferred_live_model',
            }
            result.append(Candidate(site=site, model_id=model_id, canonical_id=canonical_id, capability=cap, metrics=metrics, evidence=evidence))
    return result
